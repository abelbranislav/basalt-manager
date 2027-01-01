"""Theme palette, preset option lists, dynamic GPU option helpers, and Tk widgets."""
from __future__ import annotations

import re
import tkinter as tk

from ..core import state


BG = "#0f172a"
CARD = "#1e293b"
CARD_ALT = "#162032"
BORDER = "#334155"
FG = "#f1f5f9"
MUTED = "#94a3b8"
ACCENT = "#38bdf8"
ACCENT_DARK = "#0284c7"
GREEN = "#22c55e"
AMBER = "#f59e0b"
RED = "#ef4444"

CONTEXT_PRESETS = [
    ("32K", 32768),
    ("64K", 65536),
    ("131K", 131072),
    ("262K", 262144),
    ("512K", 524288),
    ("1M", 1048576),
]

SLOT_PRESETS = [1, 2, 4, 6, 8]

GPU_LAYOUTS = [
    ("GPU 1 Main + GPU 0 Peer (Fastest)", "1,0", "peer"),
    ("GPU 0 Main + GPU 1 Peer (Primary Main)", "0,1", "peer"),
    ("GPU 0 + GPU 1 Layer Split (Low PCIe)", "0,1", "split"),
    ("GPU 0 Only (GPU 1 Free)", "0", None),
    ("GPU 1 Only", "1", None),
]

KV_ALL_OPTIONS = [
    ("INT8 — Recommended (balanced speed & VRAM)", "int8"),
    ("FP8 — Native compressed (Gemma 4 / Hy4 / DeepSeek)", "fp8"),
    ("Q4_0 — Compact (half VRAM of INT8)", "q4_0"),
    ("NVFP4 — 4-bit rotated KV", "nvfp4"),
    ("FP16 — Full precision (2x VRAM)", "fp16"),
]

KV_STREAM_OPTIONS = [
    ("Off — Keep all KV in VRAM", 0),
    ("64K in VRAM -> overflow to RAM", 65536),
    ("131K in VRAM -> overflow to RAM", 131072),
    ("262K in VRAM -> overflow to RAM", 262144),
]

DRAFTER_OPTIONS = [
    ("DFlash 2 — Fastest (~2x code & JSON)", "dflash2"),
    ("MTP — Multi-Token (works in Split mode)", "mtp"),
    ("Model Default — Built-in drafter", "auto"),
    ("Off — Plain decode (no drafter)", "off"),
]

VISION_OPTIONS = [
    ("Dynamic — Images & Video ON (0 idle VRAM)", "dynamic"),
    ("Off — Maximum expert VRAM headroom", "off"),
    ("GPU 0 Sidecar", "0"),
    ("CPU Sidecar (slow, 0 VRAM)", "cpu"),
]

WORKER_OPTIONS = [
    ("1 — Quietest CPU (2 GPUs)", 1),
    ("2 — Balanced (Parallel)", 2),
    ("4 — Single-GPU / RAM spill", 4),
    ("7 — Max MoE RAM Speed (8C CPU)", 7),
    ("Auto — Physical cores - 1", None),
]

ADAPT_OPTIONS = [
    ("Fast — Every 1 win (96)", (1, 96)),
    ("Balanced — Every 2 win", (2, None)),
    ("Quiet — Every 8 win (32)", (8, 32)),
]

VRAM_RESERVE_OPTIONS = [
    ("512 MiB — Max Speed", 512),
    ("700 MiB — Balanced", 700),
    ("900 MiB — Display Safe", 900),
    ("1024 MiB — Single GPU", 1024),
    ("1536 MiB — Extra Room", 1536),
    ("2048 MiB — Low VRAM", 2048),
]

PEER_RESERVE_OPTIONS = [
    ("400 MiB — Tight", 400),
    ("600 MiB — Default", 600),
    ("1024 MiB — Extra Room", 1024),
]

CONV_CACHE_OPTIONS = [
    ("Off", (0, None)),
    ("8 GiB RAM (4 parked chats)", (8192, 4)),
    ("16 GiB RAM (8 parked chats)", (16384, 8)),
    ("32 GiB RAM (12 parked chats)", (32768, 12)),
]

CHECKPOINT_POOL_OPTIONS = [
    ("4 GiB (Default)", None),
    ("8 GiB (Parallel sessions)", 8192),
    ("16 GiB (Heavy multi-agent)", 16384),
]

PROMPT_CACHE_OPTIONS = [
    ("Default — Multi-turn checkpoints (2048-tok root)", ("default", None)),
    ("Cache Shorter System Prompts (512-tok root)", ("root", 512)),
    ("Fast One-Shot Prefill (Disable checkpoints / 1-pass read)", ("off", 0)),
]

RESIDENT_BUDGET_OPTIONS = [
    ("Auto (All Available RAM)", None),
    ("16 GiB", 16),
    ("24 GiB", 24),
    ("27 GiB (2-GPU WDDM Safe)", 27),
    ("28 GiB (2-GPU WDDM Max)", 28),
    ("32 GiB", 32),
    ("48 GiB", 48),
    ("64 GiB", 64),
]

