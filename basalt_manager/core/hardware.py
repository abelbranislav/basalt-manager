"""GPU/RAM hardware probing and automatic profile memory-fit estimation."""
from __future__ import annotations

import ctypes
import re
import shutil
import subprocess
import sys
from pathlib import Path

from . import state
from .catalog import find_catalog_entry


def format_gpu_banner(hw: dict) -> str:
    """Build a compact banner listing detected GPUs (e.g. 'GPU 0 + GPU 1')."""
    gpus = hw.get("gpus") or {}
    if not gpus:
        return "No NVIDIA GPU detected"
    names = []
    for idx in sorted(gpus.keys()):
        raw = str(gpus[idx].get("name") or f"GPU {idx}").strip()
        short = re.sub(r"^NVIDIA\s+GeForce\s+", "", raw, flags=re.I)
        short = re.sub(r"^NVIDIA\s+", "", short, flags=re.I)
        names.append(short or f"GPU {idx}")
    return " + ".join(names)

def probe_system_ram_gib() -> tuple[float, float, float]:
    """Return (used_gib, total_gib, avail_gib) using Win32 GlobalMemoryStatusEx with fallback."""
    if sys.platform == "win32":
        try:
            class _MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                total_gib = stat.ullTotalPhys / (1024 ** 3)
                avail_gib = stat.ullAvailPhys / (1024 ** 3)
                used_gib = max(0.0, total_gib - avail_gib)
                return used_gib, total_gib, avail_gib
        except Exception:
            pass
    try:
        import psutil  # type: ignore

        vm = psutil.virtual_memory()
        total_gib = vm.total / (1024 ** 3)
        avail_gib = vm.available / (1024 ** 3)
        used_gib = max(0.0, total_gib - avail_gib)
        return used_gib, total_gib, avail_gib
    except Exception:
        return 32.0, 128.0, 96.0


def probe_hardware_memory() -> dict:
    """Probe actual GPU VRAM capacities, system RAM, and free disk space on APP_DIR."""
    gpus: dict[int, dict] = {}
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=index,name,memory.total,memory.free", "--format=csv,noheader,nounits"],
            text=True,
            timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        for line in out.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 4:
                idx = int(parts[0])
                gpus[idx] = {
                    "name": parts[1],
                    "total_gib": float(parts[2]) / 1024.0,
                    "free_gib": float(parts[3]) / 1024.0,
                }
    except Exception:
        pass

    _ram_used_gib, ram_total_gib, ram_avail_gib = probe_system_ram_gib()

    disk_free_gib = 0.0
    try:
        disk_free_gib = shutil.disk_usage(state.APP_DIR).free / (1024 ** 3)
    except Exception:
        pass

    return {
        "gpus": gpus,
        "ram_total_gib": ram_total_gib,
        "ram_avail_gib": ram_avail_gib,
        "disk_free_gib": disk_free_gib,
    }


def _short_gpu_label(name: str) -> str:
    short = name.replace("NVIDIA GeForce ", "").replace("NVIDIA ", "").strip()
    return short or name


def probe_live_hardware_stats() -> dict:
    """Poll live GPU VRAM usage/temp/utilization via nvidia-smi and system RAM via GlobalMemoryStatusEx."""
    gpu_list: list[dict] = []
    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=index,name,memory.used,memory.total,temperature.gpu,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=2.5,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        for line in out.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 4:
                continue
            try:
                idx = int(parts[0])
                short_name = _short_gpu_label(parts[1])
                used_mib = float(parts[2])
                total_mib = float(parts[3])
                temp_c: int | None = None
                util_pct: int | None = None
                if len(parts) >= 5 and parts[4] not in ("", "N/A", "[N/A]"):
                    try:
                        temp_c = int(float(parts[4]))
                    except ValueError:
                        temp_c = None
                if len(parts) >= 6 and parts[5] not in ("", "N/A", "[N/A]"):
                    try:
                        util_pct = int(float(parts[5]))
                    except ValueError:
                        util_pct = None
                gpu_list.append({
                    "index": idx,
                    "name": short_name,
                    "used_gib": used_mib / 1024.0,
                    "total_gib": total_mib / 1024.0,
                    "pct": (used_mib / total_mib * 100.0) if total_mib > 0 else 0.0,
                    "temp_c": temp_c,
                    "util_pct": util_pct,
                })
            except ValueError:
                continue
    except Exception:
        gpu_list = []

    ram_used_gib, ram_total_gib, _ram_avail_gib = probe_system_ram_gib()
    return {
        "gpus": gpu_list,
        "ram_used_gib": ram_used_gib,
        "ram_total_gib": ram_total_gib,
        "ram_pct": (ram_used_gib / ram_total_gib * 100.0) if ram_total_gib > 0 else 0.0,
    }


