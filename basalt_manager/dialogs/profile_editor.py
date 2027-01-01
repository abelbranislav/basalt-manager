"""Visual multi-model Profile Wizard dialog."""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk

from ..core import state
from ..core.calibration import estimate_profile_speed
from ..core.catalog import (
    MODEL_CATALOG,
    PROFILE_LABELS,
    find_catalog_entry,
    find_installed_model_path,
    friendly_profile_label,
    validate_basalt_config_dict,
)
from ..core.hardware import estimate_profile_memory
from ..ui.theme import (
    ACCENT, ACCENT_DARK, ADAPT_OPTIONS, AMBER, BG, BORDER, CARD, CARD_ALT, CHECKPOINT_POOL_OPTIONS,
    CONTEXT_PRESETS, CONV_CACHE_OPTIONS, DRAFTER_OPTIONS, FG, GPU_LAYOUTS, GREEN,
    KV_ALL_OPTIONS, KV_STREAM_OPTIONS, MUTED, PEER_RESERVE_OPTIONS, PROMPT_CACHE_OPTIONS,
    RED, RESIDENT_BUDGET_OPTIONS, ROUTE_PRIOR_OPTIONS, ROUTE_TAIL_SKIP_OPTIONS,
    SLOT_PRESETS, STALL_SECONDS_OPTIONS, VISION_OPTIONS, VRAM_RESERVE_OPTIONS,
    WORKER_OPTIONS, apply_window_icon, bind_mousewheel, make_btn,
)


