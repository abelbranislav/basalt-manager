"""Split-pack & cross-drive storage manager dialog."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

from ..core import state
from ..core.storage import (
    _import_model_file,
    _is_secondary_part_name,
    create_ntfs_symlink,
    inspect_basalt_pack,
    move_file_with_progress,
    preview_split_plan,
)
from ..ui.theme import (
    ACCENT, AMBER, BG, BORDER, CARD, CARD_ALT, FG, GREEN, MUTED, RED,
    apply_window_icon, bind_mousewheel, make_btn,
)


class SplitStorageDialog(tk.Toplevel):
    """Configure model/Engram storage locations and split/link/rejoin .basalt packs across drives."""

    def __init__(self, app: BasaltManagerApp) -> None:
        super().__init__(app.root)
        self.app = app
        self.busy = False
        self.pack_map: dict[str, Path] = {}
        self.current_info: dict | None = None

        self.title("Split Pack & Storage Locations (Basalt v0.8.0+)")
        self.configure(bg=BG)
        self.transient(app.root)
        self.grab_set()
        apply_window_icon(self)

        cfg = state.load_manager_settings()
        self.weights_dir_var = tk.StringVar(value=cfg["weights_dir"])
        self.engram_dir_var = tk.StringVar(value=cfg["engram_dir"])
        self.weights_free_var = tk.StringVar(value="")
        self.engram_free_var = tk.StringVar(value="")
        self.pack_sel_var = tk.StringVar(value="")
        self.max_part_var = tk.StringVar(value=str(int(float(cfg.get("default_max_part_gb", 150.0)))))
        self.split_mode_var = tk.StringVar(value="inplace")
        self.move_nvme_var = tk.BooleanVar(value=True)
        self.verify_sha_var = tk.BooleanVar(value=True)
        self.status_var = tk.StringVar(value="Ready — select a .basalt pack to inspect or split.")
        self.progress_val = tk.DoubleVar(value=0.0)

        self._build_ui()
        self._refresh_disk_labels()
        self._refresh_pack_list()

        self.update_idletasks()
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        win_w = min(sw - 60, max(860, self.winfo_reqwidth() + 24))
        win_h = min(sh - 80, max(720, self.winfo_reqheight() + 24))
        self.minsize(min(win_w, 820), min(win_h, 660))
        px = max(20, app.root.winfo_rootx() + (app.root.winfo_width() - win_w) // 2)
        py = max(20, app.root.winfo_rooty() + (app.root.winfo_height() - win_h) // 2)
        self.geometry(f"{win_w}x{win_h}+{px}+{py}")
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self) -> None:
        outer = tk.Frame(self, bg=BG, padx=16, pady=14)
        outer.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            outer,
            text="Pack Splitter & Multi-Drive Storage Manager",
            bg=BG,
            fg=FG,
            font=("Segoe UI Semibold", 13),
        ).pack(anchor="w")
        tk.Label(
            outer,
            text="Keep large weight sections (Part 1) on your primary storage drive and stream the Engram lookup table (Part 2+) directly from a fast NVMe drive via NTFS symlink.",
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 9),
            wraplength=800,
            justify=tk.LEFT,
        ).pack(anchor="w", pady=(2, 10))

        # --- Card 1: Storage Locations ---
        loc_card = tk.Frame(outer, bg=CARD, padx=12, pady=10, highlightbackground=BORDER, highlightthickness=1)
        loc_card.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(loc_card, text="1. STORAGE LOCATIONS (SAVED TO manager_settings.json)", style="Section.TLabel").pack(anchor="w", pady=(0, 6))

        r1 = tk.Frame(loc_card, bg=CARD)
        r1.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(r1, text="Weights / Part 1 & HF Download Dir:", style="Card.TLabel", width=31).pack(side=tk.LEFT)
        ttk.Entry(r1, textvariable=self.weights_dir_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 6))
        make_btn(r1, "Browse...", self._browse_weights_dir, bg_color=BORDER, padx=10, pady=4).pack(side=tk.LEFT)
        tk.Label(r1, textvariable=self.weights_free_var, bg=CARD, fg=ACCENT, font=("Consolas", 8), width=26, anchor="e").pack(side=tk.LEFT, padx=(6, 0))

        r2 = tk.Frame(loc_card, bg=CARD)
        r2.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(r2, text="Fast NVMe Engram / Part 2+ Dir:", style="Card.TLabel", width=31).pack(side=tk.LEFT)
        ttk.Entry(r2, textvariable=self.engram_dir_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 6))
        make_btn(r2, "Browse...", self._browse_engram_dir, bg_color=BORDER, padx=10, pady=4).pack(side=tk.LEFT)
        tk.Label(r2, textvariable=self.engram_free_var, bg=CARD, fg=GREEN, font=("Consolas", 8), width=26, anchor="e").pack(side=tk.LEFT, padx=(6, 0))

        r3 = tk.Frame(loc_card, bg=CARD)
        r3.pack(fill=tk.X)
        make_btn(r3, "💾 Save Storage Locations", self._save_locations, bg_color="#0369a1", padx=10, pady=4).pack(side=tk.LEFT)
        tk.Label(
            r3,
            text="  Tip: Part 1 stays in Weights Dir; Part 2+ (Engram) moves to Fast NVMe Dir and is symlinked beside Part 1.",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 8),
        ).pack(side=tk.LEFT, padx=(6, 0))

        # --- Card 2: Pack Selection & Split Options ---
        opt_card = tk.Frame(outer, bg=CARD, padx=12, pady=10, highlightbackground=BORDER, highlightthickness=1)
        opt_card.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(opt_card, text="2. SELECT .BASALT PACK & SPLIT OPTIONS", style="Section.TLabel").pack(anchor="w", pady=(0, 6))

        p_row = tk.Frame(opt_card, bg=CARD)
        p_row.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(p_row, text="Model Pack:", style="Card.TLabel", width=13).pack(side=tk.LEFT)
        self.pack_cb = ttk.Combobox(p_row, textvariable=self.pack_sel_var, state="readonly")
        self.pack_cb.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 6))
        self.pack_cb.bind("<<ComboboxSelected>>", lambda _e: self._on_pack_selected())
        make_btn(p_row, "Browse Pack...", self._browse_pack_file, bg_color=BORDER, padx=10, pady=4).pack(side=tk.LEFT, padx=(0, 4))
        make_btn(p_row, "↻", self._refresh_pack_list, bg_color=BORDER, padx=8, pady=4).pack(side=tk.LEFT)

        s_row = tk.Frame(opt_card, bg=CARD)
        s_row.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(s_row, text="Max Part (GB):", style="Card.TLabel", width=13).pack(side=tk.LEFT)
        ttk.Entry(s_row, textvariable=self.max_part_var, width=10).pack(side=tk.LEFT, padx=(4, 6))
        make_btn(s_row, "Auto (Before Engram)", self._apply_auto_split_gb, bg_color="#0f766e", padx=10, pady=4).pack(side=tk.LEFT, padx=(0, 6))
        make_btn(s_row, "Preview Split Plan", self._preview_plan, bg_color=BORDER, padx=10, pady=4).pack(side=tk.LEFT, padx=(0, 12))

        tk.Radiobutton(
            s_row,
            text="In-Place (no 2nd copy)",
            variable=self.split_mode_var,
            value="inplace",
            bg=CARD,
            fg=FG,
            selectcolor=CARD_ALT,
            activebackground=CARD,
            activeforeground=ACCENT,
            font=("Segoe UI", 9),
        ).pack(side=tk.LEFT, padx=(0, 8))
        tk.Radiobutton(
            s_row,
            text="Copy Split (--out)",
            variable=self.split_mode_var,
            value="copy",
            bg=CARD,
            fg=FG,
            selectcolor=CARD_ALT,
            activebackground=CARD,
            activeforeground=ACCENT,
            font=("Segoe UI", 9),
        ).pack(side=tk.LEFT)

        c_row = tk.Frame(opt_card, bg=CARD)
        c_row.pack(fill=tk.X)
        ttk.Checkbutton(
            c_row,
            text="Move Part 2+ (Engram) to Fast NVMe Folder & Symlink beside Part 1",
            variable=self.move_nvme_var,
            style="Dark.TCheckbutton",
        ).pack(side=tk.LEFT, padx=(0, 14))
        ttk.Checkbutton(
            c_row,
            text="Verify SHA-256 section hashes after split",
            variable=self.verify_sha_var,
            style="Dark.TCheckbutton",
        ).pack(side=tk.LEFT)

        # --- Footer actions packed first so never clipped ---
        ftr = tk.Frame(outer, bg=BG)
        ftr.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))
        self.split_btn = make_btn(ftr, "✂ Split Pack & Link to NVMe", self._start_split, bg_color="#15803d")
        self.split_btn.pack(side=tk.LEFT, padx=(0, 6))
        self.reloc_btn = make_btn(ftr, "🔗 Relocate Part 2+ to NVMe", self._start_relocate, bg_color="#0369a1")
        self.reloc_btn.pack(side=tk.LEFT, padx=(0, 6))
        self.coloc_btn = make_btn(ftr, "📦 Co-locate Parts (Fix Symlink)", self._start_colocate, bg_color="#b45309")
        self.coloc_btn.pack(side=tk.LEFT, padx=(0, 6))
        self.join_btn = make_btn(ftr, "🧲 Rejoin Parts", self._start_rejoin, bg_color="#6d28d9")
        self.join_btn.pack(side=tk.LEFT)
        make_btn(ftr, "Close", self._on_close, bg_color=BORDER).pack(side=tk.RIGHT)

        # --- Progress bar & Inspector / Log Box ---
        prog_frame = tk.Frame(outer, bg=BG)
        prog_frame.pack(side=tk.BOTTOM, fill=tk.X, pady=(8, 0))
        tk.Label(prog_frame, textvariable=self.status_var, bg=BG, fg=ACCENT, font=("Consolas", 9), anchor="w").pack(fill=tk.X)
        self.prog_bar = ttk.Progressbar(prog_frame, variable=self.progress_val, maximum=100.0, mode="determinate")
        self.prog_bar.pack(fill=tk.X, pady=(4, 0))

        log_card = tk.Frame(outer, bg=CARD, padx=12, pady=10, highlightbackground=BORDER, highlightthickness=1)
        log_card.pack(fill=tk.BOTH, expand=True)
        ttk.Label(log_card, text="3. PACK SECTIONS, SPLIT PREVIEW & OPERATION LOG", style="Section.TLabel").pack(anchor="w", pady=(0, 6))
        self.out_box = scrolledtext.ScrolledText(
            log_card,
            bg="#0b1120",
            fg="#cbd5e1",
            font=("Consolas", 9),
            relief=tk.FLAT,
            state=tk.DISABLED,
            wrap=tk.WORD,
        )
        self.out_box.pack(fill=tk.BOTH, expand=True)

    def _log(self, text: str, clear: bool = False) -> None:
        self.out_box.configure(state=tk.NORMAL)
        if clear:
            self.out_box.delete("1.0", tk.END)
        self.out_box.insert(tk.END, text)
        self.out_box.see(tk.END)
        self.out_box.configure(state=tk.DISABLED)

    def _set_status(self, msg: str, pct: float | None = None) -> None:
        self.status_var.set(msg)
        if pct is not None:
            self.progress_val.set(max(0.0, min(100.0, pct)))

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        st = tk.DISABLED if busy else tk.NORMAL
        self.split_btn.configure(state=st)
        self.reloc_btn.configure(state=st)
        self.coloc_btn.configure(state=st)
        self.join_btn.configure(state=st)

    def _refresh_disk_labels(self) -> None:
        _, w_lbl = state.disk_free_info(Path(self.weights_dir_var.get().strip() or str(state.MODELS_DIR)))
        _, e_lbl = state.disk_free_info(Path(self.engram_dir_var.get().strip() or str(state.MODELS_DIR / "engram")))
        self.weights_free_var.set(w_lbl)
        self.engram_free_var.set(e_lbl)

    def _browse_weights_dir(self) -> None:
        d = filedialog.askdirectory(initialdir=self.weights_dir_var.get() or str(state.MODELS_DIR), title="Select Primary Weights / Part 1 Folder", parent=self)
        if d:
            self.weights_dir_var.set(d)
            self._refresh_disk_labels()
            self._refresh_pack_list()

    def _browse_engram_dir(self) -> None:
        init = self.engram_dir_var.get() or r"C:\\"
        if not Path(init).exists():
            init = Path(init).drive + "\\" if Path(init).drive else r"C:\\"
        d = filedialog.askdirectory(initialdir=init, title="Select Fast NVMe Engram / Part 2+ Folder", parent=self)
        if d:
            self.engram_dir_var.set(d)
            self._refresh_disk_labels()

    def _save_locations(self, silent: bool = False) -> bool:
        w = self.weights_dir_var.get().strip()
        e = self.engram_dir_var.get().strip()
        if not w or not e:
            messagebox.showerror("Invalid Path", "Both Weights folder and Fast NVMe Engram folder must be set.", parent=self)
            return False
        try:
            mp = float(self.max_part_var.get().strip() or "150")
        except ValueError:
            mp = 150.0
        state.save_manager_settings({"weights_dir": w, "engram_dir": e, "default_max_part_gb": mp})
        self._refresh_disk_labels()
        if not silent:
            self._set_status(f"Saved storage locations -> Weights: {w} | NVMe Engram: {e}")
            self.app._append_log(f"Updated storage locations: Weights={w} | NVMe Engram={e}\n")
        return True

    def _refresh_pack_list(self) -> None:
        self.pack_map.clear()
        dirs = []
        w_dir = Path(self.weights_dir_var.get().strip() or str(state.MODELS_DIR))
        e_dir = Path(self.engram_dir_var.get().strip() or str(state.MODELS_DIR / "engram"))
        for d in (w_dir, state.MODELS_DIR, e_dir):
            if d.exists() and d.resolve() not in [x.resolve() for x in dirs]:
                dirs.append(d)
        labels: list[str] = []
        for d in dirs:
            for p in sorted(d.glob("*.basalt")):
                if _is_secondary_part_name(p.name):
                    continue
                sz_gb = p.stat().st_size / 1e9 if p.exists() else 0.0
                lbl = f"{p.name}  ({sz_gb:.1f} GB · {d})"
                self.pack_map[lbl] = p
                labels.append(lbl)
        self.pack_cb.configure(values=labels)
        if labels:
            if self.pack_sel_var.get() not in self.pack_map:
                self.pack_sel_var.set(labels[0])
            self._on_pack_selected()
        else:
            self.pack_sel_var.set("")
            self.current_info = None
            self._log(
                f"No .basalt packs found in:\n  {w_dir}\n\n"
                "Download a model via Basalt Manager first (or click 'Browse Pack...').\n"
                "For DeepSeek-V4.1-Flash-1214 UD-IQ1_M:\n"
                "  1. Select a DeepSeek-V4.1-Flash-1214 profile in Basalt Manager and download it (~260 GB).\n"
                "  2. Return here, keep Max Part = 150 GB (or click 'Auto (Before Engram)'), and click 'Split Pack & Link to NVMe'.\n",
                clear=True,
            )

    def _browse_pack_file(self) -> None:
        f = filedialog.askopenfilename(
            initialdir=self.weights_dir_var.get() or str(state.MODELS_DIR),
            title="Select .basalt pack (single file or Part 1 -01.basalt)",
            filetypes=[("Basalt Model Pack", "*.basalt"), ("All Files", "*.*")],
            parent=self,
        )
        if not f:
            return
        p = Path(f)
        if _is_secondary_part_name(p.name):
            messagebox.showwarning("Part 2+ Selected", "Please select Part 1 (*-01.basalt) or a single-file .basalt pack.", parent=self)
            return
        lbl = f"{p.name}  ({p.stat().st_size / 1e9:.1f} GB · {p.parent})"
        self.pack_map[lbl] = p
        self.pack_cb.configure(values=list(self.pack_map.keys()))
        self.pack_sel_var.set(lbl)
        self._on_pack_selected()

    def _selected_pack_path(self) -> Path | None:
        return self.pack_map.get(self.pack_sel_var.get())

    def _on_pack_selected(self) -> None:
        p = self._selected_pack_path()
        if not p or not p.exists():
            return
        try:
            info = inspect_basalt_pack(p)
            self.current_info = info
        except Exception as exc:
            self.current_info = None
            self._log(f"Could not inspect {p}:\n  {exc}\n", clear=True)
            return

        lines = [
            f"Pack: {p}",
            f"Format: BASALTMF v{info['version']}  |  Parts: {info['part_count']}  |  Total sections: {info['total_bytes'] / 1e9:.2f} GB ({info['total_bytes'] / (1024**3):.2f} GiB)",
            "",
            "Part files on disk:",
        ]
        for pt in info["parts"]:
            sym = f"  [SYMLINK -> {pt['target']}]" if pt["is_symlink"] else ""
            lines.append(f"  Part {pt['part']:02d}: {Path(pt['path']).name:<50} {pt['size'] / 1e9:7.2f} GB{sym}")
        lines.append("")
        lines.append("Sections:")
        for s in info["sections"]:
            mark = "  <-- ENGRAM LOOKUP TABLE (fast NVMe target)" if s["index"] == info["engram_idx"] else ""
            lines.append(
                f"  [P{s['part'] + 1:02d}] {s['name']:<30} {s['size'] / 1e9:7.2f} GB ({s['size'] / (1024**3):6.2f} GiB){mark}"
            )
        if info["has_engram"] and info["auto_split_gb"]:
            lines.append("")
            lines.append(
                f"Auto Engram boundary detected: sections before Engram = {info['bytes_before_engram'] / 1e9:.2f} GB, "
                f"Engram + tail = {info['engram_tail_bytes'] / 1e9:.2f} GB."
            )
            lines.append(f"Recommended Max Part Size: {int(info['auto_split_gb'])} GB (puts weights in Part 1 and Engram in Part 2).")
        self._log("\n".join(lines) + "\n", clear=True)
        self._set_status(f"Inspected {p.name} ({info['part_count']} part(s), {info['total_bytes'] / 1e9:.1f} GB)")

    def _apply_auto_split_gb(self) -> None:
        if not self.current_info:
            messagebox.showinfo("No Pack", "Select a .basalt pack first.", parent=self)
            return
        if self.current_info.get("auto_split_gb"):
            val = int(self.current_info["auto_split_gb"])
            self.max_part_var.set(str(val))
            self._preview_plan()
        else:
            messagebox.showinfo(
                "No Engram Section",
                "This pack does not have an Engram/PLE lookup section (for example Qwen4-35B or Gemma 4). You can still enter any custom Max Part Size in GB.",
                parent=self,
            )

    def _preview_plan(self) -> None:
        p = self._selected_pack_path()
        if not p or not p.exists():
            messagebox.showinfo("No Pack", "Select a .basalt pack first.", parent=self)
            return
        try:
            max_gb = float(self.max_part_var.get().strip())
            if max_gb <= 0:
                raise ValueError("Max Part Size must be positive.")
            plan = preview_split_plan(p, max_gb)
        except Exception as exc:
            messagebox.showerror("Split Plan Error", str(exc), parent=self)
            return

        engram_dir = Path(self.engram_dir_var.get().strip() or str(state.MODELS_DIR / "engram"))
        lines = [f"\n--- SPLIT PLAN PREVIEW (limit = {max_gb:.1f} GB -> {plan['part_count']} part(s)) ---"]
        for pt in plan["parts"]:
            dest = str(p.parent) if (pt["part"] == 1 or not self.move_nvme_var.get()) else f"{engram_dir} (symlinked in {p.parent})"
            secs = ", ".join(pt["sections"])
            lines.append(f"  Part {pt['part']:02d}: {pt['filename']}  ({pt['size'] / 1e9:.2f} GB) -> {dest}")
            lines.append(f"          sections: {secs}")
        self._log("\n".join(lines) + "\n")

    def _check_server_idle(self) -> bool:
        if self.app.proc is not None and self.app.proc.poll() is None:
            if not messagebox.askyesno(
                "Stop Running Basalt Server?",
                "Basalt server is currently running and may lock the model pack.\nStop it now before modifying pack files?",
                parent=self,
            ):
                return False
            self.app._stop_server()
        return True

    def _start_split(self) -> None:
        if self.busy:
            return
        p = self._selected_pack_path()
        if not p or not p.exists():
            messagebox.showinfo("No Pack", "Select a .basalt pack first.", parent=self)
            return
        if not self._save_locations(silent=True) or not self._check_server_idle():
            return
        try:
            max_gb = float(self.max_part_var.get().strip())
            plan = preview_split_plan(p, max_gb)
        except Exception as exc:
            messagebox.showerror("Invalid Split Plan", str(exc), parent=self)
            return

        if plan["part_count"] <= 1:
            messagebox.showinfo(
                "Already Fits One File",
                f"At {max_gb:.1f} GB max part size, this pack fits in a single file ({plan['parts'][0]['size'] / 1e9:.1f} GB).\nLower Max Part Size (or click 'Auto (Before Engram)') to split it.",
                parent=self,
            )
            return

        mode = self.split_mode_var.get()
        if mode == "inplace" and self.current_info and self.current_info["part_count"] > 1:
            messagebox.showinfo(
                "Already Split",
                "This pack is already split into multiple parts.\nUse 'Relocate Part 2+ to NVMe' to move Part 2+, or select 'Copy Split (--out)' to re-split with a new limit.",
                parent=self,
            )
            return

        move_nvme = self.move_nvme_var.get()
        engram_dir = Path(self.engram_dir_var.get().strip())
        later_gb = sum(pt["size"] for pt in plan["parts"][1:]) / 1e9
        if move_nvme:
            free_gb, free_lbl = state.disk_free_info(engram_dir)
            if free_gb < later_gb + 2.0:
                messagebox.showerror(
                    "Not Enough Space on NVMe Folder",
                    f"Part 2+ needs {later_gb:.1f} GB, but {engram_dir} only has {free_lbl}.",
                    parent=self,
                )
                return

        out_dir: Path | None = None
        if mode == "copy":
            chosen = filedialog.askdirectory(initialdir=str(p.parent), title="Select Empty Output Folder for Copy Split", parent=self)
            if not chosen:
                return
            out_dir = Path(chosen)
            free_out, out_lbl = state.disk_free_info(out_dir)
            need_gb = sum(pt["size"] for pt in plan["parts"]) / 1e9
            if free_out < need_gb + 2.0:
                messagebox.showerror("Not Enough Space", f"Copy split needs {need_gb:.1f} GB, but {out_dir} has {out_lbl}.", parent=self)
                return

        summary = (
            f"Split {p.name} into {plan['part_count']} parts (max {max_gb:.1f} GB)?\n\n"
            f"• Mode: {'In-place (chunked, resumable, no 2nd copy)' if mode == 'inplace' else f'Copy split -> {out_dir}'}\n"
            f"• Part 1: {plan['parts'][0]['filename']} ({plan['parts'][0]['size'] / 1e9:.1f} GB)\n"
            f"• Part 2+: {later_gb:.1f} GB"
            + (f" -> move to {engram_dir} & symlink back" if move_nvme else " (keep in same folder)")
            + f"\n• Verify SHA-256: {'Yes' if self.verify_sha_var.get() else 'No'}"
        )
        if not messagebox.askyesno("Confirm Split", summary, parent=self):
            return

        self._set_busy(True)
        self._set_status("Starting split...", 2.0)
        verify = self.verify_sha_var.get()

        def _worker() -> None:
            try:
                mf = _import_model_file()
                limit = int(max_gb * 1e9)
                self.after(0, lambda: self._log(f"\n>>> Starting {'in-place' if mode == 'inplace' else 'copy'} split of {p.name} (limit {max_gb:.1f} GB)...\n"))
                self.app.log_queue.put(f"\n>>> Split Pack: {p.name} (limit {max_gb:.1f} GB, mode={mode})\n")

                if mode == "inplace":
                    self.after(0, lambda: self._set_status("Splitting in-place (moving tail sections chunk-by-chunk)...", 15.0))
                    files = mf.split_in_place(str(p), limit)
                else:
                    assert out_dir is not None
                    self.after(0, lambda: self._set_status(f"Copy-splitting into {out_dir}...", 15.0))
                    files = mf.resplit(str(p), str(out_dir), limit)

                for fpath in files:
                    sz = Path(fpath).stat().st_size / 1e9
                    self.after(0, lambda fp=fpath, s=sz: self._log(f"  Created: {fp} ({s:.2f} GB)\n"))

                if verify:
                    self.after(0, lambda: self._set_status("Verifying SHA-256 hashes of all sections...", 55.0))
                    self.after(0, lambda: self._log(">>> Verifying section SHA-256 hashes...\n"))
                    bad = mf.verify_all(files[0])
                    if bad:
                        raise ValueError("Hash verification failed for sections: " + ", ".join(bad))
                    self.after(0, lambda: self._log("  ✓ Every section matches its SHA-256 hash.\n"))

                if move_nvme and len(files) > 1:
                    engram_dir.mkdir(parents=True, exist_ok=True)
                    for idx, part_str in enumerate(files[1:], start=2):
                        src_part = Path(part_str)
                        dst_part = engram_dir / src_part.name
                        self.after(0, lambda sp=src_part, dp=dst_part: self._log(f">>> Moving Part {idx:02d} to NVMe: {sp} -> {dp}\n"))

                        def _prog(msg: str, pct: float) -> None:
                            overall = 60.0 + pct * 0.35
                            self.after(0, lambda m=msg, v=overall: self._set_status(m, v))

                        move_file_with_progress(src_part, dst_part, progress_cb=_prog)
                        self.after(0, lambda: self._set_status(f"Creating NTFS symlink for {src_part.name}...", 96.0))
                        ok_sym, sym_msg = create_ntfs_symlink(src_part, dst_part)
                        if not ok_sym:
                            raise RuntimeError(f"Moved {dst_part}, but symlink failed: {sym_msg}")
                        self.after(0, lambda sp=src_part, dp=dst_part, sm=sym_msg: self._log(f"  ✓ Linked {sp} -> {dp} ({sm})\n"))

                self.after(0, lambda: self._set_status("✓ Split & NVMe link complete!", 100.0))
                self.app.log_queue.put(f"<<< Split Pack finished: {files[0]}\n")
                self.after(0, self._on_op_done)
            except Exception as exc:
                self.after(0, lambda e=exc: self._on_op_error("Split Failed", str(e)))

        threading.Thread(target=_worker, daemon=True).start()

    def _start_relocate(self) -> None:
        if self.busy:
            return
        p = self._selected_pack_path()
        if not p or not p.exists() or not self.current_info:
            messagebox.showinfo("No Pack", "Select an already-split Part 1 (*-01.basalt) pack first.", parent=self)
            return
        if self.current_info["part_count"] <= 1:
            messagebox.showinfo("Single-File Pack", "This pack is a single file. Click 'Split Pack & Link to NVMe' first.", parent=self)
            return
        if not self._save_locations(silent=True) or not self._check_server_idle():
            return

        engram_dir = Path(self.engram_dir_var.get().strip())
        later_parts = self.current_info["parts"][1:]
        need_gb = sum(pt["size"] for pt in later_parts) / 1e9
        free_gb, free_lbl = state.disk_free_info(engram_dir)
        # Only check free space if target drive differs from current real location
        need_cross = any(
            Path(pt["target"] if pt["is_symlink"] else pt["path"]).drive.lower() != engram_dir.drive.lower()
            for pt in later_parts
        )
        if need_cross and free_gb < need_gb + 2.0:
            messagebox.showerror("Not Enough Space", f"Part 2+ needs {need_gb:.1f} GB, but {engram_dir} has {free_lbl}.", parent=self)
            return

        if not messagebox.askyesno(
            "Relocate Part 2+ to NVMe?",
            f"Move {len(later_parts)} secondary part(s) ({need_gb:.1f} GB) to:\n{engram_dir}\n\nand symlink them beside {p.name}?",
            parent=self,
        ):
            return

        self._set_busy(True)
        self._set_status("Relocating Part 2+...", 5.0)

        def _worker() -> None:
            try:
                engram_dir.mkdir(parents=True, exist_ok=True)
                for pt in later_parts:
                    link_p = Path(pt["path"])
                    real_src = Path(pt["target"]) if pt["is_symlink"] else link_p
                    dst_p = engram_dir / link_p.name
                    if real_src.resolve() == dst_p.resolve() if dst_p.exists() else False:
                        self.after(0, lambda dp=dst_p: self._log(f"  Already at {dp}.\n"))
                        continue
                    self.after(0, lambda rs=real_src, dp=dst_p: self._log(f">>> Moving {rs} -> {dp}\n"))
                    move_file_with_progress(
                        real_src,
                        dst_p,
                        progress_cb=lambda m, pct: self.after(0, lambda msg=m, v=pct: self._set_status(msg, v * 0.9)),
                    )
                    if link_p.is_symlink():
                        link_p.unlink()
                    if link_p.resolve() != dst_p.resolve():
                        ok_sym, sym_msg = create_ntfs_symlink(link_p, dst_p)
                        if not ok_sym:
                            raise RuntimeError(f"Moved to {dst_p}, but symlink failed: {sym_msg}")
                        self.after(0, lambda lp=link_p, dp=dst_p, sm=sym_msg: self._log(f"  ✓ Symlinked {lp} -> {dp} ({sm})\n"))
                self.after(0, lambda: self._set_status("✓ Relocate & symlink complete!", 100.0))
                self.after(0, self._on_op_done)
            except Exception as exc:
                self.after(0, lambda e=exc: self._on_op_error("Relocate Failed", str(e)))

        threading.Thread(target=_worker, daemon=True).start()

    def _start_colocate(self) -> None:
        """Move all parts of a split pack into one real folder (no symlinks) and update configs."""
        if self.busy:
            return
        p = self._selected_pack_path()
        if not p or not p.exists() or not self.current_info:
            messagebox.showinfo("No Pack", "Select a split Part 1 (*-01.basalt) pack first.", parent=self)
            return
        if self.current_info["part_count"] <= 1:
            messagebox.showinfo("Single File", "This pack is already a single file (no symlinks to fix).", parent=self)
            return
        if not self._check_server_idle():
            return

        # Default to the fast NVMe engram folder if Part 2 is already there, else Part 1's folder
        engram_dir = Path(self.engram_dir_var.get().strip() or str(state.MODELS_DIR / "engram"))
        default_dst = engram_dir if engram_dir.exists() else p.parent
        dst_str = filedialog.askdirectory(
            initialdir=str(default_dst),
            title="Select ONE Folder to Hold All Parts (No Symlinks — Fixes Basalt v0.8.0 Windows Bug)",
            parent=self,
        )
        if not dst_str:
            return
        dst_dir = Path(dst_str)
        dst_dir.mkdir(parents=True, exist_ok=True)

        parts = self.current_info["parts"]
        to_move: list[tuple[Path, Path, Path]] = []  # (link_or_orig, real_src, dst_file)
        need_bytes = 0
        for pt in parts:
            orig_p = Path(pt["path"])
            real_src = Path(pt["target"]) if pt["is_symlink"] else orig_p
            dst_file = dst_dir / orig_p.name
            already_there = dst_file.exists() and (not dst_file.is_symlink()) and real_src.resolve() == dst_file.resolve()
            if not already_there:
                # Only count extra free space if moving across drives
                if real_src.drive.lower() != dst_dir.drive.lower():
                    need_bytes += int(pt.get("size", 0))
                to_move.append((orig_p, real_src, dst_file))

        free_gb, free_lbl = state.disk_free_info(dst_dir)
        need_gb = need_bytes / 1e9
        if need_gb > 0 and free_gb < need_gb + 2.0:
            messagebox.showerror(
                "Not Enough Space",
                f"Moving remaining part(s) needs {need_gb:.1f} GB on {dst_dir}, but only {free_lbl}.",
                parent=self,
            )
            return

        plan_lines = "\n".join(
            f"• Move {rs} -> {df}" for _op, rs, df in to_move
        ) or "• Remove symlinks (all real parts already in target folder)"
        if not messagebox.askyesno(
            "Co-locate All Parts (Fix Windows Symlink Bug)?",
            f"Basalt v0.8.0 on Windows rejects symlinked .basalt parts ('not this pack').\n\n"
            f"Destination folder: {dst_dir}\n{plan_lines}\n\n"
            f"Any symlinks will be removed and matching basalt_config*.json profiles will automatically point to {dst_dir / p.name}.\n\nProceed?",
            parent=self,
        ):
            return

        self._set_busy(True)
        self._set_status("Co-locating parts (removing symlinks)...", 5.0)
        old_first_name = p.name
        new_first_path = dst_dir / old_first_name

        def _worker() -> None:
            try:
                # Remove stale symlinks first
                for pt in parts:
                    lp = Path(pt["path"])
                    if lp.is_symlink():
                        lp.unlink()
                        self.after(0, lambda x=lp: self._log(f">>> Removed symlink: {x}\n"))

                n_moves = max(1, len(to_move))
                for idx, (_op, real_src, dst_file) in enumerate(to_move):
                    self.after(0, lambda rs=real_src, df=dst_file: self._log(f">>> Moving {rs} -> {df}\n"))
                    if dst_file.is_symlink():
                        dst_file.unlink()
                    move_file_with_progress(
                        real_src,
                        dst_file,
                        progress_cb=lambda m, pct, i=idx: self.after(
                            0,
                            lambda msg=m, v=((i * 100.0 + pct) / n_moves) * 0.92: self._set_status(msg, v),
                        ),
                    )
                    self.after(0, lambda df=dst_file: self._log(f"  ✓ Ready: {df}\n"))

                # Update any basalt_config*.json referencing this -01.basalt filename
                try:
                    rel_model = new_first_path.relative_to(state.APP_DIR).as_posix()
                except ValueError:
                    rel_model = new_first_path.as_posix()

                updated_cfgs: list[str] = []
                for cfg_file in state.APP_DIR.glob("basalt_config*.json"):
                    if cfg_file.name.endswith((".totals.json", ".prev.json")):
                        continue
                    try:
                        cdata = json.loads(cfg_file.read_text(encoding="utf-8"))
                        models = cdata.get("models") or []
                        changed = False
                        for entry in models:
                            mstr = str(entry.get("model", ""))
                            if Path(mstr).name.lower() == old_first_name.lower() and mstr != rel_model:
                                entry["model"] = rel_model
                                changed = True
                        if changed:
                            cfg_file.write_text(json.dumps(cdata, indent=2) + "\n", encoding="utf-8")
                            updated_cfgs.append(cfg_file.name)
                    except Exception:
                        pass

                if updated_cfgs:
                    self.after(
                        0,
                        lambda u=updated_cfgs, r=rel_model: self._log(
                            f">>> Updated model path to '{r}' in: {', '.join(u)}\n"
                        ),
                    )

                self.after(0, lambda: self._set_status("✓ All parts co-located (no symlinks) — ready to launch!", 100.0))
                self.after(0, self._on_op_done)
            except Exception as exc:
                self.after(0, lambda e=exc: self._on_op_error("Co-locate Failed", str(e)))

        threading.Thread(target=_worker, daemon=True).start()

    def _start_rejoin(self) -> None:
        if self.busy:
            return
        p = self._selected_pack_path()
        if not p or not p.exists() or not self.current_info:
            messagebox.showinfo("No Pack", "Select a split Part 1 (*-01.basalt) pack first.", parent=self)
            return
        if self.current_info["part_count"] <= 1:
            messagebox.showinfo("Single File", "This pack is already a single .basalt file.", parent=self)
            return
        if not self._check_server_idle():
            return

        out_dir = Path(
            filedialog.askdirectory(
                initialdir=str(p.parent),
                title="Select Destination Folder for Rejoined Single .basalt File",
                parent=self,
            )
            or ""
        )
        if not str(out_dir):
            return
        need_gb = self.current_info["total_bytes"] / 1e9
        free_gb, free_lbl = state.disk_free_info(out_dir)
        if free_gb < need_gb + 2.0:
            messagebox.showerror("Not Enough Space", f"Rejoined file needs {need_gb:.1f} GB, but {out_dir} has {free_lbl}.", parent=self)
            return
        if not messagebox.askyesno(
            "Rejoin Parts?",
            f"Merge all {self.current_info['part_count']} parts (~{need_gb:.1f} GB) into one single .basalt file in:\n{out_dir}?\n\n(Original parts are kept until you delete them.)",
            parent=self,
        ):
            return

        self._set_busy(True)
        self._set_status("Rejoining parts into single .basalt file...", 15.0)

        def _worker() -> None:
            try:
                mf = _import_model_file()
                self.after(0, lambda: self._log(f"\n>>> Rejoining {p.name} into {out_dir}...\n"))
                files = mf.resplit(str(p), str(out_dir), limit=10**13)
                self.after(0, lambda fp=files[0]: self._log(f"  ✓ Created single pack: {fp}\n"))
                self.after(0, lambda: self._set_status("✓ Rejoin complete!", 100.0))
                self.after(0, self._on_op_done)
            except Exception as exc:
                self.after(0, lambda e=exc: self._on_op_error("Rejoin Failed", str(e)))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_op_done(self) -> None:
        self._set_busy(False)
        self._refresh_disk_labels()
        self._refresh_pack_list()
        self.app._refresh_profile_summary()
        messagebox.showinfo("Done", "Pack storage operation finished successfully.", parent=self)

    def _on_op_error(self, title: str, err: str) -> None:
        self._set_busy(False)
        self._set_status(f"Error: {err}", 0.0)
        self._log(f"\n✗ {title}: {err}\n")
        messagebox.showerror(title, err, parent=self)

    def _on_close(self) -> None:
        if self.busy:
            messagebox.showwarning("Operation Running", "Please wait until the split/move finishes.", parent=self)
            return
        self.destroy()