def estimate_profile_memory(cfg_data: dict, hw: dict) -> dict:
    """Compute VRAM, System RAM, and disk fit for a Basalt v2 config against detected hardware."""
    m = cfg_data.get("models", [{}])[0]
    e = cfg_data.get("engine", {})

    model_rel = str(m.get("model", ""))
    meta = find_catalog_entry(model_rel)
    if meta is None:
        # Estimate for unknown local .basalt pack from file size
        p = state.APP_DIR / model_rel if model_rel else None
        sz = (p.stat().st_size / (1024 ** 3)) if (p and p.exists()) else 20.0
        meta = {
            "alias": Path(model_rel).stem if model_rel else "model",
            "filename": Path(model_rel).name if model_rel else "",
            "size_gib": sz,
            "dense_vram_gib": sz * 0.25,
            "experts_gib": sz * 0.75,
            "experts_can_spill_ram": True,
            "ple_gib": 0.0,
            "base_ram_gib": 1.5,
            "kv_bytes_int8": 11896,
            "slot_state_gib": 0.1,
            "modes": ["peer", "split", "single"],
            "supports_flash_engine_flags": False,
            "max_context": 1048576,
        }

    gpu_str = str(m.get("gpu", "0"))
    gpu_ids = [int(x.strip()) for x in gpu_str.split(",") if x.strip().isdigit()] or [0]
    mode = m.get("gpu-mode") if len(gpu_ids) > 1 else None

    ctx = int(m.get("max-context", e.get("max-context", 8192)) or 8192)
    kv = str(m.get("kv", e.get("kv", "int8")))
    kvr = int(m.get("kv-resident", e.get("kv-resident", 0)) or 0)
    slots = int(m.get("max-running", 1) or 1)
    vision = str(m.get("vision", "off"))
    ple_io = str(m.get("ple-io", e.get("ple-io", "direct")))
    resident_exp = bool(e.get("resident-experts", False))
    prompt_cache = e.get("prompt-cache", 6)

    vram_res_gib = float(e.get("vram-reserve-mib", 700) or 700) / 1024.0
    peer_res_gib = float(e.get("peer-reserve-mib", 600) or 600) / 1024.0
    conv_cache_gib = float(e.get("conversation-cache-mib", 0) or 0) / 1024.0
    ckpt_pool_gib = (
        0.0
        if prompt_cache == 0
        else (
            0.05
            if meta.get("arch") == "deepseek41"
            else float(e.get("checkpoint-pool-mib", 4096) or 4096) / 1024.0
        )
    )

    # KV sizing
    base_kv = float(meta.get("kv_bytes_int8", 11896))
    kv_scale = 1.0 if kv in ("int8", "fp8") else (0.5 if kv in ("q4_0", "nvfp4") else 2.0)
    bytes_per_tok = base_kv * kv_scale
    vram_cells = min(ctx, kvr) if (kvr > 0 and kvr < ctx) else ctx
    ram_cells = max(0, ctx - vram_cells)
    kv_vram_gib = (vram_cells * bytes_per_tok) / (1024 ** 3)
    kv_ram_gib = (ram_cells * bytes_per_tok) / (1024 ** 3)

    dense_gib = float(meta["dense_vram_gib"])
    experts_gib = float(meta["experts_gib"])
    can_spill = bool(meta["experts_can_spill_ram"])
    slot_vram_gib = max(0, slots - 1) * float(meta.get("slot_state_gib", 0.1)) + (0.35 if slots > 1 else 0.0)

    gpus = hw.get("gpus") or {}
    errors: list[str] = []
    warnings: list[str] = []

    if mode and mode not in meta.get("modes", ["peer", "split", "single"]):
        errors.append(f"Unsupported mode: {meta['alias']} does not support gpu-mode '{mode}'.")
    if ctx > meta.get("max_context", 1048576):
        warnings.append(f"Context {ctx:,} exceeds native {meta['max_context']:,} for {meta['alias']}.")

    vram_used_gib = 0.0
    vram_usable_gib = 0.0
    ram_spilled_experts_gib = 0.0
    vram_expert_pct = 0.0
    no_gpu_detected = not gpus

    if no_gpu_detected:
        warnings.append("No NVIDIA GPU detected via nvidia-smi — VRAM capacity cannot be verified.")
    else:
        avail_list = ", ".join(str(i) for i in sorted(gpus.keys()))
        main_id = gpu_ids[0]
        main_gpu = gpus.get(main_id)
        if main_gpu is None:
            errors.append(f"GPU {main_id} not detected (available: {avail_list}).")
            main_total = 0.0
            main_name = f"GPU {main_id} (missing)"
            main_usable = 0.0
        else:
            main_total = float(main_gpu["total_gib"])
            main_name = str(main_gpu["name"])
            main_usable = max(0.5, main_total - vram_res_gib)
        vram_usable_gib = main_usable
        vram_expert_pct = 100.0

        if mode is None:
            # Single GPU
            fixed_vram = dense_gib + kv_vram_gib + slot_vram_gib + (0.0 if can_spill else experts_gib)
            if fixed_vram > main_usable:
                if main_gpu is not None:
                    errors.append(
                        f"VRAM OVERFLOW on GPU {main_id} ({main_name}): needs {fixed_vram:.1f} GiB, only {main_usable:.1f} GiB usable (after {vram_res_gib:.1f} GiB reserve)."
                    )
                vram_used_gib = fixed_vram
                ram_spilled_experts_gib = experts_gib if can_spill else 0.0
                vram_expert_pct = 0.0 if experts_gib > 0 else 100.0
            else:
                exp_room = max(0.0, main_usable - fixed_vram)
                gpu_exp = min(experts_gib, exp_room) if can_spill else 0.0
                ram_spilled_experts_gib = max(0.0, experts_gib - gpu_exp) if can_spill else 0.0
                vram_used_gib = fixed_vram + gpu_exp
                vram_expert_pct = (gpu_exp / experts_gib * 100.0) if (can_spill and experts_gib > 0) else 100.0
        elif mode == "peer":
            # Main GPU must hold dense + KV + slots; both GPUs pool remaining room for experts
            main_fixed = dense_gib + kv_vram_gib + slot_vram_gib + (0.0 if can_spill else experts_gib)
            peer_ids = gpu_ids[1:]
            peer_usable_total = 0.0
            for pid in peer_ids:
                pg = gpus.get(pid)
                if pg is None:
                    errors.append(f"Peer GPU {pid} not detected (available: {avail_list}).")
                    continue
                peer_usable_total += max(0.0, float(pg["total_gib"]) - peer_res_gib - 0.35)
            vram_usable_gib = main_usable + peer_usable_total

            if main_fixed > main_usable:
                if main_gpu is not None:
                    errors.append(
                        f"MAIN GPU OVERFLOW on GPU {main_id} ({main_name}): dense+KV+slots need {main_fixed:.1f} GiB, only {main_usable:.1f} GiB usable. Enable RAM KV Streaming or lower context/KV."
                    )
                main_exp_room = 0.0
            else:
                main_exp_room = max(0.0, main_usable - main_fixed)

            gpu_exp = min(experts_gib, main_exp_room + peer_usable_total) if can_spill else 0.0
            ram_spilled_experts_gib = max(0.0, experts_gib - gpu_exp) if can_spill else 0.0
            vram_used_gib = main_fixed + gpu_exp
            vram_expert_pct = (gpu_exp / experts_gib * 100.0) if (can_spill and experts_gib > 0) else 100.0
        else:
            # Split mode: weights + KV + experts divide proportionally across listed GPUs
            total_usable = 0.0
            for gid in gpu_ids:
                gg = gpus.get(gid)
                if gg is None:
                    errors.append(f"GPU {gid} not detected (available: {avail_list}).")
                    continue
                total_usable += max(0.5, float(gg["total_gib"]) - vram_res_gib)
            vram_usable_gib = total_usable
            fixed_vram = dense_gib + kv_vram_gib + slot_vram_gib + (0.0 if can_spill else experts_gib)
            if fixed_vram > total_usable:
                if total_usable > 0.0:
                    errors.append(
                        f"VRAM OVERFLOW across split GPUs ({gpu_str}): needs {fixed_vram:.1f} GiB, only {total_usable:.1f} GiB usable."
                    )
                vram_used_gib = fixed_vram
                ram_spilled_experts_gib = experts_gib if can_spill else 0.0
                vram_expert_pct = 0.0 if experts_gib > 0 else 100.0
            else:
                exp_room = max(0.0, total_usable - fixed_vram)
                gpu_exp = min(experts_gib, exp_room) if can_spill else 0.0
                ram_spilled_experts_gib = max(0.0, experts_gib - gpu_exp) if can_spill else 0.0
                vram_used_gib = fixed_vram + gpu_exp
                vram_expert_pct = (gpu_exp / experts_gib * 100.0) if (can_spill and experts_gib > 0) else 100.0

    # System RAM estimate
    ple_ram_gib = float(meta.get("ple_gib", 0.0)) if ple_io == "ram" else 0.0
    # Flash-Next/Qwen4 resident-experts pins the full expert complement (~experts_gib) for zero-SSD swaps
    if can_spill and resident_exp and meta.get("supports_flash_engine_flags", False):
        ram_experts_gib = max(ram_spilled_experts_gib, experts_gib)
    else:
        ram_experts_gib = ram_spilled_experts_gib
    vision_ram_gib = 0.85 if vision == "dynamic" else 0.0
    non_expert_ram_gib = (
        float(meta.get("base_ram_gib", 1.5))
        + ple_ram_gib
        + kv_ram_gib
        + conv_cache_gib
        + ckpt_pool_gib
        + vision_ram_gib
    )
    ram_total_gib = float(hw["ram_total_gib"])
    ram_res_gib = float(e.get("ram-reserve-mib", 2048) or 0) / 1024.0
    res_budget_raw = e.get("resident-budget-gib")
    res_budget_gib = float(res_budget_raw) if res_budget_raw not in (None, "", 0) else None

    # Architectures with an SSD file tier (DeepSeek-V4.1, Hy4-flash) cap RAM experts via resident-budget-gib / ram-reserve-mib
    ssd_spilled_experts_gib = 0.0
    supports_ssd_tier = meta.get("arch") in ("deepseek41", "hy4flash")
    if can_spill and supports_ssd_tier and ram_experts_gib > 0:
        cap_experts = ram_experts_gib
        if res_budget_gib is not None:
            cap_experts = min(cap_experts, max(0.0, res_budget_gib))
        if ram_res_gib >= 8.0:
            # Basalt leaves ram-reserve-mib + >=4 GiB OS file-cache floor when cold experts stay on SSD
            max_from_reserve = max(0.0, ram_total_gib - ram_res_gib - 4.0 - non_expert_ram_gib)
            cap_experts = min(cap_experts, max_from_reserve)
        if cap_experts < ram_experts_gib - 0.1:
            ssd_spilled_experts_gib = ram_experts_gib - cap_experts
            ram_experts_gib = cap_experts

    ram_used_gib = non_expert_ram_gib + ram_experts_gib
    ram_safe_gib = max(4.0, ram_total_gib - 8.0)

    if ram_used_gib > ram_total_gib - 4.0:
        errors.append(
            f"RAM OVERFLOW: needs ~{ram_used_gib:.1f} GiB RAM, system has {ram_total_gib:.0f} GiB total. Set N-gram to SSD direct, lower RAM cache, or pick a smaller quant."
        )
    elif ram_used_gib > ram_safe_gib - 8.0:
        warnings.append(
            f"Tight System RAM: ~{ram_used_gib:.1f} / {ram_total_gib:.0f} GiB (close other heavy apps before starting)."
        )

    if ssd_spilled_experts_gib > 0.5 and not errors:
        warnings.append(
            f"Low-RAM cap active (~{ram_res_gib:.0f} GiB reserved): ~{ssd_spilled_experts_gib:.1f} GiB coldest experts stay on SSD (LRU-cached into RAM)."
        )
    elif can_spill and experts_gib > 0 and ram_spilled_experts_gib > 0.5 and not errors:
        warnings.append(
            f"{ram_spilled_experts_gib:.1f} GiB of experts spill to RAM ({vram_expert_pct:.0f}% in VRAM — decode will run slower than 100% VRAM)."
        )

    # Disk space check when model is not downloaded yet
    if model_rel and not (state.APP_DIR / model_rel).exists():
        need_disk = float(meta.get("size_gib", 0.0))
        free_disk = float(hw.get("disk_free_gib", 0.0))
        if need_disk > 0 and free_disk > 0 and need_disk > free_disk - 5.0:
            warnings.append(
                f"Low disk on {state.APP_DIR.drive}: {free_disk:.1f} GiB free, pack needs {need_disk:.1f} GiB to download."
            )

    status = "error" if errors else ("warn" if warnings else "ok")
    if no_gpu_detected and not errors:
        headline = f"⚠ NO NVIDIA GPU DETECTED  |  RAM: ~{ram_used_gib:.1f} / {ram_total_gib:.0f} GiB"
    else:
        icon = "✗ WON'T FIT" if status == "error" else ("⚠ TIGHT / SPILL" if status == "warn" else "✓ FITS")
        exp_txt = f" · {vram_expert_pct:.0f}% experts in VRAM" if (can_spill and experts_gib > 0) else ""
        headline = (
            f"{icon}  |  VRAM: ~{vram_used_gib:.1f} / {vram_usable_gib:.1f} GiB usable{exp_txt}  ·  "
            f"RAM: ~{ram_used_gib:.1f} / {ram_total_gib:.0f} GiB"
        )
    return {
        "status": status,
        "headline": headline,
        "vram_used_gib": vram_used_gib,
        "vram_usable_gib": vram_usable_gib,
        "ram_used_gib": ram_used_gib,
        "ram_total_gib": ram_total_gib,
        "vram_expert_pct": vram_expert_pct,
        "errors": errors,
        "warnings": warnings,
        "messages": errors + warnings,
    }
