"""Basalt engine release switcher, updater, and fresh .venv bootstrap dialog."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import threading
import tkinter as tk
import urllib.request
import webbrowser
import zipfile
from pathlib import Path
from tkinter import messagebox, scrolledtext, ttk

from ..core import state
from ..core.updater import parse_uv_lock_requirements
from ..ui.theme import (
    ACCENT, AMBER, BG, BORDER, CARD, CARD_ALT, FG, GREEN, MUTED, RED,
    apply_window_icon, make_btn,
)


class BasaltUpdaterDialog(tk.Toplevel):
    """Checks GitHub releases for jesdga95/basalt and updates binaries/scripts safely."""

    def __init__(self, app: BasaltManagerApp) -> None:
        super().__init__(app.root)
        self.app = app
        self.releases: list[dict] = []
        self.release_info: dict | None = None
        self.asset_url: str | None = None
        self.asset_name: str | None = None
        self.selected_release_var = tk.StringVar(value="")
        self.busy = False

        self.title("Basalt Engine — Update & Version Switcher")
        self.geometry("700x540")
        self.minsize(620, 460)
        self.configure(bg=BG)
        self.transient(app.root)
        self.grab_set()
        apply_window_icon(self)

        self._build_ui()
        self.update_idletasks()
        px = app.root.winfo_rootx() + (app.root.winfo_width() - 700) // 2
        py = app.root.winfo_rooty() + (app.root.winfo_height() - 540) // 2
        self.geometry(f"700x540+{max(20, px)}+{max(20, py)}")

        threading.Thread(target=self._check_releases, daemon=True).start()

    def _build_ui(self) -> None:
        outer = tk.Frame(self, bg=BG, padx=16, pady=14)
        outer.pack(fill=tk.BOTH, expand=True)

        tk.Label(outer, text="Basalt Engine Switcher (jesdga95/basalt)", bg=BG, fg=FG, font=("Segoe UI Semibold", 13)).pack(anchor="w")
        tk.Label(
            outer,
            text="Upgrade, reinstall, or roll back across recent Windows x64 releases while preserving CUDA/FFmpeg DLLs, models, configs, and .venv.",
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 9),
            wraplength=660,
            justify=tk.LEFT,
        ).pack(anchor="w", pady=(3, 10))

        ver_card = tk.Frame(outer, bg=CARD, padx=12, pady=10, highlightbackground=BORDER, highlightthickness=1)
        ver_card.pack(fill=tk.X, pady=(0, 10))
        self.ver_status_var = tk.StringVar(value=f"Installed: {self.app.basalt_version}   ·   Fetching releases from GitHub...")
        tk.Label(ver_card, textvariable=self.ver_status_var, bg=CARD, fg=ACCENT, font=("Segoe UI Semibold", 10)).pack(anchor="w")

        sel_row = tk.Frame(ver_card, bg=CARD)
        sel_row.pack(fill=tk.X, pady=(8, 2))
        tk.Label(sel_row, text="Target Version:", bg=CARD, fg=MUTED, font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=(0, 8))
        self.release_cb = ttk.Combobox(sel_row, textvariable=self.selected_release_var, values=[], state="disabled")
        self.release_cb.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.release_cb.bind("<<ComboboxSelected>>", lambda _e: self._on_release_selected())

        self.progress_var = tk.StringVar(value="")
        tk.Label(ver_card, textvariable=self.progress_var, bg=CARD, fg=MUTED, font=("Consolas", 9)).pack(anchor="w", pady=(4, 0))

        # Footer packed first at bottom
        ftr = tk.Frame(outer, bg=BG)
        ftr.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))
        self.install_btn = make_btn(ftr, "⬇ Download & Install", self._start_update, bg_color="#15803d")
        self.install_btn.configure(state=tk.DISABLED)
        self.install_btn.pack(side=tk.RIGHT, padx=(6, 0))
        make_btn(ftr, "Close", self._on_close, bg_color=BORDER).pack(side=tk.RIGHT)
        make_btn(ftr, "Open Releases Page", lambda: webbrowser.open("https://github.com/jesdga95/basalt/releases"), bg_color=BORDER).pack(side=tk.LEFT)

        self.notes_box = scrolledtext.ScrolledText(
            outer,
            bg="#0b1120",
            fg="#cbd5e1",
            font=("Consolas", 9),
            relief=tk.FLAT,
            state=tk.DISABLED,
            wrap=tk.WORD,
        )
        self.notes_box.pack(fill=tk.BOTH, expand=True)

    def _set_notes(self, text: str) -> None:
        self.notes_box.configure(state=tk.NORMAL)
        self.notes_box.delete("1.0", tk.END)
        self.notes_box.insert(tk.END, text)
        self.notes_box.configure(state=tk.DISABLED)

    def _check_releases(self) -> None:
        try:
            req = urllib.request.Request(state.GITHUB_RELEASES_API, headers={"User-Agent": "BasaltManager"})
            with urllib.request.urlopen(req, timeout=12) as resp:
                raw_list = json.loads(resp.read().decode("utf-8", errors="ignore"))
            parsed: list[dict] = []
            cur_ver = state._parse_semver(self.app.basalt_version)
            for idx, rel in enumerate(raw_list if isinstance(raw_list, list) else []):
                if not isinstance(rel, dict) or rel.get("draft"):
                    continue
                tag = str(rel.get("tag_name") or "unknown")
                pub = str(rel.get("published_at") or "")[:10]
                body = str(rel.get("body") or "No release notes.")
                asset_url = None
                asset_name = None
                for a in (rel.get("assets") or []):
                    if re.search(r"windows-x64\.zip$", str(a.get("name", "")), re.I):
                        asset_url = a.get("browser_download_url")
                        asset_name = a.get("name")
                        break
                t_ver = state._parse_semver(tag)
                tags: list[str] = []
                if idx == 0:
                    tags.append("Latest")
                if cur_ver is not None and t_ver is not None and cur_ver == t_ver:
                    tags.append("Installed")
                suffix = f" — {', '.join(tags)}" if tags else ""
                label = f"{tag} ({pub}){suffix}"
                parsed.append({
                    "label": label,
                    "tag": tag,
                    "pub": pub,
                    "body": body,
                    "asset_url": asset_url,
                    "asset_name": asset_name,
                    "raw": rel,
                })
            if not parsed:
                raise RuntimeError("No releases returned by GitHub.")
            self.after(0, lambda p=parsed: self._on_releases_loaded(p))
        except Exception as exc:
            self.after(0, lambda e=exc: self._on_check_error(str(e)))

    def _on_releases_loaded(self, parsed: list[dict]) -> None:
        if not self.winfo_exists():
            return
        self.releases = parsed
        labels = [r["label"] for r in parsed]
        self.release_cb.configure(values=labels, state="readonly")
        self.selected_release_var.set(labels[0])
        self._on_release_selected()

    def _on_release_selected(self) -> None:
        sel = self.selected_release_var.get()
        item = next((r for r in self.releases if r["label"] == sel), None)
        if not item:
            return
        self.release_info = item["raw"]
        self.asset_url = item["asset_url"]
        self.asset_name = item["asset_name"]
        tag = item["tag"]
        pub = item["pub"]
        cur = self.app.basalt_version
        cur_ver = state._parse_semver(cur)
        tag_ver = state._parse_semver(tag)

        status = f"Installed: {cur}   ·   Selected: {tag} ({pub})"
        if cur == "missing" or not state.BASALT_EXE.exists():
            status += "   ⬇ Not installed"
            self.install_btn.configure(text=f"⬇ Install {tag}", bg="#15803d")
        elif cur_ver is not None and tag_ver is not None:
            if tag_ver > cur_ver:
                status += "   ⬆ Update available!"
                self.install_btn.configure(text=f"⬇ Update to {tag}", bg="#15803d")
            elif tag_ver == cur_ver:
                status += "   ✓ Up to date"
                self.install_btn.configure(text=f"↻ Reinstall {tag}", bg="#0369a1")
            else:
                status += "   ⏪ Rollback selected"
                self.install_btn.configure(text=f"⏪ Rollback to {tag}", bg="#b45309")
        elif cur.split()[0].lstrip("v") == tag.split()[0].lstrip("v"):
            status += "   ✓ Up to date"
            self.install_btn.configure(text=f"↻ Reinstall {tag}", bg="#0369a1")
        else:
            status += "   ⬆ Update available!"
            self.install_btn.configure(text=f"⬇ Update to {tag}", bg="#15803d")

        self.ver_status_var.set(status)
        if self.asset_url:
            self.install_btn.configure(state=tk.NORMAL)
            self.progress_var.set(f"Package: {self.asset_name}")
        else:
            self.install_btn.configure(state=tk.DISABLED)
            self.progress_var.set("No windows-x64.zip asset found in this release.")
        self._set_notes(item["body"])

    def _on_check_error(self, err: str) -> None:
        self.ver_status_var.set(f"Installed: {self.app.basalt_version}   ·   Check failed")
        self.progress_var.set(err)

    def _start_update(self) -> None:
        if self.busy or not self.asset_url:
            return
        if self.app.proc is not None and self.app.proc.poll() is None:
            if not messagebox.askyesno(
                "Stop Running Server?",
                "Basalt server is currently running and locks bin\\basalt.exe.\nStop it now to install the update?",
                parent=self,
            ):
                return
            self.app._stop_server()

        self.busy = True
        self.install_btn.configure(state=tk.DISABLED)
        threading.Thread(target=self._run_update_worker, daemon=True).start()

    def _set_progress(self, msg: str) -> None:
        self.after(0, lambda m=msg: self.progress_var.set(m))

    def _run_update_worker(self) -> None:
        tmp_dir = Path(tempfile.mkdtemp(prefix="basalt_update_"))
        try:
            assert self.asset_url is not None
            zip_path = tmp_dir / (self.asset_name or "basalt_update.zip")
            self._set_progress(f"Downloading {zip_path.name}...")
            req = urllib.request.Request(self.asset_url, headers={"User-Agent": "BasaltManager"})
            with urllib.request.urlopen(req, timeout=180) as resp, open(zip_path, "wb") as out:
                total = int(resp.headers.get("Content-Length") or 0)
                read = 0
                while True:
                    chunk = resp.read(262144)
                    if not chunk:
                        break
                    out.write(chunk)
                    read += len(chunk)
                    if total > 0:
                        pct = read * 100.0 / total
                        self._set_progress(f"Downloading {zip_path.name}... {read / (1024*1024):.1f} / {total / (1024*1024):.1f} MiB ({pct:.0f}%)")

            self._set_progress("Extracting release archive...")
            extract_dir = tmp_dir / "extracted"
            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extractall(extract_dir)

            # Archive usually contains one top-level folder basalt-vX.Y.Z-windows-x64/
            entries = list(extract_dir.iterdir())
            src_root = entries[0] if (len(entries) == 1 and entries[0].is_dir()) else extract_dir

            self._set_progress("Installing updated binaries and server files (preserving DLLs, models & configs)...")
            # Copy executables in bin/ without touching CUDA/FFmpeg DLLs
            src_bin = src_root / "bin"
            dst_bin = state.APP_DIR / "bin"
            dst_bin.mkdir(parents=True, exist_ok=True)
            if src_bin.exists():
                for item in src_bin.iterdir():
                    if item.is_file():
                        shutil.copy2(item, dst_bin / item.name)

            # Replace engine support trees cleanly
            for folder in ("serve", "tools", "data", "docs"):
                s = src_root / folder
                d = state.APP_DIR / folder
                if s.exists():
                    if d.exists():
                        shutil.rmtree(d)
                    shutil.copytree(s, d)

            # Copy top-level metadata files
            for fname in ("requirements.txt", "pyproject.toml", "uv.lock", "README.md", "LICENSE", "THIRD_PARTY_LICENSES"):
                s = src_root / fname
                if s.exists():
                    shutil.copy2(s, state.APP_DIR / fname)

            # Bootstrap .venv on fresh install if missing and system Python is available
            fresh_venv = False
            if not state.VENV_PIP.exists():
                sys_py = shutil.which("python") or shutil.which("py")
                if sys_py:
                    self._set_progress(f"Creating Python virtual environment (.venv) with {Path(sys_py).name}...")
                    venv_res = subprocess.run(
                        [sys_py, "-m", "venv", str(state.APP_DIR / ".venv")],
                        capture_output=True,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        timeout=120,
                    )
                    fresh_venv = venv_res.returncode == 0

            # Sync Python dependencies from uv.lock (preferred over stale requirements.txt)
            if state.VENV_PIP.exists():
                uv_lock = state.APP_DIR / "uv.lock"
                lock_specs: list[str] = []
                if uv_lock.exists():
                    try:
                        lock_specs = parse_uv_lock_requirements(uv_lock.read_text(encoding="utf-8"))
                    except Exception:
                        lock_specs = []
                if lock_specs:
                    self._set_progress("Syncing Python dependencies from uv.lock...")
                    subprocess.run(
                        [str(state.VENV_PIP), "install", "-q", *lock_specs],
                        capture_output=True,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        timeout=180,
                    )
                elif (state.APP_DIR / "requirements.txt").exists():
                    self._set_progress("Syncing Python dependencies (.venv pip install -r requirements.txt)...")
                    subprocess.run(
                        [str(state.VENV_PIP), "install", "-q", "-r", str(state.APP_DIR / "requirements.txt")],
                        capture_output=True,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        timeout=180,
                    )
                if fresh_venv:
                    self._set_progress("Installing huggingface_hub for model downloads...")
                    subprocess.run(
                        [str(state.VENV_PIP), "install", "-q", "huggingface_hub"],
                        capture_output=True,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        timeout=180,
                    )

            new_ver = state.get_local_basalt_version()
            self.after(0, lambda v=new_ver: self._on_update_done(v))
        except Exception as exc:
            self.after(0, lambda e=exc: self._on_update_error(str(e)))
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def _on_update_done(self, new_ver: str) -> None:
        self.busy = False
        self.app.refresh_basalt_version()
        self.app._refresh_setup_banner()
        self.ver_status_var.set(f"Installed: {new_ver}   ✓ Update complete!")
        self.progress_var.set("Installed successfully. CUDA & FFmpeg DLLs, models, and configs preserved.")
        self.app._append_log(f"\n>>> Basalt engine is now {new_ver}.\n")
        self.install_btn.configure(state=tk.NORMAL)
        if self.releases:
            self._on_release_selected()
        messagebox.showinfo("Install Complete", f"Basalt engine is now {new_ver}.\nClick ▶ Start (or 🩺 Doctor) to verify.", parent=self)

    def _on_update_error(self, err: str) -> None:
        self.busy = False
        self.install_btn.configure(state=tk.NORMAL)
        self.progress_var.set(f"Update failed: {err}")
        messagebox.showerror(
            "Update Failed",
            f"Could not complete update:\n\n{err}\n\nMake sure no external basalt.exe process is still running.",
            parent=self,
        )

    def _on_close(self) -> None:
        if self.busy:
            messagebox.showwarning("Update In Progress", "Please wait until the update finishes.", parent=self)
            return
        self.destroy()
