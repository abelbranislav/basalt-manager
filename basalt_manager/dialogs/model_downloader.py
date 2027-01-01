"""Model browser, Hugging Face downloader, profile generator, and pack cleanup dialog."""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from ..core import state
from ..core.catalog import (
    MODEL_CATALOG,
    auto_create_model_profiles,
    find_installed_model_path,
    sync_model_catalog_from_github,
)
from ..core.hardware import estimate_profile_memory
from ..ui.theme import (
    ACCENT, AMBER, BG, BORDER, CARD, CARD_ALT, FG, GREEN, MUTED, RED,
    apply_window_icon, bind_mousewheel, make_btn,
)


class ModelDownloaderDialog(tk.Toplevel):
    """Dedicated model manager to browse & download supported .basalt packs."""

    def __init__(self, app: BasaltManagerApp) -> None:
        super().__init__(app.root)
        self.app = app
        self.title("Basalt Models — Download Manager")
        self.geometry("880x600")
        self.minsize(780, 480)
        self.configure(bg=BG)
        self.transient(app.root)
        self.grab_set()
        apply_window_icon(self)

        self.search_var = tk.StringVar(value="")
        self.filter_var = tk.StringVar(value="All")
        self.count_var = tk.StringVar(value="")

        self._build_ui()
        self._populate()
        self.search_var.trace_add("write", lambda *_: self._populate())

        self.update_idletasks()
        px = app.root.winfo_rootx() + (app.root.winfo_width() - 880) // 2
        py = app.root.winfo_rooty() + (app.root.winfo_height() - 600) // 2
        self.geometry(f"880x600+{max(20, px)}+{max(20, py)}")

    def _build_ui(self) -> None:
        outer = tk.Frame(self, bg=BG, padx=16, pady=14)
        outer.pack(fill=tk.BOTH, expand=True)

        hdr = tk.Frame(outer, bg=BG)
        hdr.pack(fill=tk.X, pady=(0, 8))
        tk.Label(hdr, text="Download Basalt Model Packs", bg=BG, fg=FG, font=("Segoe UI Semibold", 13)).pack(side=tk.LEFT)
        self.disk_lbl_var = tk.StringVar(value="")
        self._refresh_disk_header()
        tk.Label(
            hdr,
            textvariable=self.disk_lbl_var,
            bg=CARD,
            fg=ACCENT,
            font=("Consolas", 9),
            padx=8,
            pady=3,
        ).pack(side=tk.RIGHT)

        # Search & filter bar
        flt = tk.Frame(outer, bg=BG)
        flt.pack(fill=tk.X, pady=(0, 8))
        tk.Label(flt, text="Search:", bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Entry(flt, textvariable=self.search_var, width=28).pack(side=tk.LEFT, padx=(0, 12))
        tk.Label(flt, text="Filter:", bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=(0, 6))
        filter_cb = ttk.Combobox(
            flt,
            textvariable=self.filter_var,
            values=["All", "Installed", "Not Installed", "Fits VRAM"],
            state="readonly",
            width=15,
        )
        filter_cb.pack(side=tk.LEFT)
        filter_cb.bind("<<ComboboxSelected>>", lambda _e: self._populate())
        tk.Label(flt, textvariable=self.count_var, bg=BG, fg=MUTED, font=("Segoe UI", 8)).pack(side=tk.RIGHT)

        ftr = tk.Frame(outer, bg=BG)
        ftr.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))
        make_btn(ftr, "Open models/ Folder", lambda: os.startfile(str(state.MODELS_DIR)), bg_color=BORDER).pack(side=tk.LEFT)
        self.refresh_btn = make_btn(
            ftr,
            "↻ Update Model List",
            self._refresh_catalog,
            bg_color="#0369a1",
        )
        self.refresh_btn.pack(side=tk.LEFT, padx=(8, 0))
        self.sync_status_var = tk.StringVar(value="")
        tk.Label(ftr, textvariable=self.sync_status_var, bg=BG, fg=MUTED, font=("Segoe UI", 8)).pack(side=tk.LEFT, padx=(10, 0))
        make_btn(ftr, "Close", self.destroy, bg_color=BORDER).pack(side=tk.RIGHT)

        list_wrap = tk.Frame(outer, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        list_wrap.pack(fill=tk.BOTH, expand=True)

        self.canvas = tk.Canvas(list_wrap, bg=CARD, highlightthickness=0)
        sb = ttk.Scrollbar(list_wrap, orient="vertical", command=self.canvas.yview)
        self.inner = tk.Frame(self.canvas, bg=CARD)
        self.inner.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas_win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.canvas_win, width=e.width))
        self.canvas.configure(yscrollcommand=sb.set)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        bind_mousewheel(self, self.canvas)

    def _refresh_disk_header(self) -> None:
        try:
            target = state.APP_DIR if state.APP_DIR.exists() else state.EXE_DIR
            free_gib = shutil.disk_usage(target).free / (1024 ** 3)
            self.disk_lbl_var.set(f"{state.MODELS_DIR}  ·  {free_gib:.1f} GiB free on {target.drive or target}")
        except Exception:
            self.disk_lbl_var.set(str(state.MODELS_DIR))

    def _populate(self) -> None:
        for child in self.inner.winfo_children():
            child.destroy()

        downloadable = [m for m in MODEL_CATALOG if m.get("repo")]
        query = self.search_var.get().strip().lower()
        mode = self.filter_var.get()
        total_vram_gib = sum(float(g.get("total_gib", 0)) for g in (self.app.hw_mem.get("gpus") or {}).values())
        models_dir_norm = os.path.normcase(os.path.abspath(str(state.MODELS_DIR)))

        installed_total = 0
        shown = 0
        for meta in downloadable:
            installed_path = find_installed_model_path(meta["filename"])
            installed = installed_path is not None
            if installed:
                installed_total += 1
            if query:
                hay = f"{meta.get('filename', '')} {meta.get('repo', '')} {meta.get('label', '')} {meta.get('hw_note', '')}".lower()
                if query not in hay:
                    continue
            if mode == "Installed" and not installed:
                continue
            if mode == "Not Installed" and installed:
                continue
            if mode == "Fits VRAM" and total_vram_gib > 0:
                if float(meta.get("size_gib", 0)) > total_vram_gib + 1.5:
                    continue

            row_bg = CARD if shown % 2 == 0 else CARD_ALT
            shown += 1
            row = tk.Frame(self.inner, bg=row_bg, padx=12, pady=8)
            row.pack(fill=tk.X)

            left = tk.Frame(row, bg=row_bg)
            left.pack(side=tk.LEFT, fill=tk.X, expand=True)
            title_txt = f"{'✓ ' if installed else ''}{meta['filename']}  ({meta['size_gib']} GiB)"
            tk.Label(
                left,
                text=title_txt,
                bg=row_bg,
                fg=GREEN if installed else FG,
                font=("Segoe UI Semibold", 9),
                anchor="w",
            ).pack(fill=tk.X)
            sub_txt = f"{meta['repo']}  ·  {meta['hw_note']}"
            is_split = False
            outside_models = False
            if installed_path is not None:
                is_split = installed_path.stem.lower().endswith("-01") and not Path(meta["filename"]).stem.lower().endswith("-01")
                outside_models = os.path.normcase(os.path.abspath(str(installed_path.parent))) != models_dir_norm
                if outside_models or is_split:
                    sub_txt += f"  ·  Found: {installed_path.parent}"
            tk.Label(
                left,
                text=sub_txt,
                bg=row_bg,
                fg=MUTED,
                font=("Segoe UI", 8),
                anchor="w",
                wraplength=500,
                justify=tk.LEFT,
            ).pack(fill=tk.X)

            if installed and installed_path is not None:
                if is_split and outside_models:
                    badge = f"Installed (split · {installed_path.drive or installed_path.parent.name})"
                elif is_split:
                    badge = "Installed (split)"
                elif outside_models:
                    badge = f"Installed ({installed_path.drive or installed_path.parent.name})"
                else:
                    badge = "Installed"
                actions = tk.Frame(row, bg=row_bg)
                actions.pack(side=tk.RIGHT, padx=(8, 0))
                tk.Label(actions, text=badge, bg=row_bg, fg=GREEN, font=("Segoe UI Semibold", 8), anchor="e").pack(fill=tk.X, pady=(0, 3))
                btn_row = tk.Frame(actions, bg=row_bg)
                btn_row.pack(anchor="e")
                make_btn(
                    btn_row,
                    "⚙ 4 Profiles",
                    lambda m=meta, p=installed_path: self._generate_profiles_for(m, p),
                    bg_color="#0f766e",
                    padx=8,
                    pady=3,
                ).pack(side=tk.LEFT, padx=(0, 4))
                make_btn(
                    btn_row,
                    "🗑 Delete",
                    lambda m=meta, p=installed_path: self._delete_installed_model(m, p),
                    bg_color="#7f1d1d",
                    padx=8,
                    pady=3,
                ).pack(side=tk.LEFT)
            else:
                make_btn(
                    row,
                    "⬇ Download",
                    lambda m=meta: self._trigger_download(m),
                    bg_color="#0369a1",
                    padx=10,
                    pady=4,
                ).pack(side=tk.RIGHT, padx=(8, 0))

        self.count_var.set(f"{installed_total} installed · {shown}/{len(downloadable)} shown")
        if shown == 0:
            tk.Label(
                self.inner,
                text="No models match the current search/filter.",
                bg=CARD,
                fg=MUTED,
                font=("Segoe UI", 9),
                pady=24,
            ).pack(fill=tk.X)

    def _generate_profiles_for(self, meta: dict, installed_path: Path) -> None:
        catalog_name = str(meta.get("filename") or installed_path.name)
        created = auto_create_model_profiles(
            catalog_name,
            hw=self.app.hw_mem,
            port=self.app._safe_port(),
            model_path=installed_path,
        )
        if created:
            self.app._on_profile_saved(created[0])
            names = "\n• ".join(p.name for p in created)
            messagebox.showinfo(
                "Profiles Created",
                f"Created {len(created)} profile(s) for {installed_path.name}:\n\n• {names}",
                parent=self,
            )
        else:
            messagebox.showinfo(
                "Profiles Exist",
                f"All 4 default profiles for {installed_path.name} already exist.",
                parent=self,
            )

    def _delete_installed_model(self, meta: dict, installed_path: Path) -> None:
        if self.app.proc is not None and self.app.proc.poll() is None:
            messagebox.showwarning(
                "Server Running",
                "Stop the running Basalt server before deleting model files.",
                parent=self,
            )
            return
        targets: list[Path] = [installed_path]
        stem = installed_path.stem
        if stem.lower().endswith("-01"):
            prefix = stem[:-3]
            for i in range(2, 20):
                sib = installed_path.with_name(f"{prefix}-{i:02d}{installed_path.suffix}")
                if sib.exists() or sib.is_symlink():
                    targets.append(sib)
        total_bytes = 0
        for t in targets:
            try:
                if not t.is_symlink():
                    total_bytes += t.stat().st_size
            except OSError:
                pass
        total_gib = total_bytes / (1024 ** 3)
        listing = "\n• ".join(str(t) for t in targets)
        if not messagebox.askyesno(
            "Delete Model Pack?",
            f"Permanently delete {len(targets)} file(s) (~{total_gib:.2f} GiB)?\n\n• {listing}\n\nThis cannot be undone.",
            parent=self,
        ):
            return
        errors: list[str] = []
        for t in targets:
            try:
                t.unlink(missing_ok=True)
            except OSError as exc:
                errors.append(f"{t.name}: {exc}")
        if errors:
            messagebox.showerror("Delete Error", "\n".join(errors), parent=self)
        else:
            self.app._append_log(f"[models] Deleted {len(targets)} file(s) (~{total_gib:.2f} GiB): {installed_path.name}\n")
        self._refresh_disk_header()
        self.app._refresh_profile_summary()
        self._populate()

    def _trigger_download(self, meta: dict) -> None:
        free_gib = shutil.disk_usage(state.APP_DIR).free / (1024 ** 3)
        warn = f"\n\nWARNING: Only {free_gib:.1f} GiB free on {state.APP_DIR.drive}!" if meta["size_gib"] > free_gib - 5 else ""
        if not messagebox.askyesno(
            "Download Model Pack?",
            f"Download {meta['filename']}\nSize: ~{meta['size_gib']} GiB from {meta['repo']}\nDestination: {state.MODELS_DIR}{warn}\n\nProgress streams in the Server Log.",
            parent=self,
        ):
            return
        self.app.start_model_download(meta["repo"], meta["filename"])
        self.destroy()

    def _refresh_catalog(self) -> None:
        self.refresh_btn.configure(state=tk.DISABLED)
        self.sync_status_var.set("Checking GitHub models.json...")

        def _worker() -> None:
            try:
                added, total_remote, stamp = sync_model_catalog_from_github()
                if added:
                    msg = f"Added {len(added)} new model(s) · {stamp}"
                else:
                    msg = f"Up to date ({total_remote} upstream) · {stamp}"
                self.after(0, lambda: self._on_refresh_done(msg, added))
            except Exception as exc:
                self.after(0, lambda e=exc: self._on_refresh_done(f"Sync failed: {e}", None))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_refresh_done(self, msg: str, added: list[str] | None) -> None:
        if not self.winfo_exists():
            return
        self.refresh_btn.configure(state=tk.NORMAL)
        self.sync_status_var.set(msg)
        if added is not None:
            self._populate()
            if added:
                self.app._append_log(f"[models] Catalog updated — added: {', '.join(added)}\n")