class ProfileEditorDialog(tk.Toplevel):
    """User-friendly visual profile wizard supporting all Basalt models."""

    def __init__(self, app: BasaltManagerApp, cfg_path: Path, on_saved, create_new: bool = False) -> None:
        super().__init__(app.root)
        self.app = app
        self.parent = app.root
        self.cfg_path = cfg_path
        self.on_saved = on_saved
        self.create_new = create_new
        self.original_data: dict = self._load_json(cfg_path)
        self.model_choices: list[tuple[str, str, dict | None]] = []

        self.title("Create New Profile" if create_new else f"Configure Profile — {cfg_path.name}")
        self.configure(bg=BG)
        self.transient(self.parent)
        self.grab_set()
        apply_window_icon(self)

        self._build_model_choices()
        self._init_vars()
        self._build_ui()
        self._load_values_into_ui()
        self._update_live_estimates()

        # Auto-fit to requested content size cleanly (never clip footer buttons)
        self.update_idletasks()
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        req_w = max(920, self.winfo_reqwidth() + 24)
        req_h = max(750, self.winfo_reqheight() + 24)
        win_w = min(sw - 60, req_w)
        win_h = min(sh - 80, req_h)
        self.minsize(min(win_w, 880), min(win_h, 710))
        px = self.parent.winfo_rootx() + (self.parent.winfo_width() - win_w) // 2
        py = self.parent.winfo_rooty() + (self.parent.winfo_height() - win_h) // 2
        px = max(20, min(px, sw - win_w - 20))
        py = max(20, min(py, sh - win_h - 40))
        self.geometry(f"{win_w}x{win_h}+{px}+{py}")

    def _build_model_choices(self) -> None:
        self.model_choices = []
        known_files = set()
        for item in MODEL_CATALOG:
            rel = f"models/{item['filename']}"
            exists = (state.APP_DIR / rel).exists()
            tag = "✓ " if exists else "⬇ "
            self.model_choices.append((tag + item["label"], rel, item))
            known_files.add(item["filename"].lower())

        # Include any local custom .basalt files in models/
        if state.MODELS_DIR.exists():
            for p in sorted(state.MODELS_DIR.glob("*.basalt")):
                if p.name.lower() not in known_files:
                    self.model_choices.append((f"✓ Local — {p.name}", f"models/{p.name}", None))

    @staticmethod
    def _load_json(path: Path) -> dict:
        if path.exists():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {
            "version": 2,
            "models": [{"model": "models/Qwen4-35B-A3B-NVFP4.basalt", "alias": "qwen4-35b-a3b"}],
            "engine": {"resident-experts": True},
            "server": {"host": "127.0.0.1", "port": 8091},
        }

    def _init_vars(self) -> None:
        self.model_label = tk.StringVar(value=self.model_choices[0][0] if self.model_choices else "")
        self.model_status_var = tk.StringVar(value="")

        self.ctx_val = tk.IntVar(value=131072)
        self.kv_label = tk.StringVar(value=KV_ALL_OPTIONS[0][0])
        self.kv_stream_label = tk.StringVar(value=KV_STREAM_OPTIONS[0][0])

        self.slots_val = tk.IntVar(value=1)
        self.conv_cache_label = tk.StringVar(value=CONV_CACHE_OPTIONS[0][0])
        self.ckpt_pool_label = tk.StringVar(value=CHECKPOINT_POOL_OPTIONS[0][0])
        self.prompt_cache_label = tk.StringVar(value=PROMPT_CACHE_OPTIONS[0][0])

        self.gpu_layout_label = tk.StringVar(value=GPU_LAYOUTS[0][0])
        self.vram_reserve_label = tk.StringVar(value=VRAM_RESERVE_OPTIONS[2][0])
        self.peer_reserve_label = tk.StringVar(value=PEER_RESERVE_OPTIONS[1][0])

        self.drafter_label = tk.StringVar(value=DRAFTER_OPTIONS[0][0])
        self.vision_label = tk.StringVar(value=VISION_OPTIONS[0][0])
        self.ple_ram_var = tk.BooleanVar(value=True)
        self.gpu_prefill_var = tk.BooleanVar(value=False)
        self.resident_exp_var = tk.BooleanVar(value=True)
        self.workers_label = tk.StringVar(value=WORKER_OPTIONS[0][0])
        self.adapt_label = tk.StringVar(value=ADAPT_OPTIONS[1][0])

        # Advanced engine & routing controls (per-dialog lists preserve custom values not in presets)
        self._rb_options = list(RESIDENT_BUDGET_OPTIONS)
        self._ss_options = list(STALL_SECONDS_OPTIONS)
        self._rp_options = list(ROUTE_PRIOR_OPTIONS)
        self._rt_options = list(ROUTE_TAIL_SKIP_OPTIONS)
        self.resident_budget_label = tk.StringVar(value=self._rb_options[0][0])
        self.stall_seconds_label = tk.StringVar(value=self._ss_options[0][0])
        self.route_prior_label = tk.StringVar(value=self._rp_options[0][0])
        self.route_tail_skip_label = tk.StringVar(value=self._rt_options[0][0])
        self.grammar_var = tk.BooleanVar(value=False)

        self.new_name_var = tk.StringVar(value="custom")
        self.estimate_var = tk.StringVar(value="")
        self.mem_fit_var = tk.StringVar(value="")
        self.hint_var = tk.StringVar(value="")
        self.last_mem_report: dict = {"status": "ok", "messages": []}
        self.ctx_buttons: dict[int, tk.Button] = {}
        self.slot_buttons: dict[int, tk.Button] = {}

    def _build_ui(self) -> None:
        outer = tk.Frame(self, bg=BG, padx=16, pady=12)
        outer.pack(fill=tk.BOTH, expand=True)

        # Header
        hdr = tk.Frame(outer, bg=BG)
        hdr.pack(fill=tk.X, pady=(0, 8))
        if self.create_new:
            tk.Label(hdr, text="Create New Profile", bg=BG, fg=FG, font=("Segoe UI Semibold", 13)).pack(side=tk.LEFT)
            name_box = tk.Frame(hdr, bg=BG)
            name_box.pack(side=tk.RIGHT)
            tk.Label(name_box, text="Profile name:", bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=(0, 6))
            self.new_name_entry = ttk.Entry(name_box, textvariable=self.new_name_var, width=24)
            self.new_name_entry.pack(side=tk.LEFT)
            self.new_name_entry.focus_set()
            self.new_name_entry.selection_range(0, tk.END)
        else:
            tk.Label(
                hdr,
                text=f"Profile Wizard · {friendly_profile_label(self.cfg_path)}",
                bg=BG,
                fg=FG,
                font=("Segoe UI Semibold", 13),
            ).pack(side=tk.LEFT)
            tk.Label(hdr, text=self.cfg_path.name, bg=CARD, fg=MUTED, font=("Consolas", 9), padx=8, pady=3).pack(side=tk.RIGHT)

        # Model Selection Card (full width across top)
        m_card = tk.Frame(outer, bg=CARD, padx=14, pady=9, highlightbackground=BORDER, highlightthickness=1)
        m_card.pack(fill=tk.X, pady=(0, 8))

        m_top = tk.Frame(m_card, bg=CARD)
        m_top.pack(fill=tk.X)
        ttk.Label(m_top, text="SUPPORTED MODEL PACK", style="Section.TLabel").pack(side=tk.LEFT)
        tk.Label(m_top, textvariable=self.model_status_var, bg=CARD, fg=MUTED, font=("Segoe UI", 9)).pack(side=tk.RIGHT)

        m_row = tk.Frame(m_card, bg=CARD)
        m_row.pack(fill=tk.X, pady=(6, 0))
        self.model_cb = ttk.Combobox(
            m_row,
            textvariable=self.model_label,
            values=[x[0] for x in self.model_choices],
            state="readonly",
        )
        self.model_cb.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.model_cb.bind("<<ComboboxSelected>>", lambda _e: self._on_model_selected(apply_defaults=True))

        make_btn(m_row, "Apply Defaults", lambda: self._on_model_selected(apply_defaults=True), bg_color=BORDER, padx=10, pady=4).pack(
            side=tk.LEFT, padx=(6, 0)
        )
        self.dl_model_btn = make_btn(m_row, "⬇ Download", self._download_selected_model, bg_color="#0369a1", padx=10, pady=4)
        self.dl_model_btn.pack(side=tk.LEFT, padx=(4, 0))

        # Live estimate + Memory Fit banner
        est_bar = tk.Frame(outer, bg=CARD_ALT, padx=12, pady=7, highlightbackground=BORDER, highlightthickness=1)
        est_bar.pack(fill=tk.X, pady=(0, 8))
        tk.Label(
            est_bar,
            textvariable=self.estimate_var,
            bg=CARD_ALT,
            fg=ACCENT,
            font=("Segoe UI Semibold", 9),
            anchor="w",
        ).pack(fill=tk.X)
        self.mem_fit_lbl = tk.Label(
            est_bar,
            textvariable=self.mem_fit_var,
            bg=CARD_ALT,
            fg=GREEN,
            font=("Consolas", 9, "bold"),
            anchor="w",
        )
        self.mem_fit_lbl.pack(fill=tk.X, pady=(3, 0))

        # Pack footer & hint strip at BOTTOM first so action buttons never get clipped
        ftr = tk.Frame(outer, bg=BG)
        ftr.pack(side=tk.BOTTOM, fill=tk.X, pady=(4, 0))
        if not self.create_new:
            make_btn(ftr, "Open Raw JSON", self._open_raw_json, bg_color=BORDER).pack(side=tk.LEFT, padx=(0, 6))
            if self.cfg_path.name != "basalt_config.json":
                make_btn(ftr, "Rename...", self._rename_profile, bg_color=BORDER).pack(side=tk.LEFT, padx=(0, 6))
                make_btn(ftr, "Delete Profile", self._delete_profile, bg_color="#7f1d1d").pack(side=tk.LEFT)

            make_btn(ftr, "✓ Save Profile", self._save_current, bg_color="#15803d").pack(side=tk.RIGHT, padx=(6, 0))
            make_btn(ftr, "Save As New...", self._save_as_new, bg_color="#0369a1").pack(side=tk.RIGHT, padx=(6, 0))
        else:
            make_btn(ftr, "✓ Create Profile", self._create_new_profile, bg_color="#15803d").pack(side=tk.RIGHT, padx=(6, 0))
        make_btn(ftr, "Cancel", self.destroy, bg_color=BORDER).pack(side=tk.RIGHT)

        self.hint_lbl = tk.Label(
            outer,
            textvariable=self.hint_var,
            bg=BG,
            fg=AMBER,
            font=("Segoe UI", 9),
            anchor="w",
            wraplength=880,
            justify=tk.LEFT,
        )
        self.hint_lbl.pack(side=tk.BOTTOM, fill=tk.X, pady=(5, 3))

        # Scrollable container for the cards (prevents clipping on shorter screens)
        scroll_wrap = tk.Frame(outer, bg=BG)
        scroll_wrap.pack(fill=tk.BOTH, expand=True)
        self.editor_canvas = tk.Canvas(scroll_wrap, bg=BG, highlightthickness=0)
        editor_sb = ttk.Scrollbar(scroll_wrap, orient="vertical", command=self.editor_canvas.yview)
        cols = tk.Frame(self.editor_canvas, bg=BG)
        cols.bind("<Configure>", lambda _e: self.editor_canvas.configure(scrollregion=self.editor_canvas.bbox("all")))
        self.editor_canvas_win = self.editor_canvas.create_window((0, 0), window=cols, anchor="nw")
        self.editor_canvas.bind("<Configure>", lambda e: self.editor_canvas.itemconfigure(self.editor_canvas_win, width=e.width))
        self.editor_canvas.configure(yscrollcommand=editor_sb.set)
        self.editor_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        editor_sb.pack(side=tk.RIGHT, fill=tk.Y)
        bind_mousewheel(self, self.editor_canvas)

        cols.columnconfigure(0, weight=1, uniform="col")
        cols.columnconfigure(1, weight=1, uniform="col")

        left = tk.Frame(cols, bg=BG)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        right = tk.Frame(cols, bg=BG)
        right.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        # --- LEFT CARD 1: Context & KV ---
        c_ctx = tk.Frame(left, bg=CARD, padx=14, pady=10, highlightbackground=BORDER, highlightthickness=1)
        c_ctx.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(c_ctx, text="CONTEXT SIZE & KV CACHE", style="Section.TLabel").pack(anchor="w")

        ttk.Label(c_ctx, text="Context Window (tokens):", style="Muted.TLabel").pack(anchor="w", pady=(6, 4))
        ctx_row = tk.Frame(c_ctx, bg=CARD)
        ctx_row.pack(fill=tk.X, pady=(0, 7))
        for label, val in CONTEXT_PRESETS:
            b = make_btn(ctx_row, label, lambda v=val: self._select_context(v), bg_color=CARD_ALT, padx=8, pady=4)
            b.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 4))
            self.ctx_buttons[val] = b

        ttk.Label(c_ctx, text="KV Cache Precision:", style="Muted.TLabel").pack(anchor="w", pady=(2, 3))
        self.kv_cb = ttk.Combobox(c_ctx, textvariable=self.kv_label, values=[x[0] for x in KV_ALL_OPTIONS], state="readonly")
        self.kv_cb.pack(fill=tk.X, pady=(0, 7))
        self.kv_cb.bind("<<ComboboxSelected>>", lambda _e: self._update_live_estimates())

        ttk.Label(c_ctx, text="RAM KV Streaming (for 512K–1M contexts):", style="Muted.TLabel").pack(anchor="w", pady=(2, 3))
        self.kvs_cb = ttk.Combobox(
            c_ctx,
            textvariable=self.kv_stream_label,
            values=[x[0] for x in KV_STREAM_OPTIONS],
            state="readonly",
        )
        self.kvs_cb.pack(fill=tk.X)
        self.kvs_cb.bind("<<ComboboxSelected>>", lambda _e: self._update_live_estimates())

        # --- LEFT CARD 2: Parallel Slots & Session Caching ---
        c_slots = tk.Frame(left, bg=CARD, padx=14, pady=10, highlightbackground=BORDER, highlightthickness=1)
        c_slots.pack(fill=tk.BOTH, expand=True)
        ttk.Label(c_slots, text="PARALLEL SLOTS & SESSION CACHE", style="Section.TLabel").pack(anchor="w")

        ttk.Label(c_slots, text="Concurrent Requests (1 = fastest solo, 4+ = parallel):", style="Muted.TLabel").pack(
            anchor="w", pady=(6, 4)
        )
        slot_row = tk.Frame(c_slots, bg=CARD)
        slot_row.pack(fill=tk.X, pady=(0, 7))
        for n in SLOT_PRESETS:
            b = make_btn(slot_row, str(n), lambda v=n: self._select_slots(v), bg_color=CARD_ALT, padx=10, pady=4)
            b.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 4))
            self.slot_buttons[n] = b
        self.slots_spin = tk.Spinbox(
            slot_row,
            from_=1,
            to=32,
            textvariable=self.slots_val,
            width=4,
            bg=CARD_ALT,
            fg=FG,
            buttonbackground=BORDER,
            insertbackground=FG,
            relief=tk.FLAT,
            font=("Segoe UI Semibold", 9),
            command=self._on_slots_spin,
        )
        self.slots_spin.pack(side=tk.LEFT, padx=(4, 0))
        self.slots_spin.bind("<KeyRelease>", lambda _e: self._on_slots_spin())

        ttk.Label(c_slots, text="RAM Conversation Cache (parks idle chats in RAM):", style="Muted.TLabel").pack(
            anchor="w", pady=(2, 3)
        )
        cc_cb = ttk.Combobox(
            c_slots,
            textvariable=self.conv_cache_label,
            values=[x[0] for x in CONV_CACHE_OPTIONS],
            state="readonly",
        )
        cc_cb.pack(fill=tk.X, pady=(0, 7))
        cc_cb.bind("<<ComboboxSelected>>", lambda _e: self._update_live_estimates())

        ttk.Label(c_slots, text="Prompt Checkpoint Pool (RAM):", style="Muted.TLabel").pack(anchor="w", pady=(2, 3))
        cp_cb = ttk.Combobox(
            c_slots,
            textvariable=self.ckpt_pool_label,
            values=[x[0] for x in CHECKPOINT_POOL_OPTIONS],
            state="readonly",
        )
        cp_cb.pack(fill=tk.X, pady=(0, 7))
        cp_cb.bind("<<ComboboxSelected>>", lambda _e: self._update_live_estimates())

        ttk.Label(c_slots, text="Prefill & Prefix Checkpointing:", style="Muted.TLabel").pack(anchor="w", pady=(2, 3))
        self.pc_cb = ttk.Combobox(
            c_slots,
            textvariable=self.prompt_cache_label,
            values=[x[0] for x in PROMPT_CACHE_OPTIONS],
            state="readonly",
        )
        self.pc_cb.pack(fill=tk.X)
        self.pc_cb.bind("<<ComboboxSelected>>", lambda _e: self._update_live_estimates())

        # --- RIGHT CARD 1: GPU Layout & Reserves ---
        c_gpu = tk.Frame(right, bg=CARD, padx=14, pady=10, highlightbackground=BORDER, highlightthickness=1)
        c_gpu.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(c_gpu, text="GPU LAYOUT & VRAM RESERVE", style="Section.TLabel").pack(anchor="w")

        ttk.Label(c_gpu, text="GPU Configuration:", style="Muted.TLabel").pack(anchor="w", pady=(6, 3))
        self.gpu_cb = ttk.Combobox(
            c_gpu,
            textvariable=self.gpu_layout_label,
            values=[x[0] for x in GPU_LAYOUTS],
            state="readonly",
        )
        self.gpu_cb.pack(fill=tk.X, pady=(0, 7))
        self.gpu_cb.bind("<<ComboboxSelected>>", lambda _e: self._on_gpu_layout_change())

        res_row = tk.Frame(c_gpu, bg=CARD)
        res_row.pack(fill=tk.X)
        res_row.columnconfigure(0, weight=1)
        res_row.columnconfigure(1, weight=1)

        f_mres = tk.Frame(res_row, bg=CARD)
        f_mres.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        ttk.Label(f_mres, text="Main VRAM Reserve:", style="Muted.TLabel").pack(anchor="w", pady=(0, 3))
        mres_cb = ttk.Combobox(
            f_mres,
            textvariable=self.vram_reserve_label,
            values=[x[0] for x in VRAM_RESERVE_OPTIONS],
            state="readonly",
        )
        mres_cb.pack(fill=tk.X)
        mres_cb.bind("<<ComboboxSelected>>", lambda _e: self._update_live_estimates())

        f_pres = tk.Frame(res_row, bg=CARD)
        f_pres.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        ttk.Label(f_pres, text="Peer VRAM Reserve:", style="Muted.TLabel").pack(anchor="w", pady=(0, 3))
        self.peer_res_cb = ttk.Combobox(
            f_pres,
            textvariable=self.peer_reserve_label,
            values=[x[0] for x in PEER_RESERVE_OPTIONS],
            state="readonly",
        )
        self.peer_res_cb.pack(fill=tk.X)
        self.peer_res_cb.bind("<<ComboboxSelected>>", lambda _e: self._update_live_estimates())

        # --- RIGHT CARD 2: Features & CPU ---
        c_feat = tk.Frame(right, bg=CARD, padx=14, pady=10, highlightbackground=BORDER, highlightthickness=1)
        c_feat.pack(fill=tk.BOTH, expand=True)
        ttk.Label(c_feat, text="FEATURES & CPU USAGE", style="Section.TLabel").pack(anchor="w")

        ttk.Label(c_feat, text="Speculative Decoding (Drafter):", style="Muted.TLabel").pack(anchor="w", pady=(6, 3))
        self.drafter_cb = ttk.Combobox(
            c_feat,
            textvariable=self.drafter_label,
            values=[x[0] for x in DRAFTER_OPTIONS],
            state="readonly",
        )
        self.drafter_cb.pack(fill=tk.X, pady=(0, 7))
        self.drafter_cb.bind("<<ComboboxSelected>>", lambda _e: self._update_live_estimates())

        ttk.Label(c_feat, text="Images & Video Input:", style="Muted.TLabel").pack(anchor="w", pady=(0, 3))
        self.vis_cb = ttk.Combobox(
            c_feat,
            textvariable=self.vision_label,
            values=[x[0] for x in VISION_OPTIONS],
            state="readonly",
        )
        self.vis_cb.pack(fill=tk.X, pady=(0, 7))
        self.vis_cb.bind("<<ComboboxSelected>>", lambda _e: self._update_live_estimates())

        cpu_row = tk.Frame(c_feat, bg=CARD)
        cpu_row.pack(fill=tk.X, pady=(0, 7))
        cpu_row.columnconfigure(0, weight=1)
        cpu_row.columnconfigure(1, weight=1)

        f_w = tk.Frame(cpu_row, bg=CARD)
        f_w.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        ttk.Label(f_w, text="CPU Worker Threads:", style="Muted.TLabel").pack(anchor="w", pady=(0, 3))
        self.workers_cb = ttk.Combobox(
            f_w,
            textvariable=self.workers_label,
            values=[x[0] for x in WORKER_OPTIONS],
            state="readonly",
        )
        self.workers_cb.pack(fill=tk.X)
        self.workers_cb.bind("<<ComboboxSelected>>", lambda _e: self._update_live_estimates())

        f_a = tk.Frame(cpu_row, bg=CARD)
        f_a.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        ttk.Label(f_a, text="Expert Adaptation:", style="Muted.TLabel").pack(anchor="w", pady=(0, 3))
        self.adapt_cb = ttk.Combobox(
            f_a,
            textvariable=self.adapt_label,
            values=[x[0] for x in ADAPT_OPTIONS],
            state="readonly",
        )
        self.adapt_cb.pack(fill=tk.X)

        self.ple_chk = ttk.Checkbutton(
            c_feat,
            text="Keep N-gram / Engram table in RAM (off = SSD direct)",
            variable=self.ple_ram_var,
            style="Dark.TCheckbutton",
            command=self._update_live_estimates,
        )
        self.ple_chk.pack(anchor="w", pady=(2, 2))
        self.prefill_chk = ttk.Checkbutton(
            c_feat,
            text="GPU-only prompt prefill (zero CPU prefill load)",
            variable=self.gpu_prefill_var,
            style="Dark.TCheckbutton",
        )
        self.prefill_chk.pack(anchor="w", pady=2)
        self.res_exp_chk = ttk.Checkbutton(
            c_feat,
            text="Pin overflow experts in RAM (no SSD stalls)",
            variable=self.resident_exp_var,
            style="Dark.TCheckbutton",
            command=self._update_live_estimates,
        )
        self.res_exp_chk.pack(anchor="w", pady=2)

        # --- FULL-WIDTH CARD: Advanced Engine & Routing ---
        c_adv = tk.Frame(cols, bg=CARD, padx=14, pady=10, highlightbackground=BORDER, highlightthickness=1)
        c_adv.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 4))
        ttk.Label(c_adv, text="ADVANCED ENGINE & ROUTING", style="Section.TLabel").pack(anchor="w")

        adv_grid = tk.Frame(c_adv, bg=CARD)
        adv_grid.pack(fill=tk.X, pady=(6, 4))
        adv_grid.columnconfigure(0, weight=1, uniform="adv")
        adv_grid.columnconfigure(1, weight=1, uniform="adv")

        f_rb = tk.Frame(adv_grid, bg=CARD)
        f_rb.grid(row=0, column=0, sticky="ew", padx=(0, 6), pady=(0, 6))
        ttk.Label(f_rb, text="RAM Expert Cap (resident-budget-gib):", style="Muted.TLabel").pack(anchor="w", pady=(0, 3))
        self.rb_cb = ttk.Combobox(
            f_rb,
            textvariable=self.resident_budget_label,
            values=[x[0] for x in self._rb_options],
            state="readonly",
        )
        self.rb_cb.pack(fill=tk.X)
        self.rb_cb.bind("<<ComboboxSelected>>", lambda _e: self._update_live_estimates())

        f_st = tk.Frame(adv_grid, bg=CARD)
        f_st.grid(row=0, column=1, sticky="ew", padx=(6, 0), pady=(0, 6))
        ttk.Label(f_st, text="Stall Watchdog (stall-seconds):", style="Muted.TLabel").pack(anchor="w", pady=(0, 3))
        self.ss_cb = ttk.Combobox(
            f_st,
            textvariable=self.stall_seconds_label,
            values=[x[0] for x in self._ss_options],
            state="readonly",
        )
        self.ss_cb.pack(fill=tk.X)

        f_rp = tk.Frame(adv_grid, bg=CARD)
        f_rp.grid(row=1, column=0, sticky="ew", padx=(0, 6))
        ttk.Label(f_rp, text="Route Prior (route-prior — lossy GPU bias):", style="Muted.TLabel").pack(anchor="w", pady=(0, 3))
        self.rp_cb = ttk.Combobox(
            f_rp,
            textvariable=self.route_prior_label,
            values=[x[0] for x in self._rp_options],
            state="readonly",
        )
        self.rp_cb.pack(fill=tk.X)
        self.rp_cb.bind("<<ComboboxSelected>>", lambda _e: self._update_live_estimates())

        f_rt = tk.Frame(adv_grid, bg=CARD)
        f_rt.grid(row=1, column=1, sticky="ew", padx=(6, 0))
        ttk.Label(f_rt, text="Route Tail Skip (route-tail-skip — lossy speedup):", style="Muted.TLabel").pack(anchor="w", pady=(0, 3))
        self.rt_cb = ttk.Combobox(
            f_rt,
            textvariable=self.route_tail_skip_label,
            values=[x[0] for x in self._rt_options],
            state="readonly",
        )
        self.rt_cb.pack(fill=tk.X)
        self.rt_cb.bind("<<ComboboxSelected>>", lambda _e: self._update_live_estimates())

        ttk.Checkbutton(
            c_adv,
            text="Strict tool-call JSON grammar (--grammar on)",
            variable=self.grammar_var,
            style="Dark.TCheckbutton",
        ).pack(anchor="w", pady=(4, 0))

    def _lookup(self, options: list[tuple[str, object]], label: str):
        for lbl, val in options:
            if lbl == label:
                return val
        return options[0][1]

    def _select_by_val(self, options: list[tuple[str, object]], target) -> str:
        for lbl, val in options:
            if val == target:
                return lbl
        return options[0][0]

    def _current_model_choice(self) -> tuple[str, dict | None]:
        sel = self.model_label.get()
        for lbl, rel, meta in self.model_choices:
            if lbl == sel:
                return rel, meta
        if self.model_choices:
            return self.model_choices[0][1], self.model_choices[0][2]
        return "models/Qwen4-35B-A3B-NVFP4.basalt", MODEL_CATALOG[0]

    def _apply_model_capabilities_to_widgets(self, meta: dict | None, apply_defaults: bool = False) -> None:
        rel, _ = self._current_model_choice()
        exists = (state.APP_DIR / rel).exists()
        if meta:
            if exists:
                self.model_status_var.set(f"✓ Downloaded · {meta['hw_note']}")
                self.dl_model_btn.configure(state=tk.DISABLED, text="⬇ Download")
            elif meta.get("repo"):
                self.model_status_var.set(f"⬇ Not downloaded ({meta['size_gib']} GiB on HF) · {meta['hw_note']}")
                self.dl_model_btn.configure(state=tk.NORMAL, text="⬇ Download")
            elif meta.get("source_repo") and meta.get("source_filename"):
                src_exists = (state.MODELS_DIR / meta["source_filename"]).exists()
                if src_exists:
                    self.model_status_var.set(f"Base pack downloaded — split to create -01/-02 parts · {meta['hw_note']}")
                    self.dl_model_btn.configure(state=tk.NORMAL, text="✂ Split Now")
                else:
                    self.model_status_var.set(f"⬇ Base pack not downloaded ({meta['size_gib']} GiB on HF) · {meta['hw_note']}")
                    self.dl_model_btn.configure(state=tk.NORMAL, text="⬇ Download Base")
            else:
                self.model_status_var.set(f"Not downloaded · {meta['hw_note']}")
                self.dl_model_btn.configure(state=tk.DISABLED, text="⬇ Download")
        else:
            self.model_status_var.set("✓ Local model pack" if exists else "File missing in models/")
            self.dl_model_btn.configure(state=tk.DISABLED, text="⬇ Download")

        # Filter KV choices for this model
        allowed_kv = meta["kv_choices"] if meta else [x[1] for x in KV_ALL_OPTIONS]
        kv_vals = [x[0] for x in KV_ALL_OPTIONS if x[1] in allowed_kv]
        self.kv_cb.configure(values=kv_vals)
        cur_kv = self._lookup(KV_ALL_OPTIONS, self.kv_label.get())
        if apply_defaults and meta:
            self.kv_label.set(self._select_by_val(KV_ALL_OPTIONS, meta["default_kv"]))
        elif cur_kv not in allowed_kv:
            self.kv_label.set(kv_vals[0])

        # Filter GPU layouts for this model
        allowed_modes = list(meta["modes"]) if meta else ["peer", "split", "tensor", "single"]
        alias_hint = f"{meta.get('alias', '')} {meta.get('filename', '')}".lower() if meta else ""
        if "mistral" in alias_hint and "tensor" not in allowed_modes:
            allowed_modes.append("tensor")
        gpu_vals = [
            x[0]
            for x in GPU_LAYOUTS
            if (x[2] in allowed_modes) or (x[2] is None and "single" in allowed_modes)
        ]
        self.gpu_cb.configure(values=gpu_vals)
        if apply_defaults and meta:
            dg, dm = meta["default_gpu"]
            for lbl, g_val, m_val in GPU_LAYOUTS:
                if g_val == dg and m_val == dm:
                    self.gpu_layout_label.set(lbl)
                    break
            if self.create_new:
                self.new_name_var.set(meta["id"].replace("-", "_"))
        elif self.gpu_layout_label.get() not in gpu_vals:
            self.gpu_layout_label.set(gpu_vals[0])

        # Context buttons highlight / cap
        max_ctx = meta["max_context"] if meta else 1048576
        for val, btn in self.ctx_buttons.items():
            btn.configure(state=tk.NORMAL if val <= max_ctx else tk.DISABLED)
        if apply_defaults and meta:
            self._select_context(meta["default_context"])
        elif self.ctx_val.get() > max_ctx:
            self._select_context(max_ctx)

        # RAM KV streaming
        can_kvr = meta["supports_kv_resident"] if meta else True
        self.kvs_cb.configure(state="readonly" if can_kvr else "disabled")
        if not can_kvr:
            self.kv_stream_label.set(KV_STREAM_OPTIONS[0][0])

        # Drafter selector
        has_dr = meta["has_drafter_choice"] if meta else True
        dr_vals = [x[0] for x in DRAFTER_OPTIONS] if has_dr else [DRAFTER_OPTIONS[2][0], DRAFTER_OPTIONS[3][0]]
        self.drafter_cb.configure(values=dr_vals)
        if apply_defaults:
            self.drafter_label.set(DRAFTER_OPTIONS[0][0] if has_dr else DRAFTER_OPTIONS[2][0])
        elif self.drafter_label.get() not in dr_vals:
            self.drafter_label.set(dr_vals[0])

        # Vision
        has_vis = meta["has_vision"] if meta else True
        self.vis_cb.configure(state="readonly" if has_vis else "disabled")
        if not has_vis:
            self.vision_label.set(VISION_OPTIONS[1][0])
        elif apply_defaults:
            self.vision_label.set(VISION_OPTIONS[0][0])

        # PLE / N-gram
        has_ple = meta["has_ple"] if meta else False
        self.ple_chk.configure(state=tk.NORMAL if has_ple else tk.DISABLED)
        if apply_defaults and has_ple and meta:
            self.ple_ram_var.set(meta["default_ple"] == "ram")
        elif not has_ple:
            self.ple_ram_var.set(False)

        # Flash-Next / qwen4exp specific flags
        is_flash = meta["supports_flash_engine_flags"] if meta else False
        self.prefill_chk.configure(state=tk.NORMAL if is_flash else tk.DISABLED)
        self.res_exp_chk.configure(state=tk.NORMAL if is_flash else tk.DISABLED)
        self.adapt_cb.configure(state="readonly" if is_flash else "disabled")
        self.pc_cb.configure(state="readonly" if is_flash else "disabled")
        if not is_flash:
            self.gpu_prefill_var.set(False)
            self.resident_exp_var.set(False)

        self._on_gpu_layout_change()

    def _on_model_selected(self, apply_defaults: bool = False) -> None:
        _rel, meta = self._current_model_choice()
        self._apply_model_capabilities_to_widgets(meta, apply_defaults=apply_defaults)

    def _download_selected_model(self) -> None:
        rel, meta = self._current_model_choice()
        if not meta:
            return
        repo = meta.get("repo") or meta.get("source_repo")
        fname = meta["filename"] if meta.get("repo") else meta.get("source_filename")
        if not repo or not fname:
            return
        # If this is a split-parts entry and the base file already exists, open Split & Storage
        if not meta.get("repo") and (state.MODELS_DIR / fname).exists():
            self.app._open_split_storage()
            return
        hf_bin = str(state.VENV_HF) if state.VENV_HF.exists() else (shutil.which("hf") or shutil.which("huggingface-cli"))
        if not hf_bin:
            messagebox.showerror(
                "Missing hf CLI",
                "Could not find hf.exe in .venv or PATH.\nInstall it with: pip install huggingface_hub",
                parent=self,
            )
            return
        extra = "\n\nAfter download finishes, run '✂ Split & Storage' to split it into -01 / -02 parts." if not meta.get("repo") else ""
        if not messagebox.askyesno(
            "Download Model Pack?",
            f"Download {fname} (~{meta['size_gib']} GiB)\nfrom {repo} into {state.get_weights_dir()}?{extra}\n\nProgress will appear in the Basalt Manager Server Log.",
            parent=self,
        ):
            return
        self.dl_model_btn.configure(state=tk.DISABLED, text="Downloading...")
        self.app.start_model_download(repo, fname, on_done=self._on_model_downloaded)

    def _on_model_downloaded(self, ok: bool) -> None:
        if not self.winfo_exists():
            return
        self._build_model_choices()
        cur_rel, _ = self._current_model_choice()
        self.model_cb.configure(values=[x[0] for x in self.model_choices])
        for lbl, rel, meta in self.model_choices:
            if rel.lower() == cur_rel.lower():
                self.model_label.set(lbl)
                self._apply_model_capabilities_to_widgets(meta, apply_defaults=False)
                break
        self.dl_model_btn.configure(text="⬇ Download")
        if ok:
            messagebox.showinfo("Download Complete", "Model downloaded into models/ and ready to use!", parent=self)

    def _load_values_into_ui(self) -> None:
        m = self.original_data.get("models", [{}])[0]
        e = self.original_data.get("engine", {})

        # Model selection
        model_rel = str(m.get("model", "models/Qwen4-35B-A3B-NVFP4.basalt"))
        matched_lbl = None
        matched_meta = None
        for lbl, rel, meta in self.model_choices:
            if Path(rel).name.lower() == Path(model_rel).name.lower():
                matched_lbl = lbl
                matched_meta = meta
                break
        if matched_lbl is None:
            matched_lbl = f"Custom — {Path(model_rel).name}"
            self.model_choices.append((matched_lbl, model_rel, None))
            self.model_cb.configure(values=[x[0] for x in self.model_choices])
        self.model_label.set(matched_lbl)
        self._apply_model_capabilities_to_widgets(matched_meta, apply_defaults=False)

        # Context
        ctx = int(m.get("max-context", e.get("max-context", 131072)))
        self._select_context(ctx)

        # KV & streaming
        kv = m.get("kv", e.get("kv", matched_meta["default_kv"] if matched_meta else "int8"))
        self.kv_label.set(self._select_by_val(KV_ALL_OPTIONS, kv))

        kvr = int(m.get("kv-resident", e.get("kv-resident", 0)) or 0)
        self.kv_stream_label.set(self._select_by_val(KV_STREAM_OPTIONS, kvr))

        # Slots & caches
        slots = int(m.get("max-running", 1) or 1)
        self._select_slots(slots)

        cc_mib = int(e.get("conversation-cache-mib", 0) or 0)
        cc_lbl = CONV_CACHE_OPTIONS[0][0]
        for lbl, (mib, _s) in CONV_CACHE_OPTIONS:
            if mib == cc_mib:
                cc_lbl = lbl
                break
        self.conv_cache_label.set(cc_lbl)

        cp_mib = e.get("checkpoint-pool-mib")
        self.ckpt_pool_label.set(self._select_by_val(CHECKPOINT_POOL_OPTIONS, cp_mib))

        if e.get("prompt-cache") == 0 or m.get("prompt-cache") == 0:
            self.prompt_cache_label.set(PROMPT_CACHE_OPTIONS[2][0])
        elif e.get("prompt-cache-root") == 512 or m.get("prompt-cache-root") == 512:
            self.prompt_cache_label.set(PROMPT_CACHE_OPTIONS[1][0])
        else:
            self.prompt_cache_label.set(PROMPT_CACHE_OPTIONS[0][0])

        # GPU layout
        gpu = str(m.get("gpu", "1,0"))
        mode = m.get("gpu-mode")
        chosen_gpu = GPU_LAYOUTS[0][0]
        for lbl, g_val, m_val in GPU_LAYOUTS:
            if g_val == gpu and m_val == mode:
                chosen_gpu = lbl
                break
        self.gpu_layout_label.set(chosen_gpu)

        # Reserves
        vres = int(e.get("vram-reserve-mib", 900) or 900)
        closest_v = min(VRAM_RESERVE_OPTIONS, key=lambda x: abs(x[1] - vres))[0]
        self.vram_reserve_label.set(closest_v)

        pres = int(e.get("peer-reserve-mib", 600) or 600)
        closest_p = min(PEER_RESERVE_OPTIONS, key=lambda x: abs(x[1] - pres))[0]
        self.peer_reserve_label.set(closest_p)

        # Drafter
        if m.get("spec") == 0 or e.get("spec") == 0:
            self.drafter_label.set(DRAFTER_OPTIONS[3][0])
        elif matched_meta and not matched_meta["has_drafter_choice"]:
            self.drafter_label.set(DRAFTER_OPTIONS[2][0])
        else:
            dr = m.get("drafter", e.get("drafter", "dflash2"))
            self.drafter_label.set(self._select_by_val(DRAFTER_OPTIONS, dr))

        # Vision
        vis = str(m.get("vision", "dynamic"))
        self.vision_label.set(self._select_by_val(VISION_OPTIONS, vis))

        # Features & CPU
        ple = m.get("ple-io", e.get("ple-io", matched_meta["default_ple"] if matched_meta else None))
        self.ple_ram_var.set(ple == "ram")
        self.gpu_prefill_var.set(e.get("prefill-cpu-share") == 0)
        self.resident_exp_var.set(bool(e.get("resident-experts", True)))

        pw = e.get("pool-workers")
        self.workers_label.set(self._select_by_val(WORKER_OPTIONS, pw))

        ae = e.get("adapt-every")
        if ae == 1:
            self.adapt_label.set(ADAPT_OPTIONS[0][0])
        elif ae is not None and int(ae) >= 4:
            self.adapt_label.set(ADAPT_OPTIONS[2][0])
        else:
            self.adapt_label.set(ADAPT_OPTIONS[1][0])

        # Advanced engine & routing fields (preserve custom values not in presets)
        def _set_adv_choice(options: list[tuple[str, object]], cb: ttk.Combobox, var: tk.StringVar, val, suffix: str = "", tol: float = 0.001) -> None:
            if val is None:
                var.set(options[0][0])
                return
            num = float(val)
            match = next((lbl for lbl, v in options if v is not None and abs(float(v) - num) < tol), None)
            if match is not None:
                var.set(match)
                return
            custom_lbl = f"Custom ({val}{suffix})"
            options.append((custom_lbl, val))
            cb.configure(values=[x[0] for x in options])
            var.set(custom_lbl)

        rb = e.get("resident-budget-gib")
        _set_adv_choice(self._rb_options, self.rb_cb, self.resident_budget_label, rb, " GiB", tol=0.01)

        ss = e.get("stall-seconds")
        _set_adv_choice(self._ss_options, self.ss_cb, self.stall_seconds_label, int(ss) if ss is not None else None, "s", tol=0.5)

        rp = e.get("route-prior")
        if rp is not None and rp is not False:
            rp_val = 0.1 if rp is True else float(rp)
            _set_adv_choice(self._rp_options, self.rp_cb, self.route_prior_label, rp_val, "", tol=0.001)
        else:
            self.route_prior_label.set(self._rp_options[0][0])

        rt = e.get("route-tail-skip")
        if rt is not None and rt is not False:
            rt_val = 5 if rt is True else int(rt)
            _set_adv_choice(self._rt_options, self.rt_cb, self.route_tail_skip_label, rt_val, "", tol=0.5)
        else:
            self.route_tail_skip_label.set(self._rt_options[0][0])

        self.grammar_var.set(str(e.get("grammar", "")).lower() == "on")

        self._on_gpu_layout_change()

    def _select_context(self, val: int) -> None:
        self.ctx_val.set(val)
        for v, btn in self.ctx_buttons.items():
            if v == val:
                btn.configure(bg=ACCENT_DARK, fg=FG)
            else:
                btn.configure(bg=CARD_ALT, fg=MUTED)
        self._update_live_estimates()

    def _select_slots(self, val: int) -> None:
        val = max(1, min(32, int(val)))
        self.slots_val.set(val)
        for v, btn in self.slot_buttons.items():
            if v == val:
                btn.configure(bg=ACCENT_DARK, fg=FG)
            else:
                btn.configure(bg=CARD_ALT, fg=MUTED)
        self._update_live_estimates()

    def _on_slots_spin(self) -> None:
        try:
            v = int(self.slots_val.get())
        except (ValueError, tk.TclError):
            return
        for n, btn in self.slot_buttons.items():
            btn.configure(bg=ACCENT_DARK if n == v else CARD_ALT, fg=FG if n == v else MUTED)
        self._update_live_estimates()

    def _current_gpu_layout(self) -> tuple[str, str | None]:
        sel = self.gpu_layout_label.get()
        for lbl, g_val, m_val in GPU_LAYOUTS:
            if lbl == sel:
                return g_val, m_val
        return "1,0", "peer"

    def _on_gpu_layout_change(self) -> None:
        _gpu, mode = self._current_gpu_layout()
        self.peer_res_cb.configure(state="readonly" if mode == "peer" else "disabled")
        if mode == "split" and self._lookup(DRAFTER_OPTIONS, self.drafter_label.get()) == "dflash2":
            self.drafter_label.set(DRAFTER_OPTIONS[1][0])
        self._update_live_estimates()

    def _update_live_estimates(self) -> None:
        _rel, meta = self._current_model_choice()
        ctx = self.ctx_val.get()
        kv = self._lookup(KV_ALL_OPTIONS, self.kv_label.get())
        kvr = self._lookup(KV_STREAM_OPTIONS, self.kv_stream_label.get())
        gpu, mode = self._current_gpu_layout()
        drafter = self._lookup(DRAFTER_OPTIONS, self.drafter_label.get())
        workers = self._lookup(WORKER_OPTIONS, self.workers_label.get())
        vision = self._lookup(VISION_OPTIONS, self.vision_label.get())
        try:
            slots = max(1, int(self.slots_val.get()))
        except (ValueError, tk.TclError):
            slots = 1

        base_int8 = meta["kv_bytes_int8"] if meta else 11896
        scale = 1.0 if kv in ("int8", "fp8") else (0.5 if kv in ("q4_0", "nvfp4") else 2.0)
        bytes_per_tok = base_int8 * scale
        vram_cells = min(ctx, kvr) if kvr > 0 else ctx
        kv_vram_gib = (vram_cells * bytes_per_tok) / (1024 ** 3)
        kv_ram_gib = (max(0, ctx - vram_cells) * bytes_per_tok) / (1024 ** 3)

        cpu_desc = f"{workers + 1} threads" if isinstance(workers, int) else "auto (8 threads)"
        mode_desc = f"{mode.upper()}" if mode else f"GPU {gpu}"
        vis_desc = "Vision ON" if vision != "off" else "Vision OFF"
        ram_part = f" (+{kv_ram_gib:.1f} GiB RAM KV)" if kv_ram_gib > 0.05 else ""
        model_short = meta["alias"] if meta else Path(_rel).stem
        self.estimate_var.set(
            f"{model_short} · {mode_desc} · {ctx // 1024}K {kv.upper()} (~{kv_vram_gib:.2f} GiB KV{ram_part}) · "
            f"{slots} slot{'s' if slots > 1 else ''} · Drafter: {drafter.upper()} · {vis_desc} · CPU: {cpu_desc}"
        )

        # Full automatic VRAM / RAM / disk memory fit calculation + expected speed
        cfg_built = self._build_config_dict()
        mem = estimate_profile_memory(cfg_built, self.app.hw_mem)
        spd = estimate_profile_speed(cfg_built, self.app.hw_mem, mem, cfg_name=self.cfg_path.name)
        self.last_mem_report = mem
        self.mem_fit_var.set(f"{mem['headline']}   |   {spd['headline']}")
        fit_color = RED if mem["status"] == "error" else (AMBER if mem["status"] == "warn" else GREEN)
        self.mem_fit_lbl.configure(fg=fit_color)

        hints = list(mem["messages"])
        if mode == "split" and drafter == "dflash2":
            hints.append("Note: DFlash 2 is unsupported in Layer Split mode — MTP will be used on save.")
        self.hint_lbl.configure(fg=RED if mem["status"] == "error" else AMBER)
        self.hint_var.set("  |  ".join(hints))

    def _build_config_dict(self) -> dict:
        rel, meta = self._current_model_choice()
        data = copy.deepcopy(self.original_data)
        data["version"] = 2
        models = data.setdefault("models", [{}])
        if not models:
            models.append({})
        m = models[0]
        m["model"] = rel
        if meta:
            m["alias"] = meta["alias"]
        else:
            m.setdefault("alias", Path(rel).stem.lower())

        e = data.setdefault("engine", {})
        s = data.setdefault("server", {})
        s.setdefault("host", "127.0.0.1")
        s.setdefault("port", 8091)

        # Clean model-specific keys before rebuilding cleanly
        for k in ("gpu-mode", "kv-resident", "max-running", "drafter", "spec", "ple-io", "prompt-cache", "prompt-cache-root"):
            m.pop(k, None)
        for k in ("max-context", "kv", "kv-resident", "spec", "drafter", "ple-io", "peer-reserve-mib", "resident-experts", "prefill-cpu-share", "adapt-every", "adapt-swaps", "prompt-cache", "prompt-cache-root", "conversation-cache-mib", "conversation-cache-slots", "checkpoint-pool-mib", "pool-workers", "resident-budget-gib", "stall-seconds", "route-prior", "route-tail-skip", "grammar"):
            e.pop(k, None)

        # GPU layout
        gpu, mode = self._current_gpu_layout()
        m["gpu"] = gpu
        if mode:
            m["gpu-mode"] = mode

        # Context, KV, streaming
        ctx = int(self.ctx_val.get())
        m["max-context"] = ctx
        m["kv"] = self._lookup(KV_ALL_OPTIONS, self.kv_label.get())

        can_kvr = meta["supports_kv_resident"] if meta else True
        kvr = int(self._lookup(KV_STREAM_OPTIONS, self.kv_stream_label.get()))
        if can_kvr and kvr > 0 and kvr < ctx:
            m["kv-resident"] = kvr

        # Slots
        try:
            slots = max(1, min(64, int(self.slots_val.get())))
        except (ValueError, tk.TclError):
            slots = 1
        if slots > 1:
            m["max-running"] = slots

        # Drafter
        drafter = self._lookup(DRAFTER_OPTIONS, self.drafter_label.get())
        if mode == "split" and drafter == "dflash2":
            drafter = "mtp"
        if drafter == "off":
            m["spec"] = 0
        elif meta and meta["has_drafter_choice"] and drafter in ("dflash2", "mtp"):
            m["drafter"] = drafter

        # Vision
        has_vis = meta["has_vision"] if meta else True
        m["vision"] = self._lookup(VISION_OPTIONS, self.vision_label.get()) if has_vis else "off"

        # PLE / N-gram
        if meta and meta["has_ple"]:
            m["ple-io"] = "ram" if self.ple_ram_var.get() else "direct"

        # Engine settings
        is_flash = meta["supports_flash_engine_flags"] if meta else False
        if is_flash:
            e["resident-experts"] = bool(self.resident_exp_var.get())
            if self.gpu_prefill_var.get():
                e["prefill-cpu-share"] = 0
            ae, aswaps = self._lookup(ADAPT_OPTIONS, self.adapt_label.get())
            e["adapt-every"] = ae
            if aswaps is not None:
                e["adapt-swaps"] = aswaps
            pc_mode, pc_val = self._lookup(PROMPT_CACHE_OPTIONS, self.prompt_cache_label.get())
            if pc_mode == "off":
                e["prompt-cache"] = 0
            elif pc_mode == "root":
                e["prompt-cache-root"] = int(pc_val)

        workers = self._lookup(WORKER_OPTIONS, self.workers_label.get())
        if workers is not None:
            e["pool-workers"] = int(workers)

        cc_mib, cc_slots = self._lookup(CONV_CACHE_OPTIONS, self.conv_cache_label.get())
        if cc_mib > 0:
            e["conversation-cache-mib"] = cc_mib
            e["conversation-cache-slots"] = cc_slots

        cp_mib = self._lookup(CHECKPOINT_POOL_OPTIONS, self.ckpt_pool_label.get())
        if cp_mib is not None:
            e["checkpoint-pool-mib"] = int(cp_mib)

        e["vram-reserve-mib"] = int(self._lookup(VRAM_RESERVE_OPTIONS, self.vram_reserve_label.get()))
        if mode == "peer":
            e["peer-reserve-mib"] = int(self._lookup(PEER_RESERVE_OPTIONS, self.peer_reserve_label.get()))

        rb_val = self._lookup(self._rb_options, self.resident_budget_label.get())
        if rb_val is not None:
            e["resident-budget-gib"] = rb_val
        ss_val = self._lookup(self._ss_options, self.stall_seconds_label.get())
        if ss_val is not None:
            e["stall-seconds"] = int(ss_val)
        rp_val = self._lookup(self._rp_options, self.route_prior_label.get())
        if rp_val is not None:
            e["route-prior"] = float(rp_val)
        rt_val = self._lookup(self._rt_options, self.route_tail_skip_label.get())
        if rt_val is not None:
            e["route-tail-skip"] = int(rt_val)
        if self.grammar_var.get():
            e["grammar"] = "on"

        return data

    def _write_and_finish(self, target_path: Path) -> None:
        data = self._build_config_dict()
        ok, err = validate_basalt_config_dict(data)
        if not ok:
            messagebox.showerror("Invalid Basalt Config", f"Basalt rejected this combination:\n\n{err}", parent=self)
            return
        mem = estimate_profile_memory(data, self.app.hw_mem)
        if mem["status"] == "error":
            details = "\n• ".join(mem["errors"])
            if not messagebox.askyesno(
                "Memory Warning — Model May Not Fit",
                f"This configuration exceeds your detected GPU VRAM or System RAM:\n\n• {details}\n\nSave profile anyway?",
                parent=self,
            ):
                return
        target_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        self.on_saved(target_path)
        self.destroy()

    def _save_current(self) -> None:
        self._write_and_finish(self.cfg_path)

    def _create_new_profile(self) -> None:
        raw_name = self.new_name_var.get().strip()
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", raw_name.lower()).strip("_")
        if not slug:
            messagebox.showerror("Invalid Name", "Enter a profile name using letters, numbers, dashes, or underscores.", parent=self)
            return
        target = state.APP_DIR / f"basalt_config_{slug}.json"
        if target.exists():
            if not messagebox.askyesno("Overwrite?", f"{target.name} already exists. Overwrite it?", parent=self):
                return
        self._write_and_finish(target)

    def _save_as_new(self) -> None:
        name = simpledialog.askstring(
            "Save As New Profile",
            "Enter a short profile name (e.g. coding, qwen27b, gemma):",
            parent=self,
        )
        if not name:
            return
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", name.strip().lower()).strip("_")
        if not slug:
            messagebox.showerror("Invalid Name", "Use letters, numbers, dashes, or underscores.", parent=self)
            return
        target = state.APP_DIR / f"basalt_config_{slug}.json"
        if target.exists():
            if not messagebox.askyesno("Overwrite?", f"{target.name} already exists. Overwrite it?", parent=self):
                return
        self._write_and_finish(target)

    def _rename_profile(self) -> None:
        if self.cfg_path.name == "basalt_config.json":
            return
        cur_stem = self.cfg_path.stem
        initial = cur_stem[len("basalt_config_"):] if cur_stem.startswith("basalt_config_") else cur_stem
        new_name = simpledialog.askstring(
            "Rename Profile",
            "Enter new profile name (e.g. my_profile_4_slots_64k):",
            initialvalue=initial,
            parent=self,
        )
        if not new_name:
            return
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", new_name.strip().lower()).strip("_")
        if not slug:
            messagebox.showerror("Invalid Name", "Use letters, numbers, dashes, or underscores.", parent=self)
            return
        target = state.APP_DIR / f"basalt_config_{slug}.json"
        if target == self.cfg_path:
            return
        if target.exists():
            messagebox.showerror("Already Exists", f"{target.name} already exists.", parent=self)
            return
        data = self._build_config_dict()
        ok, err = validate_basalt_config_dict(data)
        if not ok:
            messagebox.showerror("Invalid Basalt Config", f"Basalt rejected this combination:\n\n{err}", parent=self)
            return
        try:
            target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            self.cfg_path.unlink(missing_ok=True)
        except OSError as exc:
            messagebox.showerror("Rename Error", str(exc), parent=self)
            return
        self.on_saved(target)
        self.destroy()

    def _delete_profile(self) -> None:
        if self.cfg_path.name == "basalt_config.json":
            return
        if not messagebox.askyesno("Delete Profile", f"Delete {self.cfg_path.name}?", parent=self):
            return
        try:
            self.cfg_path.unlink(missing_ok=True)
        except OSError as exc:
            messagebox.showerror("Delete Error", str(exc), parent=self)
            return
        self.on_saved(state.APP_DIR / "basalt_config.json")
        self.destroy()

    def _open_raw_json(self) -> None:
        if self.cfg_path.exists():
            os.startfile(str(self.cfg_path))
