"""Main Basalt Manager desktop application window and CLI entry point."""
from __future__ import annotations

import copy
import json
import os
import queue
import secrets
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, simpledialog, ttk

from .core import state
from .core.calibration import (
    _extract_metrics_speeds,
    _metrics_req_key,
    _parse_quick_test_sse,
    _select_new_metrics_entry,
    estimate_profile_speed,
    save_speed_calibration,
)
from .core.catalog import (
    PROFILE_LABELS,
    auto_create_model_profiles,
    find_catalog_entry,
    friendly_profile_label,
    load_cached_model_catalog,
    sync_model_catalog_from_github,
)
from .core.hardware import (
    _short_gpu_label,
    estimate_profile_memory,
    format_gpu_banner,
    probe_hardware_memory,
    probe_live_hardware_stats,
)
from .core.storage import create_ntfs_symlink
from .core.updater import fetch_manager_latest_release
from .dialogs.basalt_updater import BasaltUpdaterDialog
from .dialogs.manager_updater import ManagerUpdaterDialog
from .dialogs.model_downloader import ModelDownloaderDialog
from .dialogs.profile_editor import ProfileEditorDialog
from .dialogs.split_storage import SplitStorageDialog
from .ui.theme import (
    ACCENT, AMBER, BG, BORDER, CARD, CARD_ALT, FG, GREEN, MUTED, RED,
    apply_window_icon, make_btn, refresh_dynamic_gpu_options,
)
from .ui.tray import Win32TrayIcon


class BasaltManagerApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.basalt_version = state.get_local_basalt_version()
        self.hw_mem = probe_hardware_memory()
        refresh_dynamic_gpu_options(self.hw_mem)
        self.root.title(f"{state.APP_NAME} v{state.APP_VERSION}")
        apply_window_icon(self.root)
        self.root.geometry("960x770")
        self.root.minsize(860, 660)
        self.root.configure(bg=BG)

        self.proc: subprocess.Popen[str] | None = None
        self.dl_proc: subprocess.Popen[str] | None = None
        self.log_queue: queue.Queue[str] = queue.Queue()
        self.stopping = False
        self.is_asleep = False
        self.in_tray = False
        self.tray_icon: Win32TrayIcon | None = None
        self.quick_test_running = False
        self.last_badge_text = "STOPPED"
        self.hw_bar_rows: dict[str, dict] = {}
        self.hw_poll_inflight = False
        self.lan_ip = state.get_lan_ip()
        self.profiles: list[tuple[str, Path]] = []
        self.running_port = 8091
        self.running_lan = False
        self.running_cfg_name: str | None = None
        self.running_cfg_data: dict | None = None
        self.latest_manager_release: dict | None = None

        mgr_cfg = state.load_manager_settings()
        self.minimize_to_tray_var = tk.BooleanVar(value=bool(mgr_cfg.get("minimize_to_tray", False)))
        self.auto_start_var = tk.BooleanVar(value=bool(mgr_cfg.get("auto_start_last_profile", False)))
        saved_last_profile = str(mgr_cfg.get("last_profile") or "")

        self._setup_styles()
        load_cached_model_catalog()
        self._load_profiles()
        self._build_ui()
        if saved_last_profile:
            for label, p in self.profiles:
                if p.name == saved_last_profile:
                    self.profile_var.set(label)
                    break
        self._refresh_profile_summary()
        self._update_endpoint_display()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(150, self._drain_logs)
        self.root.after(400, self._poll_metrics_tick)
        self.root.after(800, self._poll_hw_tick)
        self.root.after(2000, self._auto_sync_model_catalog_bg)
        self.root.after(3500, self._check_manager_update_bg)
        if self.auto_start_var.get() and state.BASALT_EXE.exists() and self._selected_config_path() is not None:
            self.root.after(1200, self._auto_start_on_launch)

    def _auto_sync_model_catalog_bg(self) -> None:
        def _worker() -> None:
            try:
                added, total_remote, stamp = sync_model_catalog_from_github()
                if added:
                    self.log_queue.put(
                        f"[models] Auto-updated catalog ({stamp}): added {', '.join(added)}\n"
                    )
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _setup_styles(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure("TFrame", background=BG)
        style.configure("Card.TFrame", background=CARD)
        style.configure("TLabel", background=BG, foreground=FG, font=("Segoe UI", 10))
        style.configure("Card.TLabel", background=CARD, foreground=FG, font=("Segoe UI", 10))
        style.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=("Segoe UI", 9))
        style.configure("Title.TLabel", background=BG, foreground=FG, font=("Segoe UI Semibold", 15))
        style.configure("Section.TLabel", background=CARD, foreground=ACCENT, font=("Segoe UI Semibold", 10))
        style.configure("MetricVal.TLabel", background=CARD_ALT, foreground=FG, font=("Segoe UI Semibold", 13))
        style.configure("MetricLbl.TLabel", background=CARD_ALT, foreground=MUTED, font=("Segoe UI", 8))

        style.configure(
            "TCombobox",
            fieldbackground=CARD_ALT,
            background=CARD_ALT,
            foreground=FG,
            arrowcolor=FG,
            bordercolor=BORDER,
            lightcolor=BORDER,
            darkcolor=BORDER,
            padding=5,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", CARD_ALT), ("disabled", BG)],
            foreground=[("readonly", FG), ("disabled", MUTED)],
        )

        style.configure(
            "TEntry",
            fieldbackground=CARD_ALT,
            foreground=FG,
            insertcolor=FG,
            bordercolor=BORDER,
            padding=4,
        )

        style.configure("Dark.TCheckbutton", background=CARD, foreground=FG, font=("Segoe UI", 9))
        style.map("Dark.TCheckbutton", background=[("active", CARD)], foreground=[("active", ACCENT)])

    def _load_profiles(self) -> None:
        ordered = list(PROFILE_LABELS.keys())
        found = sorted(
            (
                p
                for p in state.APP_DIR.glob("basalt_config*.json")
                if not p.name.endswith((".totals.json", ".prev.json"))
            ),
            key=lambda p: (ordered.index(p.name) if p.name in ordered else 999, p.name),
        )
        self.profiles = [(friendly_profile_label(p), p) for p in found]

    def _make_btn(self, parent, text, cmd, bg_color=CARD_ALT, fg_color=FG, width=None):
        return make_btn(parent, text, cmd, bg_color=bg_color, fg_color=fg_color, width=width)

    def _build_ui(self) -> None:
        main = tk.Frame(self.root, bg=BG, padx=16, pady=14)
        main.pack(fill=tk.BOTH, expand=True)

        # Header
        hdr = tk.Frame(main, bg=BG)
        hdr.pack(fill=tk.X, pady=(0, 12))
        ttk.Label(hdr, text="Basalt Manager", style="Title.TLabel").pack(side=tk.LEFT)

        self.version_lbl_var = tk.StringVar(
            value=f"  v{state.APP_VERSION} · Engine {self.basalt_version} · {format_gpu_banner(self.hw_mem)}"
        )
        tk.Label(hdr, textvariable=self.version_lbl_var, bg=BG, fg=MUTED, font=("Segoe UI", 10)).pack(
            side=tk.LEFT, pady=(4, 0)
        )

        self.status_badge = tk.Label(
            hdr,
            text="● STOPPED",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI Semibold", 10),
            padx=12,
            pady=4,
        )
        self.status_badge.pack(side=tk.RIGHT)

        self.app_update_btn = self._make_btn(hdr, "⬆ App", self._open_manager_updater, bg_color=BORDER)
        self.app_update_btn.pack(side=tk.RIGHT, padx=(0, 8))
        self._make_btn(hdr, "⬆ Update Basalt", self._open_updater, bg_color="#6d28d9").pack(side=tk.RIGHT, padx=(0, 8))
        self._make_btn(hdr, "✂ Split & Storage", self._open_split_storage, bg_color="#0f766e").pack(side=tk.RIGHT, padx=(0, 8))
        self._make_btn(hdr, "⬇ Models", self._open_model_downloader, bg_color="#0369a1").pack(side=tk.RIGHT, padx=(0, 8))
        if sys.platform == "win32":
            self._make_btn(hdr, "🗕 Tray", self._hide_to_tray, bg_color=BORDER).pack(side=tk.RIGHT, padx=(0, 8))

        # First-run setup banner (shown only when bin\basalt.exe is missing)
        self.setup_banner = tk.Frame(main, bg="#1e1b2e", padx=14, pady=9, highlightbackground=AMBER, highlightthickness=1)
        self.setup_msg_var = tk.StringVar(value="")
        tk.Label(
            self.setup_banner,
            textvariable=self.setup_msg_var,
            bg="#1e1b2e",
            fg=AMBER,
            font=("Segoe UI Semibold", 9),
            anchor="w",
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._make_btn(self.setup_banner, "⬇ Install Basalt Here", self._open_updater, bg_color="#15803d").pack(side=tk.RIGHT, padx=(6, 0))
        self._make_btn(self.setup_banner, "📁 Select Basalt Folder...", self._select_basalt_folder, bg_color="#0369a1").pack(side=tk.RIGHT)

        # Top row: Profile + Network cards side by side
        self.top_row = tk.Frame(main, bg=BG)
        top = self.top_row
        top.pack(fill=tk.X, pady=(0, 10))
        self._refresh_setup_banner()
        top.columnconfigure(0, weight=1, uniform="top")
        top.columnconfigure(1, weight=1, uniform="top")

        # Profile Card
        p_card = tk.Frame(top, bg=CARD, padx=14, pady=12, highlightbackground=BORDER, highlightthickness=1)
        p_card.grid(row=0, column=0, sticky="nsew", padx=(0, 6))

        ttk.Label(p_card, text="PROFILE & MODEL", style="Section.TLabel").pack(anchor="w")

        p_row = tk.Frame(p_card, bg=CARD)
        p_row.pack(fill=tk.X, pady=(8, 6))
        self.profile_var = tk.StringVar(value=self.profiles[0][0] if self.profiles else "")
        self.profile_combo = ttk.Combobox(
            p_row,
            textvariable=self.profile_var,
            values=[label for label, _ in self.profiles],
            state="readonly",
        )
        self.profile_combo.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.profile_combo.bind("<<ComboboxSelected>>", lambda _e: self._refresh_profile_summary())

        self._make_btn(p_row, "⚙ Configure", self._open_profile_editor, bg_color="#0369a1").pack(side=tk.LEFT, padx=(6, 0))
        self._make_btn(p_row, "＋ New", self._open_new_profile_editor, bg_color="#15803d").pack(side=tk.LEFT, padx=(4, 0))

        self.profile_summary_var = tk.StringVar(value="")
        tk.Label(
            p_card,
            textvariable=self.profile_summary_var,
            bg=CARD,
            fg=MUTED,
            font=("Consolas", 9),
            justify=tk.LEFT,
            anchor="w",
            wraplength=415,
        ).pack(fill=tk.X, pady=(4, 4))

        self.profile_mem_var = tk.StringVar(value="")
        self.profile_mem_lbl = tk.Label(
            p_card,
            textvariable=self.profile_mem_var,
            bg=CARD_ALT,
            fg=GREEN,
            font=("Consolas", 8, "bold"),
            justify=tk.LEFT,
            anchor="w",
            padx=8,
            pady=4,
            wraplength=405,
        )
        self.profile_mem_lbl.pack(fill=tk.X, pady=(0, 8))

        ctrl_row = tk.Frame(p_card, bg=CARD)
        ctrl_row.pack(fill=tk.X, pady=(4, 0))
        self.start_btn = self._make_btn(ctrl_row, "▶ Start", self._start_server, bg_color="#15803d")
        self.start_btn.pack(side=tk.LEFT, padx=(0, 6))
        self.stop_btn = self._make_btn(ctrl_row, "■ Stop", self._stop_server, bg_color="#b91c1c")
        self.stop_btn.pack(side=tk.LEFT, padx=(0, 6))
        self.restart_btn = self._make_btn(ctrl_row, "↻ Restart", self._restart_server, bg_color="#0369a1")
        self.restart_btn.pack(side=tk.LEFT, padx=(0, 6))
        self._make_btn(ctrl_row, "Web UI", self._open_webui, bg_color=BORDER).pack(side=tk.RIGHT)

        ctrl_row2 = tk.Frame(p_card, bg=CARD)
        ctrl_row2.pack(fill=tk.X, pady=(6, 0))
        self.quick_test_btn = self._make_btn(ctrl_row2, "⚡ Quick Test", self._run_quick_test, bg_color="#0f766e")
        self.quick_test_btn.pack(side=tk.LEFT, padx=(0, 6))
        self.sleep_btn = self._make_btn(ctrl_row2, "🌙 Sleep", self._toggle_sleep_wake, bg_color="#334155")
        self.sleep_btn.pack(side=tk.LEFT, padx=(0, 6))
        self.vram_btn = self._make_btn(ctrl_row2, "🎛 Live VRAM", self._adjust_live_vram, bg_color="#334155")
        self.vram_btn.pack(side=tk.LEFT)

        # Network Card
        n_card = tk.Frame(top, bg=CARD, padx=14, pady=12, highlightbackground=BORDER, highlightthickness=1)
        n_card.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        ttk.Label(n_card, text="NETWORK & LAN ACCESS", style="Section.TLabel").pack(anchor="w")

        net_row1 = tk.Frame(n_card, bg=CARD)
        net_row1.pack(fill=tk.X, pady=(8, 6))
        self.lan_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            net_row1,
            text="Expose to Local Network (0.0.0.0)",
            variable=self.lan_var,
            style="Dark.TCheckbutton",
            command=self._on_lan_toggle,
        ).pack(side=tk.LEFT)

        ttk.Label(net_row1, text="Port:", style="Card.TLabel").pack(side=tk.RIGHT, padx=(8, 4))
        self.port_var = tk.StringVar(value="8091")
        self.port_entry = ttk.Entry(net_row1, textvariable=self.port_var, width=7)
        self.port_entry.pack(side=tk.RIGHT)
        self.port_var.trace_add("write", lambda *_: self._update_endpoint_display())

        # API key row
        key_row = tk.Frame(n_card, bg=CARD)
        key_row.pack(fill=tk.X, pady=(2, 6))
        ttk.Label(key_row, text="API Key:", style="Muted.TLabel").pack(side=tk.LEFT, padx=(0, 6))
        self.key_var = tk.StringVar(value=state.read_or_create_key(create=False))
        self.key_entry = ttk.Entry(key_row, textvariable=self.key_var)
        self.key_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._make_btn(key_row, "New", self._regen_key, bg_color=BORDER).pack(side=tk.LEFT, padx=(5, 0))
        self._make_btn(key_row, "Copy", self._copy_key, bg_color=BORDER).pack(side=tk.LEFT, padx=(4, 0))

        # Endpoint + firewall row
        self.endpoint_var = tk.StringVar(value="")
        tk.Label(
            n_card,
            textvariable=self.endpoint_var,
            bg=CARD,
            fg=ACCENT,
            font=("Consolas", 9),
            anchor="w",
        ).pack(fill=tk.X, pady=(2, 6))

        fw_row = tk.Frame(n_card, bg=CARD)
        fw_row.pack(fill=tk.X)
        self._make_btn(fw_row, "Copy API Base (/v1)", self._copy_endpoint, bg_color=BORDER).pack(side=tk.LEFT, padx=(0, 6))
        self._make_btn(fw_row, "🛡 Open Firewall Port (LAN)", self._open_firewall_port, bg_color="#1d4ed8").pack(side=tk.RIGHT)

        opt_row = tk.Frame(n_card, bg=CARD)
        opt_row.pack(fill=tk.X, pady=(8, 0))
        ttk.Checkbutton(
            opt_row,
            text="Minimize to tray on close",
            variable=self.minimize_to_tray_var,
            style="Dark.TCheckbutton",
            command=self._save_behavior_settings,
        ).pack(side=tk.LEFT, padx=(0, 12))
        ttk.Checkbutton(
            opt_row,
            text="Auto-start last profile",
            variable=self.auto_start_var,
            style="Dark.TCheckbutton",
            command=self._save_behavior_settings,
        ).pack(side=tk.LEFT)

        # Live Metrics Card
        m_card = tk.Frame(main, bg=CARD, padx=14, pady=10, highlightbackground=BORDER, highlightthickness=1)
        m_card.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(m_card, text="LIVE TELEMETRY (/metrics)", style="Section.TLabel").pack(anchor="w", pady=(0, 8))

        grid = tk.Frame(m_card, bg=CARD)
        grid.pack(fill=tk.X)
        self.metric_vars: dict[str, tk.StringVar] = {}
        metrics = [
            ("tok_s", "DECODE SPEED"),
            ("hit_rate", "VRAM HIT RATE"),
            ("pcie", "PEER / PCIE SHARE"),
            ("experts", "VRAM EXPERTS"),
            ("slots", "SLOTS (ACTIVE/MAX)"),
            ("ctx", "CONTEXT / KV"),
        ]
        for idx, (k, label) in enumerate(metrics):
            grid.columnconfigure(idx, weight=1, uniform="m")
            box = tk.Frame(grid, bg=CARD_ALT, padx=10, pady=8)
            box.grid(row=0, column=idx, sticky="nsew", padx=(0 if idx == 0 else 6, 0))
            ttk.Label(box, text=label, style="MetricLbl.TLabel").pack(anchor="w")
            v = tk.StringVar(value="—")
            self.metric_vars[k] = v
            ttk.Label(box, textvariable=v, style="MetricVal.TLabel").pack(anchor="w", pady=(2, 0))

        # Live hardware bars (per-GPU VRAM + temp and System RAM)
        self.hw_frame = tk.Frame(m_card, bg=CARD)
        self.hw_frame.pack(fill=tk.X, pady=(9, 0))
        self._init_hw_bars()

        # Log Card
        l_card = tk.Frame(main, bg=CARD, padx=14, pady=10, highlightbackground=BORDER, highlightthickness=1)
        l_card.pack(fill=tk.BOTH, expand=True)

        l_hdr = tk.Frame(l_card, bg=CARD)
        l_hdr.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(l_hdr, text="SERVER LOG", style="Section.TLabel").pack(side=tk.LEFT)
        self._make_btn(l_hdr, "Clear", self._clear_log, bg_color=BORDER).pack(side=tk.RIGHT, padx=(6, 0))
        self._make_btn(l_hdr, "Open engine.log", self._open_engine_log, bg_color=BORDER).pack(side=tk.RIGHT, padx=(6, 0))
        self._make_btn(l_hdr, "🩺 Doctor", self._run_basalt_doctor, bg_color="#0f766e").pack(side=tk.RIGHT)

        self.log_box = scrolledtext.ScrolledText(
            l_card,
            bg="#0b1120",
            fg="#cbd5e1",
            insertbackground=FG,
            font=("Consolas", 9),
            relief=tk.FLAT,
            state=tk.DISABLED,
            wrap=tk.WORD,
        )
        self.log_box.pack(fill=tk.BOTH, expand=True)
        self._append_log(f"Basalt Manager ready ({self.basalt_version}). PC LAN IP: {self.lan_ip}\n")

    def refresh_basalt_version(self) -> None:
        self.basalt_version = state.get_local_basalt_version()
        self.version_lbl_var.set(
            f"  v{state.APP_VERSION} · Engine {self.basalt_version} · {format_gpu_banner(self.hw_mem)}"
        )

    def _refresh_setup_banner(self) -> None:
        if not state.BASALT_EXE.exists():
            self.setup_msg_var.set(f"Basalt engine (bin\\basalt.exe) not found in {state.APP_DIR}")
            if not self.setup_banner.winfo_manager():
                self.setup_banner.pack(fill=tk.X, pady=(0, 10), before=self.top_row)
        else:
            if self.setup_banner.winfo_manager():
                self.setup_banner.pack_forget()

    def _select_basalt_folder(self) -> None:
        chosen = filedialog.askdirectory(
            initialdir=str(state.APP_DIR if state.APP_DIR.exists() else state.EXE_DIR),
            title="Select Basalt Installation Folder",
            parent=self.root,
        )
        if not chosen:
            return
        state.set_app_dir(Path(chosen), persist=True)
        load_cached_model_catalog()
        self.refresh_basalt_version()
        self._load_profiles()
        self.profile_combo.configure(values=[label for label, _ in self.profiles])
        self.profile_var.set(self.profiles[0][0] if self.profiles else "")
        self._refresh_profile_summary()
        self._refresh_setup_banner()
        self._append_log(f">>> Switched Basalt folder to: {state.APP_DIR}\n")

    def _run_basalt_doctor(self) -> None:
        if not state.BASALT_EXE.exists():
            messagebox.showwarning("Basalt Missing", f"Not found: {state.BASALT_EXE}\n\nUse the setup banner to select or install Basalt.", parent=self.root)
            return
        cmd = [str(state.BASALT_EXE), "doctor"]
        cfg_path = self._selected_config_path()
        if cfg_path and cfg_path.exists():
            cmd.extend(["--config", str(cfg_path)])
        if state.VENV_PYTHON.exists():
            cmd.extend(["--python", str(state.VENV_PYTHON)])
        self._append_log(f"\n>>> Running: {' '.join(cmd)}\n")

        def _worker() -> None:
            try:
                res = subprocess.run(
                    cmd,
                    cwd=str(state.APP_DIR),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=30,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                out = (res.stdout or "") + (res.stderr or "")
                self.log_queue.put(out.rstrip() + f"\n<<< Doctor finished (exit {res.returncode})\n")
            except Exception as exc:
                self.log_queue.put(f"<<< Doctor failed: {exc}\n")

        threading.Thread(target=_worker, daemon=True).start()

    def _check_manager_update_bg(self) -> None:
        def _worker() -> None:
            try:
                info = fetch_manager_latest_release()
                if info.get("update_available"):
                    tag = info.get("tag") or "new"
                    self.root.after(0, lambda i=info, t=tag: self._on_manager_update_available(i, t))
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _on_manager_update_available(self, info: dict, tag: str) -> None:
        self.latest_manager_release = info
        if hasattr(self, "app_update_btn"):
            self.app_update_btn.configure(text=f"⬆ App {tag}", bg="#15803d")
        self._append_log(f"[manager] Update available: Basalt Manager {tag} (click '⬆ App {tag}' to update).\n")

    def _open_manager_updater(self) -> None:
        ManagerUpdaterDialog(self, prefetched_release=self.latest_manager_release)

    def _open_updater(self) -> None:
        BasaltUpdaterDialog(self)

    def _open_model_downloader(self) -> None:
        ModelDownloaderDialog(self)

    def _open_split_storage(self) -> None:
        SplitStorageDialog(self)

    def _selected_config_path(self) -> Path | None:
        sel = self.profile_var.get()
        for label, path in self.profiles:
            if label == sel:
                return path
        return self.profiles[0][1] if self.profiles else None

    def _refresh_profile_summary(self) -> None:
        cfg_path = self._selected_config_path()
        if not cfg_path or not cfg_path.exists():
            self.profile_summary_var.set("No config found.")
            return
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            m = data.get("models", [{}])[0]
            e = data.get("engine", {})
            s = data.get("server", {})
            model_rel = str(m.get("model", ""))
            model_name = Path(model_rel).name if model_rel else "?"
            model_path = (state.APP_DIR / model_rel) if model_rel else None
            exists = bool(model_path and model_path.exists())
            dl_tag = "✓ Ready" if exists else "⬇ Model not downloaded"
            if exists and model_path is not None and model_path.name.lower().endswith("-01.basalt"):
                p2 = model_path.with_name(model_path.name[:-10] + "-02.basalt")
                if p2.is_symlink():
                    try:
                        dl_tag = f"✓ Split-Drive → {p2.resolve().parent}"
                    except OSError:
                        dl_tag = "✓ Split-Drive (symlink)"
                elif p2.exists():
                    dl_tag = "✓ Ready (Multi-Part)"
                else:
                    dl_tag = "⚠ Missing Part 2 (-02.basalt)"
            gpu = m.get("gpu", "0")
            mode = m.get("gpu-mode", "single")
            ctx = m.get("max-context", 8192)
            kv = m.get("kv", "fp16")
            drafter = "off" if m.get("spec") == 0 else m.get("drafter", "auto")
            slots = m.get("max-running", 1)
            workers = e.get("pool-workers", "auto")
            vis = m.get("vision", "off")
            self.profile_summary_var.set(
                f"{model_name}  [{dl_tag}]\n"
                f"GPUs: {gpu} ({mode}) | Ctx: {ctx:,} | KV: {kv}\n"
                f"Drafter: {drafter} | Slots: {slots} | Vision: {vis} | CPU: {workers}"
            )
            mem = estimate_profile_memory(data, self.hw_mem)
            spd = estimate_profile_speed(data, self.hw_mem, mem, cfg_name=cfg_path.name)
            fit_color = RED if mem["status"] == "error" else (AMBER if mem["status"] == "warn" else GREEN)
            self.profile_mem_lbl.configure(fg=fit_color)
            self.profile_mem_var.set(f"{mem['headline']}   |   {spd['headline']}")
            if self.proc is None and "port" in s:
                self.port_var.set(str(s["port"]))
        except Exception as exc:
            self.profile_summary_var.set(f"Error reading {cfg_path.name}: {exc}")
            self.profile_mem_var.set("")

    def _open_profile_editor(self) -> None:
        cfg_path = self._selected_config_path()
        if not cfg_path:
            return
        ProfileEditorDialog(self, cfg_path, on_saved=self._on_profile_saved, create_new=False)

    def _open_new_profile_editor(self) -> None:
        cfg_path = self._selected_config_path() or (state.APP_DIR / "basalt_config.json")
        ProfileEditorDialog(self, cfg_path, on_saved=self._on_profile_saved, create_new=True)

    def _on_profile_saved(self, saved_path: Path) -> None:
        self._load_profiles()
        self.profile_combo.configure(values=[label for label, _ in self.profiles])
        target_label = friendly_profile_label(saved_path)
        for label, p in self.profiles:
            if p == saved_path:
                target_label = label
                break
        self.profile_var.set(target_label)
        self._refresh_profile_summary()
        note = " Click ↻ Restart to apply changes." if (self.proc is not None and self.proc.poll() is None) else ""
        self._append_log(f"Saved profile: {saved_path.name}.{note}\n")

    def start_model_download(self, repo: str, filename: str, on_done=None) -> None:
        if self.dl_proc is not None and self.dl_proc.poll() is None:
            messagebox.showinfo("Download Active", "Another model download is already running.")
            return
        dl_dir = state.get_weights_dir()
        dl_dir.mkdir(parents=True, exist_ok=True)
        hf_bin = str(state.VENV_HF) if state.VENV_HF.exists() else (shutil.which("hf") or shutil.which("huggingface-cli"))
        if not hf_bin:
            msg = "hf CLI not found in .venv or PATH. Install huggingface_hub (pip install huggingface_hub)."
            self._append_log(f"Download failed to start: {msg}\n")
            messagebox.showerror("Missing hf CLI", msg)
            if on_done:
                self.root.after(0, lambda: on_done(False))
            return
        cmd = [hf_bin, "download", repo, filename, "--local-dir", str(dl_dir)]
        self._append_log(f"\n>>> Opening download window: {repo} / {filename} -> {dl_dir}\n")
        try:
            # Launch in a visible console window so hf_xet/tqdm renders real-time MB/s, % and ETA
            self.dl_proc = subprocess.Popen(
                cmd,
                cwd=str(state.APP_DIR),
                creationflags=subprocess.CREATE_NEW_CONSOLE,
            )
        except Exception as exc:
            self._append_log(f"Download failed to start: {exc}\n")
            messagebox.showerror("Download Error", str(exc))
            if on_done:
                self.root.after(0, lambda: on_done(False))
            return

        def _waiter() -> None:
            assert self.dl_proc is not None
            rc = self.dl_proc.wait()
            ok = rc == 0
            # If user configured a custom weights_dir outside models/, symlink into models/ so relative configs work
            if ok and dl_dir.resolve() != state.MODELS_DIR.resolve():
                state.MODELS_DIR.mkdir(parents=True, exist_ok=True)
                target = dl_dir / filename
                link = state.MODELS_DIR / filename
                if target.exists() and not link.exists() and not link.is_symlink():
                    sym_ok, sym_msg = create_ntfs_symlink(link, target)
                    self.log_queue.put(f">>> Linked into models/: {sym_msg}\n")
            self.log_queue.put(f"\n<<< Model download {'finished' if ok else f'failed (code {rc})'}: {filename}\n")
            if ok:
                try:
                    created = auto_create_model_profiles(filename, hw=self.hw_mem, port=self._safe_port())
                    if created:
                        names = ", ".join(p.name for p in created)
                        self.log_queue.put(f"[profiles] Auto-created {len(created)} hardware profile(s): {names}\n")
                        self.root.after(0, lambda p=created[0]: self._on_profile_saved(p))
                except Exception as exc:
                    self.log_queue.put(f"[profiles] Auto-create skipped: {exc}\n")
            self.root.after(0, self._refresh_profile_summary)
            if on_done:
                self.root.after(0, lambda: on_done(ok))

        threading.Thread(target=_waiter, daemon=True).start()

    def _on_lan_toggle(self) -> None:
        if self.lan_var.get() and not self.key_var.get().strip():
            self.key_var.set(state.read_or_create_key(create=True))
            self._append_log(f"Generated API key and saved to {state.API_KEY_FILE.name}\n")
        self._update_endpoint_display()

    def _update_endpoint_display(self) -> None:
        port = self._safe_port()
        if self.lan_var.get():
            self.endpoint_var.set(f"LAN API: http://{self.lan_ip}:{port}/v1  (requires API key)")
        else:
            self.endpoint_var.set(f"Local API: http://127.0.0.1:{port}/v1")

    def _safe_port(self) -> int:
        try:
            p = int(self.port_var.get().strip())
            if 1 <= p <= 65535:
                return p
        except ValueError:
            pass
        return 8091

    def _regen_key(self) -> None:
        key = "bslt_" + secrets.token_urlsafe(24)
        self.key_var.set(key)
        state.save_key(key)
        self._append_log(f"New API key saved to {state.API_KEY_FILE.name}\n")

    def _copy_key(self) -> None:
        key = self.key_var.get().strip()
        if not key:
            messagebox.showinfo("API Key", "No API key set yet. Click 'New' or enable LAN mode.")
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(key)
        self._append_log("Copied API key to clipboard.\n")

    def _copy_endpoint(self) -> None:
        port = self._safe_port()
        host = self.lan_ip if self.lan_var.get() else "127.0.0.1"
        url = f"http://{host}:{port}/v1"
        self.root.clipboard_clear()
        self.root.clipboard_append(url)
        self._append_log(f"Copied {url} to clipboard.\n")

    def _open_webui(self) -> None:
        port = self._safe_port()
        webbrowser.open(f"http://127.0.0.1:{port}/")

    def _open_engine_log(self) -> None:
        log = state.find_latest_engine_log()
        if log:
            os.startfile(str(log))
        else:
            messagebox.showinfo("Engine Log", "No engine.log found in %USERPROFILE%\\.cache\\basalt yet.")

    def _open_firewall_port(self) -> None:
        port = self._safe_port()
        rule_name = f"Basalt API ({port})"
        ps_cmd = (
            f"Remove-NetFirewallRule -DisplayName '{rule_name}' -ErrorAction SilentlyContinue; "
            f"New-NetFirewallRule -DisplayName '{rule_name}' -Direction Inbound -Protocol TCP "
            f"-LocalPort {port} -Profile Private -Action Allow"
        )
        try:
            subprocess.Popen(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    f"Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile','-Command',\"{ps_cmd}\"",
                ],
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            self._append_log(f"Requested Windows Firewall rule for TCP port {port} (Private/LAN profile).\n")
        except Exception as exc:
            messagebox.showerror("Firewall Error", str(exc))

    def _start_server(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            messagebox.showinfo("Already Running", "Basalt server is already running from this manager.")
            return

        cfg_path = self._selected_config_path()
        if not cfg_path or not cfg_path.exists():
            messagebox.showerror("Missing Config", "Selected config file not found.")
            return
        if not state.BASALT_EXE.exists():
            messagebox.showerror("Missing Binary", f"Not found: {state.BASALT_EXE}")
            return

        # Check if configured model pack exists and fits memory before launching
        launched_data: dict | None = None
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                launched_data = copy.deepcopy(data)
            model_rel = str(data.get("models", [{}])[0].get("model", ""))
            if model_rel and not (state.APP_DIR / model_rel).exists():
                meta = find_catalog_entry(model_rel)
                if meta and meta.get("repo"):
                    if messagebox.askyesno(
                        "Model Not Downloaded",
                        f"{meta['filename']} (~{meta['size_gib']} GiB) is not in models/ yet.\n\nDownload it now from {meta['repo']}?",
                    ):
                        self.start_model_download(meta["repo"], meta["filename"])
                    return
                if meta and not meta.get("repo"):
                    src_repo = meta.get("source_repo")
                    src_file = meta.get("source_filename")
                    if src_repo and src_file and not (state.MODELS_DIR / src_file).exists():
                        if messagebox.askyesno(
                            "Base Model Not Downloaded",
                            f"Split pack {meta['filename']} requires first downloading the base pack:\n"
                            f"{src_file} (~{meta['size_gib']} GiB) from {src_repo}.\n\n"
                            "Download the base pack now? (After download, use '✂ Split & Storage' to create -01/-02 parts.)",
                        ):
                            self.start_model_download(src_repo, src_file)
                        return
                    if src_file and (state.MODELS_DIR / src_file).exists():
                        if messagebox.askyesno(
                            "Split Required",
                            f"Base pack {src_file} is downloaded, but split pack {meta['filename']} has not been created yet.\n\nOpen '✂ Split & Storage' now?",
                        ):
                            self._open_split_storage()
                        return
                    messagebox.showerror("Missing Model", f"Model file not found:\n{state.APP_DIR / model_rel}")
                    return
                messagebox.showerror("Missing Model", f"Model file not found:\n{state.APP_DIR / model_rel}")
                return
            mem = estimate_profile_memory(data, self.hw_mem)
            if mem["status"] == "error":
                details = "\n• ".join(mem["errors"])
                if not messagebox.askyesno(
                    "Memory Warning — Model May Not Fit",
                    f"This profile exceeds your detected GPU VRAM or System RAM:\n\n• {details}\n\nTry starting anyway?",
                ):
                    return
        except Exception:
            pass

        port = self._safe_port()
        lan = self.lan_var.get()
        cmd = [
            str(state.BASALT_EXE),
            "serve",
            "--config",
            str(cfg_path),
            "--python",
            str(state.VENV_PYTHON),
            "--port",
            str(port),
        ]

        if lan:
            key = self.key_var.get().strip()
            if not key:
                key = state.read_or_create_key(create=True)
                self.key_var.set(key)
            else:
                state.save_key(key)
            cmd.extend(["--host", "0.0.0.0", "--api-key-file", str(state.API_KEY_FILE)])
        else:
            cmd.extend(["--host", "127.0.0.1"])

        self.running_port = port
        self.running_lan = lan
        try:
            state.save_manager_settings({"last_profile": cfg_path.name})
        except Exception:
            pass

        # Single-GPU isolation on Windows WDDM: when targeting GPU 0 alone, hiding GPU 1 via
        # CUDA_VISIBLE_DEVICES=0 prevents vmm::alloc_host() from mapping host RAM onto both GPUs,
        # doubling the usable WDDM CUDA-pinned RAM ceiling (~28 GiB -> ~57 GiB) and allowing
        # the remaining layers to spill cleanly into ordinary RAM (~95+ GiB total).
        launch_env = os.environ.copy()
        try:
            cfg_gpu = str(data.get("models", [{}])[0].get("gpu", "")).strip()
            if cfg_gpu == "0":
                launch_env["CUDA_DEVICE_ORDER"] = "PCI_BUS_ID"
                launch_env["CUDA_VISIBLE_DEVICES"] = "0"
                self._append_log(
                    "\n[manager] Single-GPU WDDM isolation active: CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES=0\n"
                )
        except Exception:
            pass

        self._append_log(f"\n>>> Launching: {' '.join(cmd)}\n")

        try:
            flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            self.proc = subprocess.Popen(
                cmd,
                cwd=str(state.APP_DIR),
                env=launch_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=flags,
            )
        except Exception as exc:
            self._append_log(f"Failed to start Basalt: {exc}\n")
            messagebox.showerror("Start Error", str(exc))
            return

        self.running_cfg_name = cfg_path.name
        self.running_cfg_data = launched_data
        self._set_badge("STARTING...", AMBER)
        threading.Thread(target=self._read_proc_output, args=(self.proc,), daemon=True).start()

    def _read_proc_output(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            self.log_queue.put(line)
        rc = proc.wait()
        self.log_queue.put(f"\n<<< Basalt exited with code {rc}\n")

    def _stop_server(self) -> None:
        if self.proc is None or self.proc.poll() is not None:
            self._append_log("No manager-started Basalt server is running.\n")
            return
        pid = self.proc.pid
        self._append_log(f">>> Stopping Basalt process tree (PID {pid})...\n")
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
                timeout=10,
            )
        except Exception as exc:
            self._append_log(f"Stop error: {exc}\n")
        self.proc = None
        self.running_cfg_name = None
        self.running_cfg_data = None
        self._set_badge("STOPPED", MUTED)

    def _restart_server(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self._stop_server()
            self.root.after(600, self._start_server)
        else:
            self._start_server()

    def _append_log(self, text: str) -> None:
        self.log_box.configure(state=tk.NORMAL)
        self.log_box.insert(tk.END, text)
        self.log_box.see(tk.END)
        self.log_box.configure(state=tk.DISABLED)

    def _clear_log(self) -> None:
        self.log_box.configure(state=tk.NORMAL)
        self.log_box.delete("1.0", tk.END)
        self.log_box.configure(state=tk.DISABLED)

    def _drain_logs(self) -> None:
        if self.stopping:
            return
        chunks = []
        while True:
            try:
                chunks.append(self.log_queue.get_nowait())
            except queue.Empty:
                break
        if chunks:
            self._append_log("".join(chunks))
        self.root.after(150, self._drain_logs)

    def _set_badge(self, text: str, color: str) -> None:
        self.last_badge_text = text
        self.status_badge.configure(text=f"● {text}", fg=color)
        if self.tray_icon is not None:
            prof = self.profile_var.get()
            tip = f"{state.APP_NAME} · {text}"
            if prof:
                tip = f"{state.APP_NAME} · {text} — {prof}"
            self.tray_icon.update_tooltip(tip)

    def _save_behavior_settings(self) -> None:
        try:
            state.save_manager_settings({
                "minimize_to_tray": bool(self.minimize_to_tray_var.get()),
                "auto_start_last_profile": bool(self.auto_start_var.get()),
            })
        except Exception as exc:
            self._append_log(f"[settings] Could not save settings: {exc}\n")

    def _auto_start_on_launch(self) -> None:
        if self.stopping:
            return
        if self.proc is not None and self.proc.poll() is None:
            return
        cfg_path = self._selected_config_path()
        if not cfg_path or not cfg_path.exists():
            return
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            model_rel = str((data.get("models") or [{}])[0].get("model") or "")
            if model_rel and not (state.APP_DIR / model_rel).exists():
                self._append_log(
                    f"[auto-start] Skipped: model pack not found for {cfg_path.name} ({model_rel}).\n"
                )
                return
        except Exception:
            return
        self._append_log(f"[auto-start] Launching last profile: {cfg_path.name}\n")
        self._start_server()

    def _init_hw_bars(self) -> None:
        for w in self.hw_frame.winfo_children():
            w.destroy()
        self.hw_bar_rows.clear()
        gpus = self.hw_mem.get("gpus") or {}
        for idx in sorted(gpus.keys()):
            ginfo = gpus[idx]
            label = f"GPU {idx} · {_short_gpu_label(str(ginfo.get('name', f'GPU {idx}')))}"
            self._add_hw_bar_row(f"gpu:{idx}", label)
        self._add_hw_bar_row("ram", "System RAM")

    def _add_hw_bar_row(self, key: str, label: str) -> None:
        row = tk.Frame(self.hw_frame, bg=CARD)
        row.pack(fill=tk.X, pady=2)
        lbl = tk.Label(
            row,
            text=label,
            bg=CARD,
            fg=MUTED,
            font=("Consolas", 8),
            width=26,
            anchor="w",
        )
        lbl.pack(side=tk.LEFT, padx=(0, 8))

        canvas = tk.Canvas(
            row,
            bg="#0b1120",
            height=12,
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        canvas.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 10))
        rect_id = canvas.create_rectangle(0, 0, 0, 12, fill=GREEN, width=0)

        val_var = tk.StringVar(value="—")
        val_lbl = tk.Label(
            row,
            textvariable=val_var,
            bg=CARD,
            fg=FG,
            font=("Consolas", 8),
            width=30,
            anchor="e",
        )
        val_lbl.pack(side=tk.RIGHT)

        row_state = {
            "lbl": lbl,
            "canvas": canvas,
            "rect": rect_id,
            "val_var": val_var,
            "pct": 0.0,
            "color": GREEN,
        }
        canvas.bind("<Configure>", lambda _e, s=row_state: self._redraw_hw_bar(s))
        self.hw_bar_rows[key] = row_state

    def _redraw_hw_bar(self, row_state: dict) -> None:
        c = row_state["canvas"]
        w = max(1, int(c.winfo_width()))
        h = max(1, int(c.winfo_height()))
        pct = max(0.0, min(100.0, float(row_state["pct"])))
        fill_w = int(round(w * pct / 100.0)) if pct > 0 else 0
        c.coords(row_state["rect"], 0, 0, fill_w, h)
        c.itemconfigure(row_state["rect"], fill=row_state["color"])

    def _bar_color_for_pct(self, pct: float) -> str:
        if pct >= 90.0:
            return RED
        if pct >= 75.0:
            return AMBER
        return GREEN

    def _poll_hw_tick(self) -> None:
        if self.stopping:
            return
        if not self.in_tray and not self.hw_poll_inflight:
            self.hw_poll_inflight = True

            def _worker() -> None:
                try:
                    stats = probe_live_hardware_stats()
                    self.root.after(0, lambda s=stats: self._apply_hw_stats(s))
                finally:
                    self.hw_poll_inflight = False

            threading.Thread(target=_worker, daemon=True).start()
        self.root.after(2500, self._poll_hw_tick)

    def _apply_hw_stats(self, stats: dict) -> None:
        if self.stopping:
            return
        for g in stats.get("gpus") or []:
            key = f"gpu:{g['index']}"
            if key not in self.hw_bar_rows:
                self._add_hw_bar_row(key, f"GPU {g['index']} · {g['name']}")
            rs = self.hw_bar_rows[key]
            pct = float(g.get("pct") or 0.0)
            rs["pct"] = pct
            rs["color"] = self._bar_color_for_pct(pct)
            temp_c = g.get("temp_c")
            temp_part = f" · {temp_c}°C" if temp_c is not None else ""
            rs["val_var"].set(f"{g['used_gib']:.1f} / {g['total_gib']:.1f} GiB ({pct:.0f}%){temp_part}")
            self._redraw_hw_bar(rs)

        if "ram" in self.hw_bar_rows:
            rs = self.hw_bar_rows["ram"]
            ram_pct = float(stats.get("ram_pct") or 0.0)
            rs["pct"] = ram_pct
            rs["color"] = self._bar_color_for_pct(ram_pct)
            rs["val_var"].set(
                f"{stats['ram_used_gib']:.1f} / {stats['ram_total_gib']:.1f} GiB ({ram_pct:.0f}%)"
            )
            self._redraw_hw_bar(rs)

    def _active_port(self) -> int:
        return self.running_port if (self.proc is not None and self.proc.poll() is None) else self._safe_port()

    def _basalt_http_json(
        self,
        method: str,
        path: str,
        payload: dict | None = None,
        timeout: float = 15.0,
    ) -> tuple[int, dict]:
        port = self._active_port()
        url = f"http://127.0.0.1:{port}{path}"
        headers = {"Accept": "application/json"}
        data_bytes: bytes | None = None
        if payload is not None:
            data_bytes = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        key = self.key_var.get().strip()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                parsed = json.loads(raw) if raw.strip() else {}
                return int(resp.status), parsed if isinstance(parsed, dict) else {"data": parsed}
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace") if exc.fp is not None else ""
            try:
                parsed = json.loads(raw) if raw.strip() else {}
            except Exception:
                parsed = {"message": raw.strip() or str(exc)}
            return int(exc.code), parsed if isinstance(parsed, dict) else {"message": str(parsed)}

    def _update_sleep_btn(self) -> None:
        if hasattr(self, "sleep_btn"):
            self.sleep_btn.configure(
                text="☀ Wake" if self.is_asleep else "🌙 Sleep",
                bg="#b45309" if self.is_asleep else "#334155",
            )

    def _toggle_sleep_wake(self) -> None:
        action = "wake" if self.is_asleep else "sleep"
        self.sleep_btn.configure(state=tk.DISABLED)
        self._append_log(f">>> Sending POST /{action} to Basalt...\n")

        def _worker() -> None:
            try:
                code, body = self._basalt_http_json("POST", f"/{action}", payload={}, timeout=30.0)
                self.root.after(0, lambda c=code, b=body, a=action: self._on_sleep_wake_done(a, c, b))
            except Exception as exc:
                self.root.after(0, lambda e=exc, a=action: self._on_sleep_wake_error(a, str(e)))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_sleep_wake_done(self, action: str, code: int, body: dict) -> None:
        self.sleep_btn.configure(state=tk.NORMAL)
        status = str(body.get("status") or "")
        if code == 200 and status == "asleep":
            self.is_asleep = True
            self._update_sleep_btn()
            self._set_badge("SLEEPING", AMBER)
            self._append_log("[server] Model put to sleep (VRAM parked in RAM).\n")
        elif code == 200 and status == "awake":
            self.is_asleep = False
            self._update_sleep_btn()
            self._set_badge("READY", ACCENT if (self.proc is not None and self.proc.poll() is None) else GREEN)
            self._append_log("[server] Model woken up and ready.\n")
        else:
            err_msg = (
                body.get("reason")
                or (body.get("error") or {}).get("message")
                or body.get("message")
                or json.dumps(body)
            )
            self._append_log(f"[server] /{action} returned HTTP {code}: {err_msg}\n")
            messagebox.showwarning(
                "Sleep / Wake",
                f"Basalt /{action} returned HTTP {code}:\n\n{err_msg}",
                parent=self.root,
            )

    def _on_sleep_wake_error(self, action: str, err: str) -> None:
        self.sleep_btn.configure(state=tk.NORMAL)
        self._append_log(f"[server] /{action} failed: {err}\n")
        messagebox.showwarning(
            "Sleep / Wake",
            f"Could not reach Basalt server for /{action}:\n\n{err}",
            parent=self.root,
        )

    def _adjust_live_vram(self) -> None:
        raw = simpledialog.askstring(
            "Live VRAM Reserve",
            "Enter target VRAM reserve in MiB (e.g. 900, 4096).\n"
            "Leave blank or enter 'reset' to restore the starting reserve.\n\n"
            "Note: Requires the model to be running with --vram-elastic.",
            parent=self.root,
        )
        if raw is None:
            return
        txt = raw.strip().lower()
        if txt in ("", "reset", "default", "null"):
            val: int | None = None
        else:
            try:
                val = int(txt)
                if val < 0:
                    raise ValueError("negative")
            except ValueError:
                messagebox.showerror("Invalid Value", "Enter a whole number of MiB (0 or more), or leave blank to reset.", parent=self.root)
                return

        self._append_log(f">>> Sending POST /v1/vram reserve_mib={val}...\n")

        def _worker() -> None:
            try:
                code, body = self._basalt_http_json("POST", "/v1/vram", payload={"reserve_mib": val}, timeout=20.0)
                self.root.after(0, lambda c=code, b=body: self._on_live_vram_done(c, b))
            except Exception as exc:
                self.root.after(0, lambda e=exc: self._on_live_vram_error(str(e)))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_live_vram_done(self, code: int, body: dict) -> None:
        pretty = json.dumps(body)
        self._append_log(f"[vram] HTTP {code}: {pretty}\n")
        if code in (200, 202):
            messagebox.showinfo("Live VRAM Reserve", f"Updated (HTTP {code}):\n\n{pretty}", parent=self.root)
        else:
            err_msg = (body.get("error") or {}).get("message") or body.get("message") or pretty
            messagebox.showwarning("Live VRAM Reserve", f"HTTP {code}:\n\n{err_msg}", parent=self.root)

    def _on_live_vram_error(self, err: str) -> None:
        self._append_log(f"[vram] Request failed: {err}\n")
        messagebox.showwarning("Live VRAM Reserve", f"Could not reach Basalt server:\n\n{err}", parent=self.root)

    def _run_quick_test(self) -> None:
        if self.quick_test_running:
            return
        self.quick_test_running = True
        self.quick_test_btn.configure(state=tk.DISABLED, text="Testing...")
        managed_running = self.proc is not None and self.proc.poll() is None
        if managed_running and self.running_cfg_name and isinstance(self.running_cfg_data, dict):
            cfg_name: str | None = self.running_cfg_name
            cfg_data: dict | None = copy.deepcopy(self.running_cfg_data)
        else:
            cfg_name = None
            cfg_data = None
        port = self._active_port()
        key = self.key_var.get().strip()
        self._append_log(f"\n>>> Running Quick Test & Speed Calibration against http://127.0.0.1:{port} ...\n")

        def _worker() -> None:
            try:
                headers = {"Accept": "application/json"}
                if key:
                    headers["Authorization"] = f"Bearer {key}"

                # 1. Verify /v1/models and auth
                m_req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/models", headers=headers)
                with urllib.request.urlopen(m_req, timeout=8.0) as resp:
                    models_body = json.loads(resp.read().decode("utf-8", errors="replace"))
                data_list = models_body.get("data") or []
                if not data_list:
                    raise RuntimeError("/v1/models returned no loaded models.")
                model_id = str(data_list[0].get("id") or "")

                # 2. Snapshot existing /metrics request keys so stale entries are never reused
                before_keys: set = set()
                before_ok = False
                try:
                    met_req = urllib.request.Request(f"http://127.0.0.1:{port}/metrics", headers=headers)
                    with urllib.request.urlopen(met_req, timeout=3.0) as resp:
                        met_before = json.loads(resp.read().decode("utf-8", errors="replace"))
                    before_ok = True
                    for entry in met_before.get("requests") or []:
                        ek = _metrics_req_key(entry)
                        if ek is not None:
                            before_keys.add(ek)
                except Exception:
                    before_ok = False

                # 3. Stream a short deterministic prompt
                payload = {
                    "model": model_id,
                    "messages": [
                        {
                            "role": "user",
                            "content": "Count from 1 to 25 separated by commas. Output only the numbers.",
                        }
                    ],
                    "max_tokens": 96,
                    "temperature": 0,
                    "stream": True,
                }
                c_headers = dict(headers)
                c_headers["Content-Type"] = "application/json"
                c_headers["Accept"] = "text/event-stream"
                c_req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/v1/chat/completions",
                    data=json.dumps(payload).encode("utf-8"),
                    headers=c_headers,
                    method="POST",
                )
                t_start = time.perf_counter()
                with urllib.request.urlopen(c_req, timeout=90.0) as resp:
                    parsed = _parse_quick_test_sse(resp, t_start)

                ttft_s = float(parsed["ttft_s"])
                tg_tps = float(parsed["tg_tps"])
                pp_tps = parsed["pp_tps"]

                # 4. Prefer engine-reported speeds from /metrics ONLY when a genuinely new request appeared
                try:
                    met_req = urllib.request.Request(f"http://127.0.0.1:{port}/metrics", headers=headers)
                    with urllib.request.urlopen(met_req, timeout=3.0) as resp:
                        met_after = json.loads(resp.read().decode("utf-8", errors="replace"))
                    new_entry = _select_new_metrics_entry(
                        met_after.get("requests") or [],
                        before_keys,
                        before_ok,
                        expected_path="/v1/chat/completions",
                    )
                    if new_entry is not None:
                        eng_tg, eng_pp = _extract_metrics_speeds(new_entry)
                        if eng_tg is not None:
                            tg_tps = eng_tg
                        if eng_pp is not None:
                            pp_tps = eng_pp
                except Exception:
                    pass

                result = {
                    "model_id": model_id,
                    "ttft_s": ttft_s,
                    "tg_tps": tg_tps,
                    "pp_tps": pp_tps,
                    "auth_used": bool(key),
                    "cfg_name": cfg_name,
                    "cfg_data": cfg_data,
                }
                self.root.after(0, lambda r=result: self._on_quick_test_done(r))
            except urllib.error.HTTPError as exc:
                raw = exc.read().decode("utf-8", errors="replace") if exc.fp is not None else ""
                hint = " (check API key)" if exc.code in (401, 403) else ""
                self.root.after(0, lambda m=f"HTTP {exc.code}{hint}: {raw[:300] or exc.reason}": self._on_quick_test_error(m))
            except Exception as exc:
                self.root.after(0, lambda m=str(exc): self._on_quick_test_error(m))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_quick_test_done(self, res: dict) -> None:
        self.quick_test_running = False
        self.quick_test_btn.configure(state=tk.NORMAL, text="⚡ Quick Test")
        tg = float(res["tg_tps"])
        pp = res.get("pp_tps")
        ttft = float(res["ttft_s"])
        model_id = str(res["model_id"])
        pp_txt = f"{float(pp):.0f} tok/s" if isinstance(pp, (int, float)) and pp > 0 else "N/A"
        auth_txt = "API key sent" if res.get("auth_used") else "local (no key)"

        saved_msg = ""
        calibrated = False
        if res.get("cfg_name") and isinstance(res.get("cfg_data"), dict):
            save_speed_calibration(
                res["cfg_name"],
                res["cfg_data"],
                tg_tps=tg,
                pp_tps=pp,
                ttft_s=ttft,
                model_id=model_id,
            )
            saved_msg = f"\nSaved calibration for {res['cfg_name']}."
            calibrated = True
            self._refresh_profile_summary()
        else:
            saved_msg = "\nCalibration not saved (server not launched from Basalt Manager)."

        summary = (
            f"Model: {model_id}\n"
            f"Auth: {auth_txt}\n"
            f"TTFT: {ttft:.2f}s\n"
            f"Prefill (pp): {pp_txt}\n"
            f"Decode (tg): {tg:.1f} tok/s"
            f"{saved_msg}"
        )
        self._append_log(
            f"[quick-test] Model={model_id} · TTFT={ttft:.2f}s · pp={pp_txt} · tg={tg:.1f} tok/s"
            f"{' · calibrated' if calibrated else ' · not calibrated (external server)'}\n"
        )
        messagebox.showinfo("Quick Test & Calibration", summary, parent=self.root)

    def _on_quick_test_error(self, msg: str) -> None:
        self.quick_test_running = False
        self.quick_test_btn.configure(state=tk.NORMAL, text="⚡ Quick Test")
        self._append_log(f"[quick-test] Failed: {msg}\n")
        messagebox.showwarning(
            "Quick Test Failed",
            f"Could not complete Quick Test:\n\n{msg}\n\nEnsure Basalt is started and READY.",
            parent=self.root,
        )

    def _ensure_tray_icon(self) -> None:
        if sys.platform != "win32" or self.tray_icon is not None:
            return
        self.tray_icon = Win32TrayIcon(
            tooltip=f"{state.APP_NAME} · {self.last_badge_text}",
            dispatch_cb=lambda fn: self.root.after(0, fn),
            on_show=self._show_from_tray,
            on_start=self._start_server,
            on_stop=self._stop_server,
            on_restart=self._restart_server,
            on_sleep_wake=self._toggle_sleep_wake,
            on_webui=self._open_webui,
            on_quit=lambda: self._on_close(bypass_tray=True),
            is_asleep_cb=lambda: self.is_asleep,
        )
        self.tray_icon.start()

    def _hide_to_tray(self) -> None:
        if sys.platform != "win32":
            self.root.iconify()
            return
        self._ensure_tray_icon()
        self.in_tray = True
        self.root.withdraw()

    def _show_from_tray(self) -> None:
        self.in_tray = False
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        if not self.hw_poll_inflight and not self.stopping:
            self.hw_poll_inflight = True

            def _worker() -> None:
                try:
                    stats = probe_live_hardware_stats()
                    self.root.after(0, lambda s=stats: self._apply_hw_stats(s))
                finally:
                    self.hw_poll_inflight = False

            threading.Thread(target=_worker, daemon=True).start()

    def _poll_metrics_tick(self) -> None:
        if self.stopping:
            return
        port = self.running_port if (self.proc is not None and self.proc.poll() is None) else self._safe_port()
        key = self.key_var.get().strip()
        threading.Thread(target=self._fetch_metrics, args=(port, key), daemon=True).start()
        self.root.after(1500, self._poll_metrics_tick)

    def _fetch_metrics(self, port: int, key: str) -> None:
        url = f"http://127.0.0.1:{port}/metrics"
        req = urllib.request.Request(url)
        if key:
            req.add_header("Authorization", f"Bearer {key}")
        try:
            with urllib.request.urlopen(req, timeout=1.2) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            self.root.after(0, lambda d=data: self._apply_metrics(d))
        except Exception:
            self.root.after(0, self._apply_offline)

    def _apply_metrics(self, data: dict) -> None:
        managed = self.proc is not None and self.proc.poll() is None
        eng = data.get("engine") or {}
        live = data.get("live") or {}
        reqs = data.get("requests") or []

        state = str(live.get("state") or "idle").upper()
        suffix = "" if managed else " (EXT)"
        asleep_flag = bool(eng.get("asleep")) or state in ("ASLEEP", "SLEEPING")
        if asleep_flag != self.is_asleep:
            self.is_asleep = asleep_flag
            self._update_sleep_btn()
        if asleep_flag:
            self._set_badge(f"SLEEPING{suffix}", AMBER)
        elif state == "GENERATING":
            self._set_badge(f"GENERATING{suffix}", GREEN)
        elif state in ("LOADING", "STARTING"):
            self._set_badge(f"LOADING{suffix}", AMBER)
        else:
            self._set_badge(f"READY{suffix}", ACCENT if managed else GREEN)

        tok_s = live.get("tok_s")
        if (not tok_s or state != "GENERATING") and reqs:
            tok_s = reqs[0].get("decode_tok_s")
        self.metric_vars["tok_s"].set(f"{tok_s:.1f} tok/s" if isinstance(tok_s, (int, float)) and tok_s > 0 else "—")

        if reqs:
            hr = reqs[0].get("hit_rate")
            pcie = reqs[0].get("pcie_share")
            self.metric_vars["hit_rate"].set(f"{hr * 100:.1f}%" if isinstance(hr, (int, float)) else "—")
            self.metric_vars["pcie"].set(f"{pcie * 100:.1f}%" if isinstance(pcie, (int, float)) else "—")
        else:
            self.metric_vars["hit_rate"].set("—")
            self.metric_vars["pcie"].set("—")

        exp_held = eng.get("expert_slots")
        exp_tot = eng.get("expert_total")
        if exp_held is not None and exp_tot:
            self.metric_vars["experts"].set(f"{exp_held:,}/{exp_tot:,}")
        else:
            self.metric_vars["experts"].set("—")

        slots_info = live.get("slots") or {}
        active_s = slots_info.get("active", eng.get("running", 0))
        total_s = slots_info.get("total", eng.get("batch_slots", 1))
        self.metric_vars["slots"].set(f"{active_s} / {total_s}")

        ctx = eng.get("max_context")
        kv = eng.get("kv", "")
        if ctx:
            self.metric_vars["ctx"].set(f"{ctx // 1024}K · {kv}")
        else:
            self.metric_vars["ctx"].set("—")

    def _apply_offline(self) -> None:
        if self.is_asleep:
            self.is_asleep = False
            self._update_sleep_btn()
        if self.proc is not None and self.proc.poll() is None:
            self._set_badge("STARTING...", AMBER)
        else:
            self.running_cfg_name = None
            self.running_cfg_data = None
            self._set_badge("STOPPED", MUTED)
            for v in self.metric_vars.values():
                v.set("—")

    def _on_close(self, force_quit: bool = False, bypass_tray: bool = False) -> None:
        if not force_quit and not bypass_tray and self.minimize_to_tray_var.get() and sys.platform == "win32":
            self._hide_to_tray()
            return
        if not force_quit:
            if self.in_tray:
                self._show_from_tray()
            if self.proc is not None and self.proc.poll() is None:
                ans = messagebox.askyesnocancel(
                    "Basalt Server Running",
                    "Stop the Basalt server before closing Basalt Manager?",
                    parent=self.root,
                )
                if ans is None:
                    return
                if ans:
                    self._stop_server()
        self.stopping = True
        if self.tray_icon is not None:
            self.tray_icon.stop()
            self.tray_icon = None
        self.root.destroy()


def main() -> None:
    args = sys.argv[1:]
    if "--version" in args:
        print(f"{state.APP_NAME} v{state.APP_VERSION}")
        return
    for i, a in enumerate(args):
        if a == "--smoke-test" and i + 1 < len(args):
            out_path = Path(args[i + 1])
            hw = probe_hardware_memory()
            refresh_dynamic_gpu_options(hw)
            report = {
                "app_name": state.APP_NAME,
                "app_version": state.APP_VERSION,
                "frozen": bool(getattr(sys, "frozen", False)),
                "app_dir": str(state.APP_DIR),
                "basalt_version": state.get_local_basalt_version(),
                "gpu_banner": format_gpu_banner(hw),
                "gpu_count": len(hw.get("gpus") or {}),
                "icon_found": state.resolve_asset_path("basalt_manager.ico") is not None,
            }
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            return
    root = tk.Tk()
    BasaltManagerApp(root)
    root.mainloop()
