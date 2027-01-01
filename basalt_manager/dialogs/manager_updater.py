"""Dialog for checking, downloading, verifying, and applying Basalt Manager self-updates."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
import urllib.request
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext

from ..core import state, updater
from ..ui.theme import ACCENT, AMBER, BG, BORDER, CARD, FG, GREEN, MUTED, RED, apply_window_icon, make_btn


class ManagerUpdaterDialog(tk.Toplevel):
    """Self-updater for Basalt Manager portable executable releases."""

    def __init__(self, app, prefetched_release: dict | None = None) -> None:
        super().__init__(app.root)
        self.app = app
        self.release_info: dict | None = prefetched_release
        self.busy = False

        self.title(f"Update {state.APP_NAME}")
        self.geometry("620x470")
        self.minsize(540, 390)
        self.configure(bg=BG)
        self.transient(app.root)
        self.grab_set()
        apply_window_icon(self)

        self._build_ui()

        self.update_idletasks()
        px = app.root.winfo_rootx() + (app.root.winfo_width() - 620) // 2
        py = app.root.winfo_rooty() + (app.root.winfo_height() - 470) // 2
        self.geometry(f"620x470+{max(20, px)}+{max(20, py)}")

        if prefetched_release is not None:
            self._apply_release_info(prefetched_release)
        else:
            self._check_releases()

    def _build_ui(self) -> None:
        outer = tk.Frame(self, bg=BG, padx=16, pady=14)
        outer.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            outer,
            text=f"{state.APP_NAME} Self-Updater",
            bg=BG,
            fg=FG,
            font=("Segoe UI Semibold", 13),
        ).pack(anchor="w")
        tk.Label(
            outer,
            text=f"Checks {updater.MANAGER_GITHUB_REPO} releases and verifies SHA-256 checksums before applying.",
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(2, 10))

        card = tk.Frame(outer, bg=CARD, padx=12, pady=10, highlightbackground=BORDER, highlightthickness=1)
        card.pack(fill=tk.X, pady=(0, 10))

        self.status_var = tk.StringVar(value=f"Installed: v{state.APP_VERSION}  ·  Checking latest release...")
        self.status_lbl = tk.Label(
            card,
            textvariable=self.status_var,
            bg=CARD,
            fg=ACCENT,
            font=("Segoe UI Semibold", 10),
            anchor="w",
        )
        self.status_lbl.pack(fill=tk.X)

        self.asset_var = tk.StringVar(value="")
        tk.Label(
            card,
            textvariable=self.asset_var,
            bg=CARD,
            fg=MUTED,
            font=("Consolas", 8),
            anchor="w",
        ).pack(fill=tk.X, pady=(4, 0))

        tk.Label(outer, text="RELEASE NOTES", bg=BG, fg=ACCENT, font=("Segoe UI Semibold", 9)).pack(anchor="w", pady=(0, 4))
        self.notes_box = scrolledtext.ScrolledText(
            outer,
            bg="#0b1120",
            fg="#cbd5e1",
            font=("Consolas", 9),
            relief=tk.FLAT,
            wrap=tk.WORD,
            state=tk.DISABLED,
        )
        self.notes_box.pack(fill=tk.BOTH, expand=True, pady=(0, 10))

        self.progress_var = tk.StringVar(value="")
        tk.Label(
            outer,
            textvariable=self.progress_var,
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 9),
            anchor="w",
        ).pack(fill=tk.X, pady=(0, 8))

        ftr = tk.Frame(outer, bg=BG)
        ftr.pack(fill=tk.X)
        self.check_btn = make_btn(ftr, "↻ Check Again", self._check_releases, bg_color=BORDER)
        self.check_btn.pack(side=tk.LEFT, padx=(0, 6))
        make_btn(ftr, "Open Releases Page", self._open_release_page, bg_color=BORDER).pack(side=tk.LEFT)
        make_btn(ftr, "Close", self.destroy, bg_color=BORDER).pack(side=tk.RIGHT)

        is_frozen = bool(getattr(sys, "frozen", False))
        btn_label = "⬇ Download & Apply Update" if is_frozen else "⬇ Download Portable EXE..."
        self.apply_btn = make_btn(ftr, btn_label, self._start_update, bg_color="#15803d")
        self.apply_btn.configure(state=tk.DISABLED)
        self.apply_btn.pack(side=tk.RIGHT, padx=(0, 8))

    def _set_notes(self, text: str) -> None:
        self.notes_box.configure(state=tk.NORMAL)
        self.notes_box.delete("1.0", tk.END)
        self.notes_box.insert(tk.END, text.strip() or "(No release notes provided.)")
        self.notes_box.configure(state=tk.DISABLED)

    def _open_release_page(self) -> None:
        url = (
            self.release_info.get("html_url")
            if self.release_info
            else f"https://github.com/{updater.MANAGER_GITHUB_REPO}/releases"
        )
        webbrowser.open(str(url))

    def _check_releases(self) -> None:
        if self.busy:
            return
        self.busy = True
        self.check_btn.configure(state=tk.DISABLED)
        self.apply_btn.configure(state=tk.DISABLED)
        self.status_lbl.configure(fg=ACCENT)
        self.status_var.set(f"Installed: v{state.APP_VERSION}  ·  Checking GitHub...")

        def _worker() -> None:
            try:
                info = updater.fetch_manager_latest_release()
                self.after(0, lambda i=info: self._apply_release_info(i))
            except Exception as exc:
                self.after(0, lambda e=str(exc): self._on_check_error(e))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_check_error(self, err: str) -> None:
        self.busy = False
        self.check_btn.configure(state=tk.NORMAL)
        self.status_lbl.configure(fg=RED)
        self.status_var.set(f"Installed: v{state.APP_VERSION}  ·  Check failed")
        self.progress_var.set(f"Error: {err}")

    def _apply_release_info(self, info: dict) -> None:
        self.busy = False
        self.release_info = info
        self.check_btn.configure(state=tk.NORMAL)
        tag = info.get("tag") or "unknown"
        pub = info.get("published_at") or ""
        date_part = f" ({pub})" if pub else ""
        exe_asset = info.get("exe_asset")
        sums_asset = info.get("sums_asset")

        if info.get("update_available"):
            self.status_lbl.configure(fg=GREEN)
            self.status_var.set(f"Installed: v{state.APP_VERSION}  ·  Latest: {tag}{date_part}  ⬆ Update available!")
        else:
            self.status_lbl.configure(fg=ACCENT)
            self.status_var.set(f"Installed: v{state.APP_VERSION}  ·  Latest: {tag}{date_part}  (Up to date)")

        if exe_asset:
            sz_mb = exe_asset["size"] / (1024 * 1024) if exe_asset.get("size") else 0.0
            sum_tag = "SHA256SUMS.txt found" if sums_asset else "no SHA256SUMS.txt"
            self.asset_var.set(f"Asset: {exe_asset['name']} ({sz_mb:.2f} MB)  ·  {sum_tag}")
            can_apply = bool(info.get("update_available") or not getattr(sys, "frozen", False))
            self.apply_btn.configure(state=tk.NORMAL if can_apply else tk.DISABLED)
        else:
            self.asset_var.set("Asset: no Windows portable .exe attached to this release.")
            self.apply_btn.configure(state=tk.DISABLED)

        self._set_notes(info.get("body") or "")

    def _start_update(self) -> None:
        if self.busy or not self.release_info:
            return
        exe_asset = self.release_info.get("exe_asset")
        sums_asset = self.release_info.get("sums_asset")
        if not exe_asset:
            return
        if not updater.is_trusted_release_url(exe_asset.get("url", "")):
            messagebox.showerror("Untrusted URL", "Refusing to download from an untrusted URL.", parent=self)
            return
        if not sums_asset or not updater.is_trusted_release_url(sums_asset.get("url", "")):
            messagebox.showerror(
                "Missing Checksum",
                "This release does not include a verified SHA256SUMS.txt asset. Download manually from GitHub Releases.",
                parent=self,
            )
            return

        is_frozen = bool(getattr(sys, "frozen", False))
        asked_server_prompt = False
        if is_frozen:
            stop_server = False
            if self.app.proc is not None and self.app.proc.poll() is None:
                ans = messagebox.askyesnocancel(
                    "Server Running",
                    "Applying the update will restart Basalt Manager.\n\n"
                    "Stop the running Basalt server first?",
                    parent=self,
                )
                if ans is None:
                    return
                asked_server_prompt = True
                stop_server = bool(ans)
            dest_dir = state.EXE_DIR
        else:
            stop_server = False
            chosen = filedialog.askdirectory(
                initialdir=str(state.EXE_DIR),
                title="Save Portable Basalt Manager EXE To...",
                parent=self,
            )
            if not chosen:
                return
            dest_dir = Path(chosen)

        self.busy = True
        self.check_btn.configure(state=tk.DISABLED)
        self.apply_btn.configure(state=tk.DISABLED)
        self.progress_var.set("Downloading SHA256SUMS.txt...")

        def _worker() -> None:
            dl_path = dest_dir / f"{exe_asset['name']}.download"
            try:
                # 1. Fetch checksum manifest
                s_req = urllib.request.Request(
                    sums_asset["url"],
                    headers={"User-Agent": f"BasaltManager/{state.APP_VERSION}"},
                )
                with urllib.request.urlopen(s_req, timeout=20.0) as resp:
                    sums_text = resp.read().decode("utf-8", errors="replace")
                sums = updater.parse_sha256sums(sums_text)
                expected_hash = sums.get(exe_asset["name"])
                if not expected_hash:
                    raise RuntimeError(f"Checksum entry for {exe_asset['name']} not found in SHA256SUMS.txt.")

                # 2. Download portable exe with progress
                self.after(0, lambda: self.progress_var.set(f"Downloading {exe_asset['name']}..."))
                e_req = urllib.request.Request(
                    exe_asset["url"],
                    headers={"User-Agent": f"BasaltManager/{state.APP_VERSION}"},
                )
                total = int(exe_asset.get("size") or 0)
                done = 0
                with urllib.request.urlopen(e_req, timeout=120.0) as resp, dl_path.open("wb") as out:
                    while True:
                        chunk = resp.read(256 * 1024)
                        if not chunk:
                            break
                        out.write(chunk)
                        done += len(chunk)
                        if total > 0:
                            pct = min(100.0, done * 100.0 / total)
                            self.after(
                                0,
                                lambda p=pct, d=done / 1048576, t=total / 1048576: self.progress_var.set(
                                    f"Downloading... {d:.1f} / {t:.1f} MB ({p:.0f}%)"
                                ),
                            )

                # 3. Verify SHA-256
                self.after(0, lambda: self.progress_var.set("Verifying SHA-256 checksum..."))
                ok, actual = updater.verify_file_sha256(dl_path, expected_hash)
                if not ok:
                    dl_path.unlink(missing_ok=True)
                    raise RuntimeError(
                        f"SHA-256 verification failed!\nExpected: {expected_hash}\nActual:   {actual}"
                    )

                target_exe = dest_dir / exe_asset["name"]
                if not is_frozen:
                    dl_path.replace(target_exe)
                    self.after(0, lambda p=target_exe, h=actual: self._on_download_only_done(p, h))
                    return

                # 4. Prepare detached replacement script for frozen exe
                current_exe = Path(sys.executable).resolve()
                script_text = updater.build_self_update_cmd(
                    current_pid=os.getpid(),
                    downloaded_exe=dl_path,
                    target_exe=target_exe,
                    old_exe_to_remove=current_exe if current_exe != target_exe.resolve() else None,
                    relaunch_args=list(sys.argv[1:]),
                )
                with tempfile.NamedTemporaryFile(
                    mode="w",
                    suffix=".cmd",
                    prefix="basalt_mgr_update_",
                    delete=False,
                    encoding="utf-8",
                ) as tf:
                    tf.write(script_text)
                    cmd_path = Path(tf.name)

                self.after(
                    0,
                    lambda c=cmd_path, d=dl_path, st=stop_server, asked=asked_server_prompt: self._launch_swap_and_exit(
                        c, d, st, asked
                    ),
                )
            except Exception as exc:
                try:
                    dl_path.unlink(missing_ok=True)
                except OSError:
                    pass
                self.after(0, lambda e=str(exc): self._on_update_error(e))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_download_only_done(self, target_exe: Path, sha256_hex: str) -> None:
        self.busy = False
        self.check_btn.configure(state=tk.NORMAL)
        self.apply_btn.configure(state=tk.NORMAL)
        self.progress_var.set(f"Verified & saved: {target_exe.name}")
        messagebox.showinfo(
            "Download Complete",
            f"Saved verified portable executable:\n{target_exe}\n\nSHA-256: {sha256_hex}",
            parent=self,
        )

    def _on_update_error(self, err: str) -> None:
        self.busy = False
        self.check_btn.configure(state=tk.NORMAL)
        self.apply_btn.configure(state=tk.NORMAL)
        self.progress_var.set(f"Update failed: {err}")
        messagebox.showerror("Update Failed", err, parent=self)

    def _launch_swap_and_exit(
        self,
        cmd_path: Path,
        dl_path: Path,
        stop_server: bool,
        asked_server_prompt: bool,
    ) -> None:
        server_running = self.app.proc is not None and self.app.proc.poll() is None
        if server_running:
            if stop_server:
                self.app._stop_server()
            elif not asked_server_prompt:
                ans = messagebox.askyesnocancel(
                    "Server Running",
                    "A Basalt server started while downloading the update.\n\n"
                    "Stop the running Basalt server before restarting Basalt Manager?",
                    parent=self,
                )
                if ans is None:
                    for tmp in (cmd_path, dl_path):
                        try:
                            tmp.unlink(missing_ok=True)
                        except OSError:
                            pass
                    self.busy = False
                    self.check_btn.configure(state=tk.NORMAL)
                    self.apply_btn.configure(state=tk.NORMAL)
                    self.progress_var.set("Update cancelled.")
                    return
                if ans:
                    self.app._stop_server()
        try:
            subprocess.Popen(
                ["cmd.exe", "/c", str(cmd_path)],
                creationflags=(
                    subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
                    if sys.platform == "win32"
                    else 0
                ),
                close_fds=True,
            )
        except Exception as exc:
            self._on_update_error(f"Could not launch updater script: {exc}")
            return
        self.app._append_log(f"[manager] Applying verified update and restarting ({self.release_info.get('tag')})...\n")
        self.destroy()
        self.app.root.after(100, lambda: self.app._on_close(force_quit=True))