STALL_SECONDS_OPTIONS = [
    ("Default (60s)", None),
    ("120s", 120),
    ("180s (Long Cold Prefill)", 180),
    ("300s", 300),
    ("Off (0)", 0),
]

ROUTE_PRIOR_OPTIONS = [
    ("Off (Exact)", None),
    ("0.05 (Mild)", 0.05),
    ("0.1 (Recommended)", 0.1),
    ("0.25 (Aggressive)", 0.25),
    ("0.5 (Max GPU Bias)", 0.5),
]

ROUTE_TAIL_SKIP_OPTIONS = [
    ("Off (Exact)", None),
    ("4 (Fastest)", 4),
    ("5 (Balanced)", 5),
    ("6 (Mild)", 6),
    ("7 (Lightest)", 7),
]


def bind_mousewheel(toplevel: tk.Toplevel, canvas: tk.Canvas) -> None:
    """Bind smooth Windows mouse-wheel scrolling to a Canvas inside a Toplevel dialog."""
    canvas.configure(yscrollincrement=20)

    def _on_wheel(event: tk.Event) -> str:
        if not canvas.winfo_exists():
            return "break"
        bbox = canvas.bbox("all")
        if not bbox or bbox[3] <= canvas.winfo_height():
            return "break"
        delta = event.delta
        if abs(delta) >= 120:
            steps = int(-3 * (delta / 120))
        elif delta > 0:
            steps = -1
        elif delta < 0:
            steps = 1
        else:
            return "break"
        canvas.yview_scroll(steps, "units")
        return "break"

    toplevel.bind("<MouseWheel>", _on_wheel)

def refresh_dynamic_gpu_options(hw: dict) -> None:
    """Populate GPU_LAYOUTS and VISION_OPTIONS in place from detected hardware."""
    gpus = hw.get("gpus") or {}
    ordered = sorted(gpus.keys())

    def _short(idx: int) -> str:
        raw = str(gpus[idx].get("name") or f"GPU {idx}").strip()
        short = re.sub(r"^NVIDIA\s+GeForce\s+", "", raw, flags=re.I)
        return re.sub(r"^NVIDIA\s+", "", short, flags=re.I) or f"GPU {idx}"

    def _gb(idx: int) -> str:
        tot = float(gpus[idx].get("total_gib") or 0)
        return f"{round(tot):.0f} GB" if tot > 0 else "GPU"

    new_layouts: list[tuple[str, str, str | None]] = []
    if len(ordered) >= 2:
        g0, g1 = ordered[0], ordered[1]
        n0, n1 = _short(g0), _short(g1)
        new_layouts.extend([
            (f"{n1} Main + {n0} Peer (Fastest)", f"{g1},{g0}", "peer"),
            (f"{n0} Main + {n1} Peer ({_gb(g0)} Main)", f"{g0},{g1}", "peer"),
            (f"{n0} + {n1} Layer Split (Low PCIe)", f"{g0},{g1}", "split"),
            (f"{n0} + {n1} Tensor Parallel (TP2)", f"{g0},{g1}", "tensor"),
            (f"{n0} Only ({n1} Free)", str(g0), None),
            (f"{n1} Only ({_gb(g1)})", str(g1), None),
        ])
    elif len(ordered) == 1:
        g0 = ordered[0]
        new_layouts.append((f"{_short(g0)} Only ({_gb(g0)})", str(g0), None))
    else:
        new_layouts.extend([
            ("GPU 0 Main + GPU 1 Peer", "0,1", "peer"),
            ("GPU 0 + GPU 1 Layer Split", "0,1", "split"),
            ("GPU 0 Only", "0", None),
        ])
    GPU_LAYOUTS[:] = new_layouts

    primary = ordered[0] if ordered else 0
    primary_lbl = f"GPU {primary} Sidecar ({_short(primary)})" if ordered else "GPU 0 Sidecar"
    VISION_OPTIONS[:] = [
        ("Dynamic — Images & Video ON (0 idle VRAM)", "dynamic"),
        ("Off — Maximum expert VRAM headroom", "off"),
        (primary_lbl, str(primary)),
        ("CPU Sidecar (slow, 0 VRAM)", "cpu"),
    ]

def make_btn(parent, text, cmd, bg_color=CARD_ALT, fg_color=FG, width=None, padx=12, pady=6):
    btn = tk.Button(
        parent,
        text=text,
        command=cmd,
        bg=bg_color,
        fg=fg_color,
        activebackground=BORDER,
        activeforeground=FG,
        relief=tk.FLAT,
        bd=0,
        padx=padx,
        pady=pady,
        cursor="hand2",
        font=("Segoe UI Semibold", 9),
    )
    if width:
        btn.configure(width=width)
    return btn

def apply_window_icon(win: tk.Misc) -> bool:
    """Apply bundled multi-resolution basalt_manager.ico to a Tk/Toplevel window."""
    ico = state.resolve_asset_path("basalt_manager.ico")
    if ico is None:
        return False
    try:
        win.iconbitmap(default=str(ico))  # type: ignore[attr-defined]
        return True
    except Exception:
        try:
            win.iconbitmap(str(ico))  # type: ignore[attr-defined]
            return True
        except Exception:
            return False
