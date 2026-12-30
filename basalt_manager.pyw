"""Basalt Manager — Windows desktop launcher, updater, multi-model profile wizard & monitor for Basalt."""
from __future__ import annotations

import copy
import ctypes
import json
import os
import queue
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, simpledialog, ttk
import urllib.error
import urllib.request
import webbrowser
import zipfile

APP_NAME = "Basalt Manager"
APP_VERSION = "1.2.0"
EXE_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent


def _resolve_app_dir() -> Path:
    """Resolve the Basalt directory from --dir, EXE_DIR (if it has basalt.exe), saved basalt_dir, or EXE_DIR."""
    args = sys.argv[1:]
    for i, a in enumerate(args):
        if a == "--dir" and i + 1 < len(args):
            return Path(args[i + 1]).expanduser().resolve()
        if a.startswith("--dir="):
            return Path(a.split("=", 1)[1]).expanduser().resolve()
    if (EXE_DIR / "bin" / "basalt.exe").exists():
        return EXE_DIR
    saved_cfg = EXE_DIR / "manager_settings.json"
    if saved_cfg.exists():
        try:
            raw = json.loads(saved_cfg.read_text(encoding="utf-8"))
            bd = str(raw.get("basalt_dir") or "").strip()
            if bd and Path(bd).is_dir():
                return Path(bd).resolve()
        except Exception:
            pass
    return EXE_DIR


APP_DIR = _resolve_app_dir()
MODELS_DIR = APP_DIR / "models"
SETTINGS_FILE = APP_DIR / "manager_settings.json"
BASALT_EXE = APP_DIR / "bin" / "basalt.exe"
VENV_PYTHON = APP_DIR / ".venv" / "Scripts" / "python.exe"
VENV_PIP = APP_DIR / ".venv" / "Scripts" / "pip.exe"
VENV_HF = APP_DIR / ".venv" / "Scripts" / "hf.exe"
API_KEY_FILE = APP_DIR / "api_key.txt"
GITHUB_LATEST_RELEASE_API = "https://api.github.com/repos/jesdga95/basalt/releases/latest"
GITHUB_RELEASES_API = "https://api.github.com/repos/jesdga95/basalt/releases?per_page=10"
MODELS_JSON_URL = "https://raw.githubusercontent.com/jesdga95/basalt/main/docs/models/models.json"
MODEL_CATALOG_CACHE_FILE = APP_DIR / "model_catalog_cache.json"
SPEED_CALIBRATION_FILE = APP_DIR / "speed_calibration.json"

DEFAULT_MANAGER_SETTINGS = {
    "weights_dir": str(MODELS_DIR),
    "engram_dir": str(MODELS_DIR / "engram"),
    "default_max_part_gb": 150.0,
    "minimize_to_tray": False,
    "auto_start_last_profile": False,
    "last_profile": "",
}


def set_app_dir(new_dir: Path, persist: bool = False) -> None:
    """Switch active Basalt installation directory at runtime and update all derived paths."""
    global APP_DIR, MODELS_DIR, SETTINGS_FILE, BASALT_EXE
    global VENV_PYTHON, VENV_PIP, VENV_HF, API_KEY_FILE, MODEL_CATALOG_CACHE_FILE, SPEED_CALIBRATION_FILE
    resolved = Path(new_dir).expanduser().resolve()
    APP_DIR = resolved
    MODELS_DIR = APP_DIR / "models"
    SETTINGS_FILE = APP_DIR / "manager_settings.json"
    BASALT_EXE = APP_DIR / "bin" / "basalt.exe"
    VENV_PYTHON = APP_DIR / ".venv" / "Scripts" / "python.exe"
    VENV_PIP = APP_DIR / ".venv" / "Scripts" / "pip.exe"
    VENV_HF = APP_DIR / ".venv" / "Scripts" / "hf.exe"
    API_KEY_FILE = APP_DIR / "api_key.txt"
    MODEL_CATALOG_CACHE_FILE = APP_DIR / "model_catalog_cache.json"
    SPEED_CALIBRATION_FILE = APP_DIR / "speed_calibration.json"
    DEFAULT_MANAGER_SETTINGS["weights_dir"] = str(MODELS_DIR)
    DEFAULT_MANAGER_SETTINGS["engram_dir"] = str(MODELS_DIR / "engram")
    if persist:
        exe_cfg = EXE_DIR / "manager_settings.json"
        existing: dict = {}
        if exe_cfg.exists():
            try:
                loaded = json.loads(exe_cfg.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    existing = loaded
            except Exception:
                existing = {}
        existing["basalt_dir"] = str(resolved)
        try:
            exe_cfg.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")
        except Exception:
            pass


def load_manager_settings() -> dict:
    data = dict(DEFAULT_MANAGER_SETTINGS)
    if SETTINGS_FILE.exists():
        try:
            raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k in DEFAULT_MANAGER_SETTINGS:
                    if k not in raw or raw[k] is None:
                        continue
                    if k in ("weights_dir", "engram_dir") and str(raw[k]).strip() == "":
                        continue
                    if k in ("minimize_to_tray", "auto_start_last_profile"):
                        data[k] = bool(raw[k])
                    elif k == "last_profile":
                        data[k] = str(raw[k])
                    else:
                        data[k] = raw[k]
        except Exception:
            pass
    return data


def save_manager_settings(data: dict) -> None:
    existing: dict = {}
    if SETTINGS_FILE.exists():
        try:
            loaded = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except Exception:
            existing = {}
    clean = dict(existing)
    if "weights_dir" in data:
        clean["weights_dir"] = str(data.get("weights_dir") or MODELS_DIR).strip()
    else:
        clean["weights_dir"] = str(existing.get("weights_dir") or MODELS_DIR).strip()
    if "engram_dir" in data:
        clean["engram_dir"] = str(data.get("engram_dir") or str(MODELS_DIR / "engram")).strip()
    else:
        clean["engram_dir"] = str(existing.get("engram_dir") or str(MODELS_DIR / "engram")).strip()
    if "default_max_part_gb" in data:
        clean["default_max_part_gb"] = float(data.get("default_max_part_gb") or 150.0)
    else:
        clean["default_max_part_gb"] = float(existing.get("default_max_part_gb") or 150.0)
    clean["minimize_to_tray"] = bool(
        data["minimize_to_tray"] if "minimize_to_tray" in data else existing.get("minimize_to_tray", False)
    )
    clean["auto_start_last_profile"] = bool(
        data["auto_start_last_profile"]
        if "auto_start_last_profile" in data
        else existing.get("auto_start_last_profile", False)
    )
    clean["last_profile"] = str(
        data["last_profile"] if "last_profile" in data else existing.get("last_profile", "")
    )
    SETTINGS_FILE.write_text(json.dumps(clean, indent=2) + "\n", encoding="utf-8")


def get_weights_dir() -> Path:
    return Path(load_manager_settings()["weights_dir"])


def get_engram_dir() -> Path:
    return Path(load_manager_settings()["engram_dir"])


def disk_free_info(path: Path) -> tuple[float, str]:
    """Return (free_gb_decimal, formatted_label) for path or its nearest existing ancestor."""
    probe = path
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        usage = shutil.disk_usage(probe)
        free_gb = usage.free / 1e9
        free_gib = usage.free / (1024 ** 3)
        drv = probe.drive or str(probe)
        return free_gb, f"{drv}  {free_gb:.1f} GB ({free_gib:.1f} GiB) free"
    except OSError:
        return 0.0, "disk unavailable"


def _import_model_file():
    tools_dir = str(APP_DIR / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import model_file as mf  # type: ignore
    return mf


def _is_secondary_part_name(name: str) -> bool:
    m = re.search(r"-(\d{2})\.basalt$", name, re.I)
    return bool(m and int(m.group(1)) > 1)


def inspect_basalt_pack(pack_path: Path) -> dict:
    """Read header, section sizes, part files, symlink status, and auto Engram split point."""
    mf = _import_model_file()
    m = mf.ModelFile(str(pack_path))
    sections: list[dict] = []
    engram_idx = None
    bytes_before_engram = 65536
    align = 2 * 1024 * 1024

    def _al(pos: int) -> int:
        return (pos + align - 1) // align * align

    for idx, (name, (part_idx, size, _sha)) in enumerate(m.sections.items()):
        _p, off, _sz = m.at(name)
        sections.append({
            "index": idx,
            "name": name,
            "part": part_idx,
            "offset": off,
            "size": size,
            "file": _p,
        })
        if engram_idx is None and name.lower() in ("engram", "ple", "per_layer_token_embd"):
            engram_idx = idx
        if engram_idx is None:
            bytes_before_engram = _al(bytes_before_engram) + size

    total_bytes = sum(s["size"] for s in sections)
    parts_info: list[dict] = []
    for k, p_str in enumerate(m.parts):
        p = Path(p_str)
        is_link = p.is_symlink()
        target = ""
        if is_link:
            try:
                target = str(p.resolve())
            except OSError:
                target = str(os.readlink(p))
        sz = p.stat().st_size if p.exists() else 0
        parts_info.append({
            "part": k + 1,
            "path": str(p),
            "size": sz,
            "is_symlink": is_link,
            "target": target,
        })

    auto_split_gb = None
    engram_bytes = 0
    if engram_idx is not None and engram_idx > 0:
        # Round up slightly (to nearest 2 GB) above sections before engram so engram lands cleanly in Part 2
        raw_gb = bytes_before_engram / 1e9
        engram_bytes = sum(s["size"] for s in sections[engram_idx:])
        # Make sure the limit is >= largest single section (e.g. engram itself)
        min_needed = max(raw_gb + 1.5, max(s["size"] for s in sections) / 1e9 + 0.5)
        auto_split_gb = float(int(min_needed + 1.99))

    return {
        "path": str(pack_path),
        "version": m.version,
        "part_count": len(m.parts),
        "parts": parts_info,
        "sections": sections,
        "total_bytes": total_bytes,
        "has_engram": engram_idx is not None,
        "engram_idx": engram_idx,
        "bytes_before_engram": bytes_before_engram if engram_idx is not None else total_bytes,
        "engram_tail_bytes": engram_bytes,
        "auto_split_gb": auto_split_gb,
    }


def preview_split_plan(pack_path: Path, max_part_gb: float) -> dict:
    """Dry-run model_file.plan_parts + PartPlan without modifying any file."""
    mf = _import_model_file()
    limit = int(max_part_gb * 1e9)
    m = mf.ModelFile(str(pack_path))
    glue = mf.glue_names(m.read("meta"), m.sections) if "meta" in m.sections else frozenset()
    sec_list = [(n, v[1]) for n, v in m.sections.items()]
    plan_names = mf.plan_parts(sec_list, limit, glue)
    info = {n: (v[1], v[2]) for n, v in m.sections.items()}
    pp = mf.PartPlan(info, plan_names)
    paths = pp.paths(str(pack_path.parent), mf.stem_of(str(pack_path)))
    parts = []
    for k, names in enumerate(pp.plan):
        parts.append({
            "part": k + 1,
            "filename": Path(paths[k]).name,
            "size": pp.sizes[k],
            "sections": names,
        })
    return {"part_count": len(parts), "limit": limit, "parts": parts}


def create_ntfs_symlink(link_path: Path, target_path: Path) -> tuple[bool, str]:
    """Create a Windows file symlink link_path -> target_path, elevating via UAC only if needed."""
    if link_path.exists() or link_path.is_symlink():
        return False, f"Link path already exists: {link_path}"
    try:
        os.symlink(str(target_path), str(link_path))
        return True, "Created NTFS symbolic link directly."
    except OSError as exc:
        # WinError 1314: A required privilege is not held by the client (Developer Mode off)
        if getattr(exc, "winerror", None) != 1314 and os.name != "nt":
            return False, str(exc)
    # Fallback: single elevated mklink via UAC prompt
    def _ps_quote(s: str) -> str:
        return s.replace("'", "''")

    cmd_args = f'/c mklink "{link_path}" "{target_path}"'
    ps_script = (
        f"$p = Start-Process -FilePath 'cmd.exe' -ArgumentList '{_ps_quote(cmd_args)}' "
        f"-Verb RunAs -Wait -PassThru; exit $p.ExitCode"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if link_path.is_symlink():
            return True, "Created NTFS symbolic link via UAC elevation."
        err = (res.stderr or res.stdout or f"exit {res.returncode}").strip()
        return False, f"Elevated mklink did not create symlink ({err})."
    except Exception as exc:
        return False, f"Failed to run elevated mklink: {exc}"


def move_file_with_progress(src: Path, dst: Path, progress_cb=None) -> None:
    """Safely move src -> dst (instant rename on same drive; chunked verified copy across drives)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.resolve() == dst.resolve() if dst.exists() else False:
        return
    if dst.exists() or dst.is_symlink():
        raise FileExistsError(f"Destination already exists: {dst}")
    # Same drive -> instant rename
    if src.drive.lower() == dst.drive.lower():
        if progress_cb:
            progress_cb(f"Renaming {src.name} -> {dst} (same drive)...", 100.0)
        os.replace(str(src), str(dst))
        return
    total = src.stat().st_size
    tmp = dst.with_name(dst.name + ".moving_tmp")
    if tmp.exists():
        tmp.unlink()
    chunk_sz = 32 * 1024 * 1024
    copied = 0
    t0 = time.monotonic()
    last_report = 0.0
    try:
        with open(src, "rb") as fin, open(tmp, "wb") as fout:
            while True:
                buf = fin.read(chunk_sz)
                if not buf:
                    break
                fout.write(buf)
                copied += len(buf)
                now = time.monotonic()
                if progress_cb and (now - last_report >= 0.4 or copied == total):
                    last_report = now
                    elapsed = max(0.01, now - t0)
                    mbps = (copied / (1024 * 1024)) / elapsed
                    pct = (copied * 100.0 / total) if total > 0 else 100.0
                    progress_cb(
                        f"Moving {src.name} -> {dst.parent}: {copied / 1e9:.2f} / {total / 1e9:.2f} GB ({pct:.1f}% · {mbps:.0f} MB/s)",
                        pct,
                    )
            fout.flush()
            os.fsync(fout.fileno())
        if tmp.stat().st_size != total:
            raise IOError(f"Size mismatch after copy: expected {total}, got {tmp.stat().st_size}")
        os.replace(str(tmp), str(dst))
        src.unlink()
    except BaseException:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        raise

PROFILE_LABELS = {
    "basalt_config.json": "Qwen4-35B — Preferred (Low CPU · 131K)",
    "basalt_config_original.json": "Qwen4-35B — Original (262K Peer Defaults)",
    "basalt_config_speed.json": "Qwen4-35B — Max Speed (Peer + DFlash 2)",
    "basalt_config_low_cpu.json": "Qwen4-35B — Lowest CPU (1 Worker)",
    "basalt_config_low_vram.json": "Qwen4-35B — Low VRAM (Single GPU)",
    "basalt_config_max_context.json": "Qwen4-35B — Max Context (1M RAM Stream)",
    "basalt_config_parallel.json": "Qwen4-35B — Parallel Slots (4x)",
    "basalt_config_split.json": "Qwen4-35B — Layer Split (2 GPUs)",
    "basalt_config_qwen38_27b.json": "Qwen3.8-27B Dense — Default (131K Split)",
    "basalt_config_inkling2_mini.json": "Inkling 2 Mini — Default (131K Peer)",
    "basalt_config_gemma4_26b.json": "Gemma 4 26B A4B — Default (131K · Single GPU)",
    "basalt_config_gemma4_12b.json": "Gemma 4 12B Dense — Default (131K · Single GPU)",
    "basalt_config_qwen38_flash_next.json": "Qwen3.8-Flash-Next — Default (131K Peer+RAM)",
    "basalt_config_hy4_flash.json": "Hy4-flash — Default (131K Peer+RAM)",
    "basalt_config_deepseek_v41_1214_split.json": "DeepSeek-V4.1-Flash-1214 — Best Overall (131K Split · v0.8.0+)",
    "basalt_config_deepseek_v41_1214_peer.json": "DeepSeek-V4.1-Flash-1214 — 2-GPU Peer (131K)",
    "basalt_config_deepseek_v41_1214_turbo.json": "DeepSeek-V4.1-Flash-1214 — Max Speed Turbo (Peer + Route Prior)",
    "basalt_config_deepseek_v41_1214_split_drive.json": "DeepSeek-V4.1-Flash-1214 — Split Drive (Weights + NVMe Engram)",
    "basalt_config_deepseek_v41_1214_low_ram.json": "DeepSeek-V4.1-Flash-1214 — Low RAM (64K)",
    "basalt_config_deepseek_v41_1214_low_ram_split_drive.json": "DeepSeek-V4.1-Flash-1214 — Low RAM Split-Drive",
    "basalt_config_deepseek_v41_1214_fast_ram.json": "DeepSeek-V4.1-Flash-1214 — Fast Full-RAM (Single GPU · 131K)",
    "basalt_config_deepseek_v41_1214_turbo_max.json": "DeepSeek-V4.1-Flash-1214 — Turbo Max (2 GPU Peer · 131K)",
    "basalt_config_deepseek_v41_1214_turbo_max_512k.json": "DeepSeek-V4.1-Flash-1214 — Turbo Max 512K (2 GPU Peer · 524K Ctx)",
    "basalt_config_deepseek_v41_1214_turbo_max_1m.json": "DeepSeek-V4.1-Flash-1214 — Turbo Max 1M (2 GPU Peer · 1M Ctx)",
    "basalt_config_muse_glimmer_15.json": "Muse Glimmer 1.5 30B — 2-GPU Split (262K · DFlash 2 · INT8 KV · v0.10.0+)",
    "basalt_config_muse_glimmer_15_1m.json": "Muse Glimmer 1.5 30B — 1M Context Split (1M · DFlash 2 · NVFP4 KV · v0.10.0+)",
    "basalt_config_mistral_5_nano_preview_mxfp4_default.json": "Mistral 5 Nano — Default (Single GPU · 262K · FP8 · Vision)",
    "basalt_config_mistral_5_nano_preview_mxfp4_max_speed.json": "Mistral 5 Nano — Max Speed (2 GPU Peer · 131K · FP8 · MTP)",
    "basalt_config_mistral_5_nano_preview_mxfp4_max_context.json": "Mistral 5 Nano — Max Context (Single GPU · 1M · FP8 · Vision)",
    "basalt_config_mistral_5_nano_preview_mxfp4_optimized.json": "Mistral 5 Nano — Optimized (2 GPU Peer · 262K · Balanced CPU · Vision)",
}

# Supported Basalt model catalog (verified against Basalt v0.7.3 & Hugging Face)
MODEL_CATALOG = [
    {
        "id": "qwen4-35b-nvfp4",
        "label": "Qwen4-35B-A3B NVFP4 (32 GiB · MoE 1M · Fits 28+ GB VRAM)",
        "alias": "qwen4-35b-a3b",
        "filename": "Qwen4-35B-A3B-NVFP4.basalt",
        "repo": "jesdga/Qwen4-35B-A3B-Basalt",
        "arch": "qwen4_a3b",
        "size_gib": 32.0,
        "max_context": 1048576,
        "default_context": 131072,
        "kv_choices": ["int8", "q4_0", "fp16"],
        "default_kv": "int8",
        "kv_bytes_int8": 11896,
        "modes": ["peer", "split", "single"],
        "default_gpu": ("1,0", "peer"),
        "has_drafter_choice": True,
        "has_ple": True,
        "default_ple": "ram",
        "has_vision": True,
        "has_video": True,
        "supports_flash_engine_flags": True,
        "supports_kv_resident": True,
        "dense_vram_gib": 3.0,
        "experts_gib": 16.9,
        "experts_can_spill_ram": True,
        "ple_gib": 10.73,
        "base_ram_gib": 1.5,
        "slot_state_gib": 0.08,
        "hw_note": "Ideal fit on 28+ GB VRAM: 100% experts in VRAM + 10.7 GiB N-gram in RAM.",
    },
    {
        "id": "qwen4-35b-mxfp8",
        "label": "Qwen4-35B-A3B MXFP8 (57.6 GiB · Higher Precision · v0.7.3+ Peer)",
        "alias": "qwen4-35b-a3b-mxfp8",
        "filename": "Qwen4-35B-A3B-MXFP8.basalt",
        "repo": "jesdga/Qwen4-35B-A3B-Basalt",
        "arch": "qwen4_a3b",
        "size_gib": 57.6,
        "max_context": 1048576,
        "default_context": 131072,
        "kv_choices": ["int8", "q4_0", "fp16"],
        "default_kv": "int8",
        "kv_bytes_int8": 11896,
        "modes": ["peer", "single"],
        "default_gpu": ("1,0", "peer"),
        "has_drafter_choice": True,
        "has_ple": True,
        "default_ple": "ram",
        "has_vision": True,
        "has_video": True,
        "supports_flash_engine_flags": True,
        "supports_kv_resident": True,
        "dense_vram_gib": 3.4,
        "experts_gib": 34.0,
        "experts_can_spill_ram": True,
        "ple_gib": 19.5,
        "base_ram_gib": 1.5,
        "slot_state_gib": 0.08,
        "hw_note": "Requires Basalt v0.7.3+ for Peer mode; overflow experts stay in system RAM.",
    },
    {
        "id": "qwen38-27b",
        "label": "Qwen3.8-27B Dense NVFP4 (19.7 GiB · 262K · Split 2 GPUs)",
        "alias": "qwen3.8-27b",
        "filename": "Qwen3.8-27B-QUASAR-NVFP4.basalt",
        "repo": "jesdga/Qwen3.8-27B-Basalt",
        "arch": "qwen35",
        "size_gib": 19.7,
        "max_context": 262144,
        "default_context": 131072,
        "kv_choices": ["int8", "nvfp4", "fp16"],
        "default_kv": "int8",
        "kv_bytes_int8": 33792,
        "modes": ["split", "peer", "single"],
        "default_gpu": ("0,1", "split"),
        "has_drafter_choice": False,
        "has_ple": False,
        "default_ple": None,
        "has_vision": True,
        "has_video": True,
        "supports_flash_engine_flags": False,
        "supports_kv_resident": True,
        "dense_vram_gib": 16.0,
        "experts_gib": 0.0,
        "experts_can_spill_ram": False,
        "ple_gib": 0.0,
        "base_ram_gib": 2.8,
        "slot_state_gib": 0.15,
        "hw_note": "Dense 27B (~16 GiB weights + ~4.1 GiB KV @ 131K): fits cleanly in 2-GPU Split.",
    },
    {
        "id": "inkling2-mini",
        "label": "Inkling 2 Mini NVFP4-MX8 (18.3 GiB · MoE 1M · Apache 2.0)",
        "alias": "inkling-2-mini",
        "filename": "Inkling-2-Mini-NVFP4-MX8.basalt",
        "repo": "jesdga/Inkling-2-Mini-Basalt",
        "arch": "inkling2",
        "size_gib": 18.3,
        "max_context": 1048576,
        "default_context": 131072,
        "kv_choices": ["int8", "fp8", "nvfp4", "fp16"],
        "default_kv": "int8",
        "kv_bytes_int8": 18432,
        "modes": ["peer", "split", "single"],
        "default_gpu": ("1,0", "peer"),
        "has_drafter_choice": False,
        "has_ple": False,
        "default_ple": None,
        "has_vision": True,
        "has_video": False,
        "supports_flash_engine_flags": False,
        "supports_kv_resident": False,
        "dense_vram_gib": 3.2,
        "experts_gib": 14.7,
        "experts_can_spill_ram": True,
        "ple_gib": 0.0,
        "base_ram_gib": 1.5,
        "slot_state_gib": 0.10,
        "hw_note": "18.3 GiB total: fits 100% across 28+ GB VRAM in Peer mode at 131K+.",
    },
    {
        "id": "gemma4-26b",
        "label": "Gemma 4 26B A4B NVFP4-F8 (17.2 GiB · MoE 262K · Single GPU+RAM)",
        "alias": "gemma-4-26b-a4b",
        "filename": "Gemma-4-26B-A4B-it-NVFP4-F8.basalt",
        "repo": "jesdga/Gemma-4-Basalt",
        "arch": "gemma4",
        "size_gib": 17.2,
        "max_context": 262144,
        "default_context": 131072,
        "kv_choices": ["fp8", "fp16"],
        "default_kv": "fp8",
        "kv_bytes_int8": 6144,
        "modes": ["single"],
        "default_gpu": ("0", None),
        "has_drafter_choice": False,
        "has_ple": False,
        "default_ple": None,
        "has_vision": True,
        "has_video": False,
        "supports_flash_engine_flags": False,
        "supports_kv_resident": False,
        "dense_vram_gib": 4.5,
        "experts_gib": 11.5,
        "experts_can_spill_ram": True,
        "ple_gib": 0.0,
        "base_ram_gib": 1.5,
        "slot_state_gib": 0.08,
        "hw_note": "Single GPU only: runs on primary GPU + overflow experts in system RAM.",
    },
    {
        "id": "gemma4-12b",
        "label": "Gemma 4 12B Dense F8 (13.4 GiB · 262K · Text-Only · Single GPU)",
        "alias": "gemma-4-12b",
        "filename": "Gemma-4-12B-it-F8.basalt",
        "repo": "jesdga/Gemma-4-Basalt",
        "arch": "gemma4",
        "size_gib": 13.4,
        "max_context": 262144,
        "default_context": 131072,
        "kv_choices": ["fp8", "fp16"],
        "default_kv": "fp8",
        "kv_bytes_int8": 8192,
        "modes": ["single"],
        "default_gpu": ("0", None),
        "has_drafter_choice": False,
        "has_ple": False,
        "default_ple": None,
        "has_vision": False,
        "has_video": False,
        "supports_flash_engine_flags": False,
        "supports_kv_resident": False,
        "dense_vram_gib": 12.0,
        "experts_gib": 0.0,
        "experts_can_spill_ram": False,
        "ple_gib": 0.0,
        "base_ram_gib": 1.6,
        "slot_state_gib": 0.08,
        "hw_note": "Fits 100% on a 16 GB GPU (leaves secondary GPU completely free).",
    },
    {
        "id": "qwen38-flash-next-iq4",
        "label": "Qwen3.8-Flash-Next UD-IQ4_XS (90.9 GiB · Large MoE · Peer+RAM)",
        "alias": "qwen3.8-flash-next",
        "filename": "Qwen3.8-FN-UD-IQ4_XS.basalt",
        "repo": "jesdga/Qwen3.8-Flash-Next-Basalt",
        "arch": "qwen4exp",
        "size_gib": 90.9,
        "max_context": 262144,
        "default_context": 131072,
        "kv_choices": ["int8", "q4_0", "fp16"],
        "default_kv": "int8",
        "kv_bytes_int8": 14336,
        "modes": ["peer", "split", "single"],
        "default_gpu": ("1,0", "peer"),
        "has_drafter_choice": False,
        "has_ple": False,
        "default_ple": None,
        "has_vision": True,
        "has_video": True,
        "supports_flash_engine_flags": True,
        "supports_kv_resident": True,
        "dense_vram_gib": 4.5,
        "experts_gib": 85.0,
        "experts_can_spill_ram": True,
        "ple_gib": 0.0,
        "base_ram_gib": 2.0,
        "slot_state_gib": 0.12,
        "hw_note": "Fits well in 28+ GB VRAM + 128 GB RAM (~69 GiB RAM experts). Needs 91 GiB disk.",
    },
    {
        "id": "qwen38-flash-next-nvfp4",
        "label": "Qwen3.8-Flash-Next NVFP4-DQ6_K (122.6 GiB · Large MoE · Tight RAM)",
        "alias": "qwen3.8-flash-next-nvfp4",
        "filename": "Qwen3.8-FN-NVFP4-DQ6_K.basalt",
        "repo": "jesdga/Qwen3.8-Flash-Next-Basalt",
        "arch": "qwen4exp",
        "size_gib": 122.6,
        "max_context": 262144,
        "default_context": 131072,
        "kv_choices": ["int8", "q4_0", "fp16"],
        "default_kv": "int8",
        "kv_bytes_int8": 14336,
        "modes": ["peer", "split", "single"],
        "default_gpu": ("1,0", "peer"),
        "has_drafter_choice": False,
        "has_ple": False,
        "default_ple": None,
        "has_vision": True,
        "has_video": True,
        "supports_flash_engine_flags": True,
        "supports_kv_resident": True,
        "dense_vram_gib": 4.5,
        "experts_gib": 117.0,
        "experts_can_spill_ram": True,
        "ple_gib": 0.0,
        "base_ram_gib": 2.0,
        "slot_state_gib": 0.12,
        "hw_note": "High RAM (~100 GiB RAM needed after 28+ GB VRAM; prefer UD-IQ4_XS on tighter rigs).",
    },
    {
        "id": "hy4-flash",
        "label": "Hy4-flash NVFP4 (147.8 GiB disk · 85.4 GiB loaded · MoE 1M)",
        "alias": "hy4-flash",
        "filename": "Hy4-flash-NVFP4.basalt",
        "repo": "jesdga/Hy4-flash-Basalt",
        "arch": "hy4flash",
        "size_gib": 147.8,
        "max_context": 1048576,
        "default_context": 131072,
        "kv_choices": ["fp8", "fp16"],
        "default_kv": "fp8",
        "kv_bytes_int8": 6912,
        "modes": ["peer", "split", "single"],
        "default_gpu": ("1,0", "peer"),
        "has_drafter_choice": False,
        "has_ple": True,
        "default_ple": "direct",
        "has_vision": True,
        "has_video": False,
        "supports_flash_engine_flags": False,
        "supports_kv_resident": False,
        "dense_vram_gib": 7.2,
        "experts_gib": 77.8,
        "experts_can_spill_ram": True,
        "ple_gib": 59.0,
        "base_ram_gib": 2.0,
        "slot_state_gib": 0.10,
        "hw_note": "Loads ~85.4 GiB (63 GiB Engram stays on SSD with ple-io=direct). Needs 148 GiB disk.",
    },
    {
        "id": "deepseek-v41-1214-iq1m",
        "label": "DeepSeek-V4.1-Flash-1214 UD-IQ1_M (242 GiB disk · 133 GiB active · v0.8.0+)",
        "alias": "deepseek-v4.1-flash-1214",
        "filename": "DeepSeek-V4.1-Flash-1214-UD-IQ1_M.basalt",
        "repo": "jesdga/DeepSeek-V4.1-Flash-1214-Basalt",
        "arch": "deepseek41",
        "size_gib": 242.1,
        "max_context": 1048576,
        "default_context": 131072,
        "kv_choices": ["fp8", "fp16"],
        "default_kv": "fp8",
        "kv_bytes_int8": 920,
        "modes": ["split", "peer", "single"],
        "default_gpu": ("0,1", "split"),
        "has_drafter_choice": False,
        "has_ple": True,
        "default_ple": "direct",
        "has_vision": True,
        "has_video": False,
        "supports_flash_engine_flags": False,
        "supports_kv_resident": False,
        "dense_vram_gib": 10.0,
        "experts_gib": 123.1,
        "experts_can_spill_ram": True,
        "ple_gib": 103.0,
        "base_ram_gib": 2.5,
        "slot_state_gib": 0.10,
        "hw_note": "Requires Basalt v0.8.0+ (format v3). ~133 GiB active fits large VRAM + RAM rigs; 103 GiB Engram streams from SSD.",
    },
    {
        "id": "deepseek-v41-1214-iq1m-parts",
        "label": "DeepSeek-V4.1-Flash-1214 UD-IQ1_M Split-Parts (-01 Weights + -02 NVMe Engram)",
        "alias": "deepseek-v4.1-flash-1214",
        "filename": "DeepSeek-V4.1-Flash-1214-UD-IQ1_M-01.basalt",
        "repo": "",
        "source_repo": "jesdga/DeepSeek-V4.1-Flash-1214-Basalt",
        "source_filename": "DeepSeek-V4.1-Flash-1214-UD-IQ1_M.basalt",
        "arch": "deepseek41",
        "size_gib": 242.1,
        "max_context": 1048576,
        "default_context": 131072,
        "kv_choices": ["fp8", "fp16"],
        "default_kv": "fp8",
        "kv_bytes_int8": 920,
        "modes": ["split", "peer", "single"],
        "default_gpu": ("0,1", "split"),
        "has_drafter_choice": False,
        "has_ple": True,
        "default_ple": "direct",
        "has_vision": True,
        "has_video": False,
        "supports_flash_engine_flags": False,
        "supports_kv_resident": False,
        "dense_vram_gib": 10.0,
        "experts_gib": 123.1,
        "experts_can_spill_ram": True,
        "ple_gib": 103.0,
        "base_ram_gib": 2.5,
        "slot_state_gib": 0.10,
        "hw_note": "Created via resplit.py --max-part-gb 150: Part 1 (148 GB) on primary drive + Part 2 (111 GB Engram) symlinked to fast NVMe.",
    },
    {
        "id": "deepseek-v41-stq",
        "label": "DeepSeek-V4.1-Flash-1017 STQ 1.75bpw (254 GiB disk · 121 GiB loaded)",
        "alias": "deepseek-v4.1-flash",
        "filename": "DeepSeek-V4.1-Flash-1017-STQ-1.75bpw-Q8Trunk.basalt",
        "repo": "florian862-art/DeepSeek-V4.1-Flash-1017-STQ-Basalt",
        "arch": "deepseek41",
        "size_gib": 254.1,
        "max_context": 1048576,
        "default_context": 131072,
        "kv_choices": ["fp8", "fp16"],
        "default_kv": "fp8",
        "kv_bytes_int8": 920,
        "modes": ["split", "peer", "single"],
        "default_gpu": ("0,1", "split"),
        "has_drafter_choice": False,
        "has_ple": True,
        "default_ple": "direct",
        "has_vision": True,
        "has_video": False,
        "supports_flash_engine_flags": False,
        "supports_kv_resident": False,
        "dense_vram_gib": 7.0,
        "experts_gib": 114.0,
        "experts_can_spill_ram": True,
        "ple_gib": 115.0,
        "base_ram_gib": 2.5,
        "slot_state_gib": 0.10,
        "hw_note": "Heavy: 121 GiB loaded across VRAM + RAM; requires 254 GiB SSD space.",
    },
    {
        "id": "qwen36-35b",
        "label": "Qwen3.6-35B-A3B NVFP4 (21.1 GiB · Needs 24GB+ Single GPU)",
        "alias": "qwen3.6-35b-a3b",
        "filename": "Qwen3.6-35B-A3B-NVFP4.basalt",
        "repo": "jesdga/Qwen3.6-35B-A3B-Basalt",
        "arch": "qwen35moe",
        "size_gib": 21.1,
        "max_context": 262144,
        "default_context": 131072,
        "kv_choices": ["int8", "nvfp4", "fp16"],
        "default_kv": "int8",
        "kv_bytes_int8": 10547,
        "modes": ["single"],
        "default_gpu": ("0", None),
        "has_drafter_choice": False,
        "has_ple": False,
        "default_ple": None,
        "has_vision": True,
        "has_video": True,
        "supports_flash_engine_flags": False,
        "supports_kv_resident": False,
        "dense_vram_gib": 21.1,
        "experts_gib": 0.0,
        "experts_can_spill_ram": False,
        "ple_gib": 0.0,
        "base_ram_gib": 1.5,
        "slot_state_gib": 0.10,
        "hw_note": "WARNING: Single GPU only (21.1 GiB VRAM) — requires a 24+ GB GPU.",
    },
    {
        "id": "gemma4-31b",
        "label": "Gemma 4 31B Dense NVFP4-F8 (24.3 GiB · Needs 32GB Single GPU)",
        "alias": "gemma-4-31b",
        "filename": "Gemma-4-31B-it-NVFP4-F8.basalt",
        "repo": "jesdga/Gemma-4-Basalt",
        "arch": "gemma4",
        "size_gib": 24.3,
        "max_context": 262144,
        "default_context": 131072,
        "kv_choices": ["fp8", "fp16"],
        "default_kv": "fp8",
        "kv_bytes_int8": 12288,
        "modes": ["single"],
        "default_gpu": ("0", None),
        "has_drafter_choice": False,
        "has_ple": False,
        "default_ple": None,
        "has_vision": True,
        "has_video": False,
        "supports_flash_engine_flags": False,
        "supports_kv_resident": False,
        "dense_vram_gib": 24.3,
        "experts_gib": 0.0,
        "experts_can_spill_ram": False,
        "ple_gib": 0.0,
        "base_ram_gib": 2.0,
        "slot_state_gib": 0.10,
        "hw_note": "WARNING: Single GPU dense (24.3 GiB) — requires a 24+ GB GPU.",
    },
]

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


def _parse_semver(text: str) -> tuple[int, ...] | None:
    m = re.search(r"\bv?(\d+(?:\.\d+)+)", text or "")
    if not m:
        return None
    return tuple(int(x) for x in m.group(1).split("."))


def get_local_basalt_version() -> str:
    if not BASALT_EXE.exists():
        return "missing"
    try:
        res = subprocess.run(
            [str(BASALT_EXE), "--version"],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        out = (res.stdout or res.stderr or "").strip().splitlines()
        if out:
            return out[0].strip()
    except Exception:
        pass
    return "unknown"


def get_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
            if ip and not ip.startswith(("127.", "169.254.", "0.")):
                return ip
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith(("127.", "169.254.", "0.")):
                return ip
    except OSError:
        pass
    return "127.0.0.1"


def read_or_create_key(create: bool = False) -> str:
    if API_KEY_FILE.exists():
        first = API_KEY_FILE.read_text(encoding="utf-8", errors="ignore").splitlines()
        if first and first[0].strip():
            return first[0].strip()
    if create:
        key = "bslt_" + secrets.token_urlsafe(24)
        API_KEY_FILE.write_text(key + "\n", encoding="utf-8")
        return key
    return ""


def save_key(key: str) -> None:
    API_KEY_FILE.write_text(key.strip() + "\n", encoding="utf-8")


def find_latest_engine_log() -> Path | None:
    cache_dir = Path.home() / ".cache" / "basalt"
    if not cache_dir.exists():
        return None
    logs = sorted(cache_dir.rglob("engine.log"), key=lambda p: p.stat().st_mtime, reverse=True)
    return logs[0] if logs else None


def _slugify_model_name(filename: str) -> str:
    stem = Path(filename).stem
    stem = re.sub(r"-01$", "", stem)
    slug = re.sub(r"[^a-z0-9]+", "_", stem.lower()).strip("_")
    return slug or "model"


def auto_create_model_profiles(
    filename: str,
    hw: dict | None = None,
    port: int = 8091,
    overwrite: bool = False,
    model_path: Path | None = None,
) -> list[Path]:
    """Create 4 hardware-aware profiles (default, max_speed, max_context, optimized) for a model."""
    hw = hw or probe_hardware_memory()
    meta = find_catalog_entry(filename) or {}
    slug = _slugify_model_name(filename)
    if model_path is not None:
        try:
            in_models = os.path.normcase(os.path.abspath(str(model_path.parent))) == os.path.normcase(os.path.abspath(str(MODELS_DIR)))
        except Exception:
            in_models = False
        model_rel = f"models/{model_path.name}" if in_models else model_path.resolve().as_posix()
    else:
        model_rel = f"models/{filename}"
    alias = str(meta.get("alias") or slug.replace("_", "-"))

    gpus = hw.get("gpus") or {}
    sorted_gpus = sorted(gpus.items(), key=lambda kv: (-float(kv[1].get("total_gib", 0)), kv[0]))
    if len(sorted_gpus) >= 2:
        main_id, peer_id = str(sorted_gpus[0][0]), str(sorted_gpus[1][0])
        dual_gpu_str = f"{main_id},{peer_id}"
        single_gpu_str = main_id
        total_vram_gib = sum(float(g.get("total_gib", 0)) for g in gpus.values())
    elif len(sorted_gpus) == 1:
        single_gpu_str = str(sorted_gpus[0][0])
        dual_gpu_str = single_gpu_str
        total_vram_gib = float(sorted_gpus[0][1].get("total_gib", 0))
    else:
        single_gpu_str = "0"
        dual_gpu_str = "0"
        total_vram_gib = 16.0

    ram_gib = float(hw.get("ram_total_gib") or 32.0)
    size_gib = float(meta.get("size_gib") or 32.0)
    modes = [str(m).lower() for m in (meta.get("modes") or ["peer", "single"])]
    is_moe = float(meta.get("experts_gib") or 0) > 0 or "peer" in modes
    supports_peer = "peer" in modes and dual_gpu_str != single_gpu_str
    supports_split = "split" in modes and dual_gpu_str != single_gpu_str
    multi_mode = "peer" if supports_peer else ("split" if supports_split else None)

    kv_choices = [str(k).lower() for k in (meta.get("kv_choices") or ["int8", "fp8", "fp16"])]
    def_kv = str(meta.get("default_kv") or kv_choices[0])
    ctx_kv = "nvfp4" if "nvfp4" in kv_choices else ("fp8" if "fp8" in kv_choices else ("int8" if "int8" in kv_choices else def_kv))
    max_ctx = int(meta.get("max_context") or 131072)
    def_ctx = min(max_ctx, int(meta.get("default_context") or 131072))
    speed_ctx = min(max_ctx, 131072)
    opt_ctx = min(max_ctx, max(131072, min(262144, def_ctx)))

    has_vision = bool(meta.get("has_vision", False))
    vision_val = "dynamic" if has_vision else "off"
    has_ple = bool(meta.get("has_ple", False))
    ple_default = str(meta.get("default_ple") or "direct") if has_ple else None
    conv_cache = 2048 if ram_gib >= 64 else (1024 if ram_gib >= 32 else 0)
    ram_res_safe = 6144 if ram_gib >= 64 else 4096
    ram_res_fast = 4096 if ram_gib >= 64 else 2048
    spills_to_ram = is_moe and size_gib > (total_vram_gib - 2.0)

    def _base_model(gpu: str, mode: str | None, ctx: int, kv: str, vision: str) -> dict:
        m: dict = {
            "model": model_rel,
            "alias": alias,
            "gpu": gpu,
            "max-context": ctx,
            "kv": kv,
            "vision": vision,
        }
        if mode and gpu != single_gpu_str:
            m["gpu-mode"] = mode
        if ple_default:
            m["ple-io"] = ple_default
        return m

    specs: list[tuple[str, str, dict, dict]] = [
        (
            "default",
            f"Default ({'1 GPU' if is_moe else ('2 GPU Split' if multi_mode == 'split' else '1 GPU')} · {def_ctx // 1024}K · {def_kv.upper()})",
            _base_model(single_gpu_str if is_moe else dual_gpu_str, None if is_moe else multi_mode, def_ctx, def_kv, vision_val),
            {"vram-reserve-mib": 900, "ram-reserve-mib": ram_res_safe},
        ),
        (
            "max_speed",
            f"Max Speed ({'2 GPU ' + multi_mode.title() if multi_mode else '1 GPU'} · {speed_ctx // 1024}K · {def_kv.upper()})",
            _base_model(dual_gpu_str if multi_mode else single_gpu_str, multi_mode, speed_ctx, def_kv, vision_val),
            {"vram-reserve-mib": 700, "ram-reserve-mib": ram_res_fast},
        ),
        (
            "max_context",
            f"Max Context ({'1 GPU' if is_moe else ('2 GPU Split' if multi_mode == 'split' else '1 GPU')} · {max_ctx // 1048576 if max_ctx >= 1048576 else max_ctx // 1024}{'M' if max_ctx >= 1048576 else 'K'} · {ctx_kv.upper()})",
            _base_model(single_gpu_str if is_moe else dual_gpu_str, None if is_moe else multi_mode, max_ctx, ctx_kv, vision_val),
            {
                "vram-reserve-mib": 900,
                "ram-reserve-mib": ram_res_safe,
                **({"conversation-cache-mib": conv_cache} if conv_cache else {}),
            },
        ),
        (
            "optimized",
            f"Optimized ({'2 GPU ' + multi_mode.title() if multi_mode else '1 GPU'} · {opt_ctx // 1024}K · Balanced)",
            _base_model(dual_gpu_str if multi_mode else single_gpu_str, multi_mode, opt_ctx, def_kv, vision_val),
            {
                "vram-reserve-mib": 900,
                "ram-reserve-mib": ram_res_safe,
                **({"pool-workers": 4 if spills_to_ram else 1} if is_moe else {}),
                **({"conversation-cache-mib": conv_cache} if conv_cache else {}),
            },
        ),
    ]

    created: list[Path] = []
    for variant, label_suffix, model_cfg, engine_cfg in specs:
        out_path = APP_DIR / f"basalt_config_{slug}_{variant}.json"
        if out_path.exists() and not overwrite:
            continue
        payload = {
            "version": 2,
            "models": [model_cfg],
            "engine": engine_cfg,
            "server": {"host": "127.0.0.1", "port": port},
        }
        out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        PROFILE_LABELS.setdefault(out_path.name, f"{alias} — {label_suffix}")
        created.append(out_path)
    return created


def find_catalog_entry(model_path_str: str) -> dict | None:
    name = Path(model_path_str).name.lower()
    for item in MODEL_CATALOG:
        if item["filename"].lower() == name:
            return item
    return None


def find_installed_model_path(filename: str) -> Path | None:
    """Locate a downloaded model pack (exact or -01 split part) across models/, configured dirs, and profiles."""
    if not filename:
        return None
    base_name = Path(filename).name
    stem = Path(base_name).stem
    suffix = Path(base_name).suffix or ".basalt"

    candidate_names: list[str] = [base_name]
    if stem.lower().endswith("-01"):
        candidate_names.append(f"{stem[:-3]}{suffix}")
    else:
        candidate_names.append(f"{stem}-01{suffix}")
    candidate_names_lower = [c.lower() for c in candidate_names]

    candidate_dirs: list[Path] = []
    seen_dirs: set[str] = set()

    def _add_dir(d: Path) -> None:
        try:
            key = os.path.normcase(os.path.abspath(str(d)))
        except Exception:
            key = str(d).lower()
        if key not in seen_dirs:
            seen_dirs.add(key)
            candidate_dirs.append(d)

    _add_dir(MODELS_DIR)
    try:
        _add_dir(get_weights_dir())
    except Exception:
        pass
    try:
        _add_dir(get_engram_dir())
    except Exception:
        pass

    for cfg_path in sorted(APP_DIR.glob("basalt_config*.json")):
        if cfg_path.name.lower().endswith(".totals.json"):
            continue
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            for m in (data.get("models") or []):
                if not isinstance(m, dict):
                    continue
                m_str = str(m.get("model") or "").strip()
                if not m_str:
                    continue
                mp = Path(m_str)
                if not mp.is_absolute():
                    mp = APP_DIR / mp
                _add_dir(mp.parent)
        except Exception:
            continue

    existing_dirs: list[tuple[Path, dict[str, Path]]] = []
    for d in candidate_dirs:
        if not d.exists() or not d.is_dir():
            continue
        try:
            file_map = {entry.name.lower(): entry for entry in d.iterdir() if entry.is_file() or entry.is_symlink()}
        except Exception:
            continue
        existing_dirs.append((d, file_map))

    # Prefer exact match in MODELS_DIR first, then other directories / split -01 variants
    models_key = os.path.normcase(os.path.abspath(str(MODELS_DIR)))
    for d, file_map in existing_dirs:
        if os.path.normcase(os.path.abspath(str(d))) == models_key:
            hit = file_map.get(candidate_names_lower[0])
            if hit is not None:
                return hit

    for cname_low in candidate_names_lower:
        for _d, file_map in existing_dirs:
            hit = file_map.get(cname_low)
            if hit is not None:
                return hit
    return None


def _norm_model_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def _extract_hf_repo(pack_url: str | None) -> str:
    if not pack_url:
        return ""
    m = re.search(r"huggingface\.co/([^/\s]+/[^/\s?#]+)", str(pack_url))
    return m.group(1).rstrip("/") if m else ""


def _build_remote_catalog_entry(remote: dict, repo: str, filename: str, size_gib: float) -> dict:
    """Convert a docs/models/models.json record + HF file metadata into a MODEL_CATALOG entry."""
    rid = str(remote.get("id") or Path(filename).stem)
    name = str(remote.get("name") or rid)
    mtype = str(remote.get("type") or "dense").lower()
    is_moe = mtype == "moe"
    inputs = [str(x).lower() for x in (remote.get("input") or ["text"])]
    rec = remote.get("recommend") or {}
    rec_kv = [str(k).lower() for k in (rec.get("kv") or ["fp8", "int8"])]
    default_kv = rec_kv[0] if rec_kv else "fp8"
    kv_choices = list(dict.fromkeys(rec_kv + ["fp8", "int8", "fp16"]))
    max_ctx = int(remote.get("maxContext") or 131072)
    def_ctx = min(max_ctx, int(rec.get("context") or 131072))
    max_gpus = int(remote.get("maxGpus") or 1)
    experts_in_ram = bool(remote.get("expertsInRam", is_moe))

    if max_gpus >= 2:
        modes = ["peer", "single"] if is_moe else ["split", "single"]
        if is_moe and "mistral" in rid.lower():
            modes.append("tensor")
        default_gpu = ("0,1", "peer") if is_moe else ("0,1", "split")
    else:
        modes = ["single"]
        default_gpu = ("0", "single")

    dense_est = round(size_gib * (0.18 if is_moe else 0.95), 1)
    experts_est = round(max(0.0, size_gib - dense_est), 1) if is_moe else 0.0
    alias = re.sub(r"[^a-z0-9.\-]+", "-", rid.lower()).strip("-")
    tag = "MoE" if is_moe else "Dense"
    ctx_lbl = f"{max_ctx // 1048576}M" if max_ctx >= 1048576 else f"{max_ctx // 1024}K"

    return {
        "id": f"remote-{alias}",
        "label": f"{name} ({size_gib:.1f} GiB · {tag} {ctx_lbl} · Auto-synced)",
        "alias": alias,
        "filename": filename,
        "repo": repo,
        "arch": alias.replace("-", "_"),
        "size_gib": round(size_gib, 2),
        "max_context": max_ctx,
        "default_context": def_ctx,
        "kv_choices": kv_choices,
        "default_kv": default_kv,
        "kv_bytes_int8": 11896,
        "modes": modes,
        "default_gpu": default_gpu,
        "has_drafter_choice": False,
        "has_ple": False,
        "default_ple": "direct",
        "has_vision": "image" in inputs,
        "has_video": "video" in inputs,
        "supports_flash_engine_flags": is_moe,
        "supports_kv_resident": not is_moe,
        "dense_vram_gib": dense_est,
        "experts_gib": experts_est,
        "experts_can_spill_ram": experts_in_ram,
        "ple_gib": 0.0,
        "base_ram_gib": 2.0 if is_moe else 1.5,
        "slot_state_gib": 0.08,
        "hw_note": f"Auto-synced from Basalt models.json · {tag}, up to {ctx_lbl} ctx, {'+'.join(inputs)}.",
        "remote_synced": True,
    }


def merge_remote_catalog_entries(entries: list[dict]) -> list[str]:
    """Append remote catalog entries that aren't already in MODEL_CATALOG. Returns added labels."""
    existing_files = {str(m.get("filename", "")).lower() for m in MODEL_CATALOG if m.get("filename")}
    existing_repos = {
        str(m.get("repo", "")).lower() for m in MODEL_CATALOG if m.get("repo")
    } | {
        str(m.get("source_repo", "")).lower() for m in MODEL_CATALOG if m.get("source_repo")
    }
    existing_keys = {_norm_model_key(m.get("id", "")) for m in MODEL_CATALOG} | {
        _norm_model_key(m.get("alias", "")) for m in MODEL_CATALOG
    }
    added: list[str] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        fname = str(entry.get("filename", "")).strip()
        repo = str(entry.get("repo", "")).strip()
        ekey = _norm_model_key(entry.get("alias", "") or entry.get("id", ""))
        if not fname or not repo:
            continue
        if fname.lower() in existing_files or repo.lower() in existing_repos or (ekey and ekey in existing_keys):
            continue
        MODEL_CATALOG.append(entry)
        existing_files.add(fname.lower())
        existing_repos.add(repo.lower())
        if ekey:
            existing_keys.add(ekey)
        added.append(f"{entry.get('alias', fname)} ({entry.get('size_gib', '?')} GiB)")
    return added


def load_cached_model_catalog() -> tuple[list[str], str]:
    """Load previously auto-synced catalog entries from disk cache."""
    if not MODEL_CATALOG_CACHE_FILE.exists():
        return [], ""
    try:
        data = json.loads(MODEL_CATALOG_CACHE_FILE.read_text(encoding="utf-8"))
        entries = data.get("remote_models", [])
        updated_at = str(data.get("updated_at", ""))
        added = merge_remote_catalog_entries(entries) if isinstance(entries, list) else []
        return added, updated_at
    except Exception:
        return [], ""


def sync_model_catalog_from_github(timeout: int = 12) -> tuple[list[str], int, str]:
    """Fetch Basalt's docs/models/models.json and discover new HF .basalt packs."""
    req = urllib.request.Request(MODELS_JSON_URL, headers={"User-Agent": "BasaltManager"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))

    remote_list = payload.get("models", []) if isinstance(payload, dict) else []
    known_repos = {
        str(m.get("repo", "")).lower() for m in MODEL_CATALOG if m.get("repo")
    } | {
        str(m.get("source_repo", "")).lower() for m in MODEL_CATALOG if m.get("source_repo")
    }
    known_keys = {_norm_model_key(m.get("id", "")) for m in MODEL_CATALOG} | {
        _norm_model_key(m.get("alias", "")) for m in MODEL_CATALOG
    }

    # Preserve previously cached remote entries so temporary HF hiccups don't drop them
    cached_entries: list[dict] = []
    if MODEL_CATALOG_CACHE_FILE.exists():
        try:
            old = json.loads(MODEL_CATALOG_CACHE_FILE.read_text(encoding="utf-8"))
            if isinstance(old.get("remote_models"), list):
                cached_entries = [e for e in old["remote_models"] if isinstance(e, dict)]
        except Exception:
            cached_entries = []

    new_entries: list[dict] = []
    for remote in remote_list:
        if not isinstance(remote, dict):
            continue
        repo = _extract_hf_repo(remote.get("pack"))
        if not repo:
            continue
        rkey = _norm_model_key(str(remote.get("id", "")))
        if repo.lower() in known_repos:
            continue
        # Avoid duplicating families already covered by a newer built-in entry (e.g. DeepSeek-V4.1-Flash-1214)
        if rkey and any(rkey in k or k in rkey for k in known_keys if len(k) >= 6):
            continue
        try:
            hf_req = urllib.request.Request(
                f"https://huggingface.co/api/models/{repo}?blobs=true",
                headers={"User-Agent": "BasaltManager"},
            )
            with urllib.request.urlopen(hf_req, timeout=timeout) as hf_resp:
                hf_data = json.loads(hf_resp.read().decode("utf-8"))
            basalt_files = [
                (str(s["rfilename"]), float(s.get("size") or 0) / (1024 ** 3))
                for s in (hf_data.get("siblings") or [])
                if str(s.get("rfilename", "")).lower().endswith(".basalt")
                and not re.search(r"-0[2-9]\.basalt$", str(s.get("rfilename", "")).lower())
            ]
            if not basalt_files:
                continue
            # Prefer a single pack over -01 split parts if both exist
            basalt_files.sort(key=lambda pair: (bool(re.search(r"-01\.basalt$", pair[0].lower())), pair[0]))
            fname, sz_gib = basalt_files[0]
            new_entries.append(_build_remote_catalog_entry(remote, repo, fname, sz_gib))
        except Exception:
            continue

    merged_cache: list[dict] = []
    seen_files: set[str] = set()
    for e in cached_entries + new_entries:
        fl = str(e.get("filename", "")).lower()
        if fl and fl not in seen_files:
            seen_files.add(fl)
            merged_cache.append(e)

    stamp = time.strftime("%Y-%m-%d %H:%M")
    try:
        MODEL_CATALOG_CACHE_FILE.write_text(
            json.dumps({"updated_at": stamp, "remote_models": merged_cache}, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass

    added = merge_remote_catalog_entries(new_entries)
    return added, len(remote_list), stamp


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
            creationflags=subprocess.CREATE_NO_WINDOW,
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
    if not gpus:
        gpus = {
            0: {"name": "GPU 0", "total_gib": 16.0, "free_gib": 15.5},
            1: {"name": "GPU 1", "total_gib": 12.0, "free_gib": 11.0},
        }

    _ram_used_gib, ram_total_gib, ram_avail_gib = probe_system_ram_gib()

    disk_free_gib = 0.0
    try:
        disk_free_gib = shutil.disk_usage(APP_DIR).free / (1024 ** 3)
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
        p = APP_DIR / model_rel if model_rel else None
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

    gpus = hw["gpus"]
    main_id = gpu_ids[0]
    main_gpu = gpus.get(main_id, {"name": f"GPU {main_id}", "total_gib": 12.0})
    main_total = float(main_gpu["total_gib"])
    # Display GPU overhead note (~0.7 GiB typical DWM/Windows when idle)
    main_usable = max(0.5, main_total - vram_res_gib)

    errors: list[str] = []
    warnings: list[str] = []

    if mode and mode not in meta.get("modes", ["peer", "split", "single"]):
        errors.append(f"Unsupported mode: {meta['alias']} does not support gpu-mode '{mode}'.")
    if ctx > meta.get("max_context", 1048576):
        warnings.append(f"Context {ctx:,} exceeds native {meta['max_context']:,} for {meta['alias']}.")

    vram_used_gib = 0.0
    vram_usable_gib = main_usable
    ram_spilled_experts_gib = 0.0
    vram_expert_pct = 100.0

    if mode is None:
        # Single GPU
        fixed_vram = dense_gib + kv_vram_gib + slot_vram_gib + (0.0 if can_spill else experts_gib)
        if fixed_vram > main_usable:
            errors.append(
                f"VRAM OVERFLOW on GPU {main_id} ({main_gpu['name']}): needs {fixed_vram:.1f} GiB, only {main_usable:.1f} GiB usable (after {vram_res_gib:.1f} GiB reserve)."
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
            pg = gpus.get(pid, {"name": f"GPU {pid}", "total_gib": 16.0})
            peer_usable_total += max(0.0, float(pg["total_gib"]) - peer_res_gib - 0.35)
        vram_usable_gib = main_usable + peer_usable_total

        if main_fixed > main_usable:
            errors.append(
                f"MAIN GPU OVERFLOW on GPU {main_id} ({main_gpu['name']}): dense+KV+slots need {main_fixed:.1f} GiB, only {main_usable:.1f} GiB usable. Enable RAM KV Streaming or lower context/KV."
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
            gg = gpus.get(gid, {"name": f"GPU {gid}", "total_gib": 12.0})
            total_usable += max(0.5, float(gg["total_gib"]) - vram_res_gib)
        vram_usable_gib = total_usable
        fixed_vram = dense_gib + kv_vram_gib + slot_vram_gib + (0.0 if can_spill else experts_gib)
        if fixed_vram > total_usable:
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
    if model_rel and not (APP_DIR / model_rel).exists():
        need_disk = float(meta.get("size_gib", 0.0))
        free_disk = float(hw.get("disk_free_gib", 0.0))
        if need_disk > 0 and free_disk > 0 and need_disk > free_disk - 5.0:
            warnings.append(
                f"Low disk on {APP_DIR.drive}: {free_disk:.1f} GiB free, pack needs {need_disk:.1f} GiB to download."
            )

    status = "error" if errors else ("warn" if warnings else "ok")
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


def friendly_profile_label(path: Path) -> str:
    if path.name in PROFILE_LABELS:
        return PROFILE_LABELS[path.name]
    stem = path.stem
    if stem.startswith("basalt_config_"):
        pretty = stem[len("basalt_config_"):].replace("_", " ").replace("-", " ").title()
        return f"Custom — {pretty}"
    return path.name


def validate_basalt_config_dict(data: dict) -> tuple[bool, str]:
    """Validate config dict using Basalt's own serve.config parser."""
    tmp_path: Path | None = None
    try:
        if str(APP_DIR) not in sys.path:
            sys.path.insert(0, str(APP_DIR))
        import serve.config as cfg  # type: ignore

        with tempfile.NamedTemporaryFile(
            mode="w",
            suffix=".json",
            prefix="_basalt_validate_",
            dir=str(APP_DIR),
            delete=False,
            encoding="utf-8",
        ) as tf:
            json.dump(data, tf, indent=2)
            tmp_path = Path(tf.name)
        ap = cfg.build_parser()
        cfg.load_config_file(str(tmp_path), ap)
        return True, ""
    except BaseException as exc:
        return False, str(exc)
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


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


def _profile_speed_fingerprint(cfg_data: dict) -> str:
    """Deterministic fingerprint of config fields that impact measured generation speed."""
    m = (cfg_data.get("models") or [{}])[0]
    e = cfg_data.get("engine") or {}
    key_obj = {
        "model": str(m.get("model") or ""),
        "gpu": str(m.get("gpu") or "0"),
        "gpu-mode": str(m.get("gpu-mode") or ""),
        "max-context": int(m.get("max-context", e.get("max-context", 8192)) or 8192),
        "kv": str(m.get("kv", e.get("kv", "int8")) or "int8"),
        "drafter": str(m.get("drafter") or ""),
        "spec": m.get("spec"),
        "max-running": int(m.get("max-running", 1) or 1),
        "route-prior": e.get("route-prior"),
        "route-tail-skip": e.get("route-tail-skip"),
        "resident-budget-gib": e.get("resident-budget-gib"),
        "ram-reserve-mib": e.get("ram-reserve-mib"),
        "vram-reserve-mib": e.get("vram-reserve-mib"),
        "peer-reserve-mib": e.get("peer-reserve-mib"),
        "kv-resident": m.get("kv-resident", e.get("kv-resident")),
        "ple-io": m.get("ple-io", e.get("ple-io")),
        "resident-experts": e.get("resident-experts"),
    }
    return json.dumps(key_obj, sort_keys=True, separators=(",", ":"))


def load_speed_calibrations() -> dict:
    """Load saved per-profile real-world speed measurements from speed_calibration.json."""
    if not SPEED_CALIBRATION_FILE.exists():
        return {}
    try:
        raw = json.loads(SPEED_CALIBRATION_FILE.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def save_speed_calibration(
    cfg_name: str,
    cfg_data: dict,
    tg_tps: float,
    pp_tps: float | None = None,
    ttft_s: float | None = None,
    model_id: str = "",
) -> dict:
    """Persist measured decode/prefill speed for cfg_name keyed by its config fingerprint."""
    cal = load_speed_calibrations()
    entry = {
        "fingerprint": _profile_speed_fingerprint(cfg_data),
        "tg_tps": round(float(tg_tps), 1),
        "pp_tps": round(float(pp_tps), 1) if (pp_tps is not None and pp_tps > 0) else None,
        "ttft_s": round(float(ttft_s), 2) if (ttft_s is not None and ttft_s >= 0) else None,
        "model_id": str(model_id or ""),
        "measured_at": time.strftime("%Y-%m-%d %H:%M"),
    }
    cal[cfg_name] = entry
    try:
        SPEED_CALIBRATION_FILE.write_text(json.dumps(cal, indent=2) + "\n", encoding="utf-8")
    except Exception:
        pass
    return entry


def _metrics_req_key(entry: dict) -> tuple | None:
    """Return a hashable identity tuple for a /metrics request row, or None if missing."""
    if not isinstance(entry, dict):
        return None
    rid = entry.get("id")
    ts = entry.get("time") if entry.get("time") is not None else entry.get("ts")
    path = entry.get("path")
    if rid is None and ts is None and path is None:
        return None
    return (rid, ts, path)


def _select_new_metrics_entry(
    reqs_after: list,
    before_keys: set,
    before_ok: bool,
    expected_path: str = "/v1/chat/completions",
) -> dict | None:
    """Return the newest /metrics entry only if it is genuinely new, matches expected_path, and succeeded."""
    if not before_ok or not reqs_after:
        return None
    top = reqs_after[0]
    if not isinstance(top, dict):
        return None
    key = _metrics_req_key(top)
    if key is None or key in before_keys:
        return None
    path = top.get("path")
    if path is not None and str(path) != expected_path:
        return None
    finish = str(top.get("finish") or "").lower()
    if finish in ("error", "cancelled", "canceled", "timeout"):
        return None
    return top


def _extract_metrics_speeds(entry: dict) -> tuple[float | None, float | None]:
    """Extract (decode_tok_s, prompt_tok_s) from a Basalt /metrics request entry."""
    eng_tg: float | None = None
    raw_tg = entry.get("decode_tok_s")
    if isinstance(raw_tg, (int, float)) and raw_tg > 0:
        eng_tg = float(raw_tg)

    eng_pp: float | None = None
    raw_pp = entry.get("prompt_tok_s")
    if isinstance(raw_pp, (int, float)) and raw_pp > 0:
        eng_pp = float(raw_pp)
    else:
        p_tok = entry.get("prompt_tokens")
        p_ms = entry.get("prompt_ms")
        if isinstance(p_tok, (int, float)) and p_tok > 0 and isinstance(p_ms, (int, float)) and p_ms > 0:
            eng_pp = float(p_tok) / (float(p_ms) / 1000.0)
    return eng_tg, eng_pp


def _parse_quick_test_sse(raw_lines, t_start: float, now_fn=time.perf_counter) -> dict:
    """Parse OpenAI-compatible SSE chat completion stream, rejecting errors or empty/incomplete streams."""
    event_type = ""
    saw_done = False
    finish_reason: str | None = None
    t_first: float | None = None
    out_chunks = 0
    out_chars = 0
    usage_comp_tokens: int | None = None
    timings_decode: float | None = None
    timings_prompt: float | None = None

    for raw_line in raw_lines:
        line = raw_line.decode("utf-8", errors="replace").strip() if isinstance(raw_line, (bytes, bytearray)) else str(raw_line).strip()
        if not line:
            event_type = ""
            continue
        if line.startswith("event:"):
            event_type = line[6:].strip()
            continue
        if not line.startswith("data:"):
            continue
        data_str = line[5:].strip()
        if data_str == "[DONE]":
            saw_done = True
            break
        try:
            chunk = json.loads(data_str)
        except Exception:
            if event_type.lower() == "error":
                raise RuntimeError(f"Stream error: {data_str[:300]}")
            continue
        if not isinstance(chunk, dict):
            continue
        err_obj = chunk.get("error")
        if event_type.lower() == "error" or err_obj:
            if isinstance(err_obj, dict):
                msg = str(err_obj.get("message") or json.dumps(err_obj))
            elif err_obj is not None:
                msg = str(err_obj)
            else:
                msg = json.dumps(chunk)
            raise RuntimeError(f"Stream error: {msg[:300]}")
        usage = chunk.get("usage")
        if isinstance(usage, dict) and isinstance(usage.get("completion_tokens"), (int, float)):
            usage_comp_tokens = int(usage["completion_tokens"])
        timings = chunk.get("timings")
        if isinstance(timings, dict):
            if isinstance(timings.get("predicted_per_second"), (int, float)):
                timings_decode = float(timings["predicted_per_second"])
            if isinstance(timings.get("prompt_per_second"), (int, float)):
                timings_prompt = float(timings["prompt_per_second"])
        choices = chunk.get("choices") or []
        if choices and isinstance(choices[0], dict):
            fr = choices[0].get("finish_reason")
            if fr is not None:
                finish_reason = str(fr)
                if finish_reason.lower() == "error":
                    raise RuntimeError("Generation finished with error.")
            delta = choices[0].get("delta") or {}
            if isinstance(delta, dict):
                txt = str(delta.get("content") or "") + str(delta.get("reasoning_content") or "")
                if txt:
                    if t_first is None:
                        t_first = now_fn()
                    out_chunks += 1
                    out_chars += len(txt)

    t_end = now_fn()
    has_output = (out_chunks > 0) or (usage_comp_tokens is not None and usage_comp_tokens > 0)
    if not has_output:
        raise RuntimeError("Quick Test received no generated output tokens.")
    if not saw_done and (finish_reason or "").lower() not in ("stop", "length"):
        raise RuntimeError("Quick Test stream ended before completion.")

    total_s = max(0.01, t_end - t_start)
    ttft_s = max(0.0, t_first - t_start) if t_first is not None else total_s
    decode_s = max(0.01, t_end - t_first) if t_first is not None else total_s
    est_tokens = usage_comp_tokens if (usage_comp_tokens and usage_comp_tokens > 0) else max(out_chunks, out_chars // 4)
    tg_tps = timings_decode if (timings_decode and timings_decode > 0) else (est_tokens / decode_s)
    return {
        "ttft_s": ttft_s,
        "tg_tps": tg_tps,
        "pp_tps": timings_prompt,
        "out_chunks": out_chunks,
        "est_tokens": est_tokens,
    }


def estimate_profile_speed(
    cfg_data: dict,
    hw: dict,
    mem: dict | None = None,
    cfg_name: str | None = None,
) -> dict:
    """Return measured speed (if calibrated for this exact profile) or estimated solo decode tok/s."""
    mem = mem or estimate_profile_memory(cfg_data, hw)
    if mem.get("status") == "error":
        return {
            "low_tps": 0.0,
            "high_tps": 0.0,
            "agg_tps": 0.0,
            "calibrated": False,
            "headline": "⚡ Est. N/A (does not fit memory)",
        }

    if cfg_name:
        cal_entry = load_speed_calibrations().get(cfg_name)
        if isinstance(cal_entry, dict):
            fp = _profile_speed_fingerprint(cfg_data)
            tg = float(cal_entry.get("tg_tps") or 0.0)
            if cal_entry.get("fingerprint") == fp and tg > 0:
                pp = cal_entry.get("pp_tps")
                pp_part = f" (pp {float(pp):.0f} t/s)" if isinstance(pp, (int, float)) and pp > 0 else ""
                return {
                    "low_tps": round(tg, 1),
                    "high_tps": round(tg, 1),
                    "agg_tps": round(tg, 1),
                    "calibrated": True,
                    "measured_at": str(cal_entry.get("measured_at") or ""),
                    "headline": f"✓ Measured {tg:.1f} tok/s{pp_part}",
                }

    m = (cfg_data.get("models") or [{}])[0]
    e = cfg_data.get("engine") or {}
    model_str = str(m.get("model") or "").lower()
    alias = str(m.get("alias") or "").lower()
    meta = find_catalog_entry(model_str) or {}
    name_key = f"{alias} {Path(model_str).name.lower()} {meta.get('id', '').lower()}"

    gpu_str = str(m.get("gpu", "0")).strip()
    n_gpus = len([g for g in gpu_str.split(",") if g.strip()])
    mode = str(m.get("gpu-mode", "peer" if n_gpus > 1 else "single")).lower()
    kv = str(m.get("kv", "int8")).lower()
    ctx = int(m.get("max-context", 131072) or 131072)
    slots = int(m.get("max-running", 1) or 1)
    drafter = str(m.get("drafter", "") or "").lower()
    spec = m.get("spec")
    spec_off = (spec is not None and int(spec) == 0) or drafter == "off"
    route_prior = float(e.get("route-prior", 0) or 0)
    tail_skip = int(e.get("route-tail-skip", 0) or 0)
    size_gib = float(meta.get("size_gib") or 32.0)
    vram_pct = float(mem.get("vram_expert_pct", 100.0))

    # Anchored to measured dual-GPU / DDR4-3200 workstation runs
    if "deepseek" in name_key:
        if n_gpus >= 2 and mode == "peer":
            low, high = (17.0, 22.0) if (route_prior > 0 or tail_skip > 0) else (13.0, 17.0)
        else:
            low, high = (11.0, 16.0)
        if model_str.startswith("models/"):
            # SATA SSD cold reads slow down DeepSeek noticeably vs NVMe
            low, high = max(2.0, low * 0.25), max(5.0, high * 0.35)
    elif "qwen4" in name_key and "35b" in name_key:
        if "mxfp8" in name_key:
            low, high = (90.0, 130.0) if n_gpus >= 2 else (55.0, 80.0)
        elif n_gpus >= 2 and mode == "peer":
            low, high = (210.0, 275.0)
        elif n_gpus >= 2 and mode == "split":
            low, high = (145.0, 195.0)
        else:
            low, high = (120.0, 165.0)
        if drafter == "dflash2":
            low *= 1.08
            high *= 1.12
    elif "mistral" in name_key and "nano" in name_key:
        # Single-GPU + DDR4 reference anchor (conv/prose vs structured code)
        if n_gpus >= 2 and mode == "peer":
            low, high = (50.0, 110.0)
        else:
            low, high = (55.0, 130.0)
    elif "muse" in name_key and "glimmer" in name_key:
        if n_gpus >= 2:
            low, high = (110.0, 175.0) if not spec_off else (65.0, 90.0)
        else:
            low, high = (80.0, 125.0) if not spec_off else (45.0, 65.0)
    elif "inkling" in name_key:
        low, high = (140.0, 210.0) if n_gpus >= 2 else (95.0, 145.0)
    elif "qwen3.8-27b" in name_key or "qwen38_27b" in name_key:
        low, high = (55.0, 85.0) if n_gpus >= 2 else (35.0, 55.0)
    elif "gemma" in name_key and "12b" in name_key:
        low, high = (95.0, 140.0)
    elif "gemma" in name_key and "26b" in name_key:
        low, high = (75.0, 115.0) if n_gpus >= 2 else (55.0, 85.0)
    else:
        # Generic bandwidth heuristic for any newly auto-synced model
        eff_bw = 448.0 if n_gpus <= 1 else (560.0 if mode == "split" else 620.0)
        vram_frac = max(0.05, min(1.0, vram_pct / 100.0))
        if float(meta.get("experts_gib") or 0) > 0:
            active_gb = max(3.5, size_gib * 0.14)
            blended_bw = vram_frac * eff_bw + (1.0 - vram_frac) * 42.0
            base = (blended_bw / active_gb) * 0.7
        else:
            base = (eff_bw / max(6.0, size_gib)) * 0.85
        low, high = base * 0.85, base * 1.2

    # Modifiers for drafting, KV precision, long context, and parallel slots
    if spec_off and "muse" not in name_key:
        low *= 0.62
        high *= 0.62
    if kv == "fp16":
        low *= 0.90
        high *= 0.90
    elif kv == "nvfp4":
        low *= 0.96
        high *= 0.96
    if ctx >= 1048576:
        low *= 0.90
        high *= 0.92
    elif ctx >= 524288:
        low *= 0.95
        high *= 0.96

    agg = ((low + high) / 2.0) * (1.0 if slots <= 1 else min(2.6, 1.0 + 0.35 * (slots - 1)))
    if slots > 1:
        headline = f"⚡ Est. ~{low:.0f}–{high:.0f} tok/s solo  (~{agg:.0f} tok/s @ {slots} slots)"
    else:
        headline = f"⚡ Est. ~{low:.0f}–{high:.0f} tok/s"
    return {
        "low_tps": round(low, 1),
        "high_tps": round(high, 1),
        "agg_tps": round(agg, 1),
        "calibrated": False,
        "headline": headline,
    }


if sys.platform == "win32":
    from ctypes import wintypes

    class _GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class _NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256),
            ("uVersion", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD),
            ("guidItem", _GUID),
            ("hBalloonIcon", wintypes.HICON),
        ]

    _WNDPROC = ctypes.WINFUNCTYPE(
        ctypes.c_ssize_t,
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    )

    class _WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT),
            ("lpfnWndProc", _WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]


class Win32TrayIcon:
    """Pure-stdlib Windows system tray icon via ctypes (zero third-party dependencies)."""

    _WM_NULL = 0x0000
    _WM_DESTROY = 0x0002
    _WM_CLOSE = 0x0010
    _WM_USER = 0x0400
    _WM_TRAY = _WM_USER + 20
    _WM_LBUTTONDBLCLK = 0x0203
    _WM_RBUTTONUP = 0x0205
    _NIM_ADD = 0x00000000
    _NIM_MODIFY = 0x00000001
    _NIM_DELETE = 0x00000002
    _NIF_MESSAGE = 0x00000001
    _NIF_ICON = 0x00000002
    _NIF_TIP = 0x00000004
    _MF_STRING = 0x00000000
    _MF_SEPARATOR = 0x00000800
    _TPM_RIGHTBUTTON = 0x0002
    _TPM_NONOTIFY = 0x0080
    _TPM_RETURNCMD = 0x0100
    _IDI_APPLICATION = 32512

    _ID_SHOW = 1001
    _ID_START = 1002
    _ID_STOP = 1003
    _ID_RESTART = 1004
    _ID_SLEEP_WAKE = 1005
    _ID_WEBUI = 1006
    _ID_QUIT = 1007

    def __init__(
        self,
        tooltip: str,
        dispatch_cb,
        on_show,
        on_start,
        on_stop,
        on_restart,
        on_sleep_wake,
        on_webui,
        on_quit,
        is_asleep_cb,
    ) -> None:
        self._tooltip = tooltip[:127]
        self._dispatch_cb = dispatch_cb
        self._on_show = on_show
        self._on_start = on_start
        self._on_stop = on_stop
        self._on_restart = on_restart
        self._on_sleep_wake = on_sleep_wake
        self._on_webui = on_webui
        self._on_quit = on_quit
        self._is_asleep_cb = is_asleep_cb

        self._thread: threading.Thread | None = None
        self._hwnd = None
        self._hicon = None
        self._running = False
        self._ready = threading.Event()
        self._wndproc_ref = None
        self._lock = threading.Lock()
        self._class_name = f"BasaltManagerTray_{id(self)}"
        self._added = False

        if sys.platform == "win32":
            self._user32 = ctypes.windll.user32
            self._shell32 = ctypes.windll.shell32
            self._kernel32 = ctypes.windll.kernel32
            self._configure_api()

    def _configure_api(self) -> None:
        u = self._user32
        s = self._shell32
        k = self._kernel32

        k.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        k.GetModuleHandleW.restype = wintypes.HMODULE

        u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.DefWindowProcW.restype = ctypes.c_ssize_t

        u.RegisterClassW.argtypes = [ctypes.POINTER(_WNDCLASSW)]
        u.RegisterClassW.restype = wintypes.ATOM

        u.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
        u.UnregisterClassW.restype = wintypes.BOOL

        u.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]
        u.CreateWindowExW.restype = wintypes.HWND

        u.DestroyWindow.argtypes = [wintypes.HWND]
        u.DestroyWindow.restype = wintypes.BOOL

        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.PostMessageW.restype = wintypes.BOOL

        u.PostQuitMessage.argtypes = [ctypes.c_int]
        u.PostQuitMessage.restype = None

        u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        u.GetMessageW.restype = wintypes.BOOL

        u.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.TranslateMessage.restype = wintypes.BOOL

        u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.DispatchMessageW.restype = ctypes.c_ssize_t

        u.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
        u.LoadIconW.restype = wintypes.HICON

        u.CreatePopupMenu.argtypes = []
        u.CreatePopupMenu.restype = wintypes.HMENU

        u.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
        u.AppendMenuW.restype = wintypes.BOOL

        u.TrackPopupMenu.argtypes = [
            wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, wintypes.HWND, ctypes.c_void_p,
        ]
        u.TrackPopupMenu.restype = wintypes.UINT

        u.DestroyMenu.argtypes = [wintypes.HMENU]
        u.DestroyMenu.restype = wintypes.BOOL

        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        u.SetForegroundWindow.restype = wintypes.BOOL

        u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        u.GetCursorPos.restype = wintypes.BOOL

        s.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
        s.Shell_NotifyIconW.restype = wintypes.BOOL

        s.ExtractIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT]
        s.ExtractIconW.restype = wintypes.HICON

    def _make_nid(self, hwnd, hicon, tip: str) -> "_NOTIFYICONDATAW":
        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = self._NIF_MESSAGE | self._NIF_ICON | self._NIF_TIP
        nid.uCallbackMessage = self._WM_TRAY
        nid.hIcon = hicon
        nid.szTip = (tip or APP_NAME)[:127]
        return nid

    def start(self) -> bool:
        if sys.platform != "win32":
            return False
        with self._lock:
            if self._running:
                return True
            self._running = True
            self._ready.clear()
            self._thread = threading.Thread(target=self._run_loop, name="BasaltTray", daemon=True)
            self._thread.start()
        self._ready.wait(timeout=3.0)
        return self._added

    def update_tooltip(self, text: str) -> None:
        self._tooltip = (text or APP_NAME)[:127]
        if sys.platform != "win32" or not self._running or not self._hwnd or not self._added:
            return
        try:
            nid = _NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
            nid.hWnd = self._hwnd
            nid.uID = 1
            nid.uFlags = self._NIF_TIP
            nid.szTip = self._tooltip
            self._shell32.Shell_NotifyIconW(self._NIM_MODIFY, ctypes.byref(nid))
        except Exception:
            pass

    def stop(self) -> None:
        if sys.platform != "win32":
            return
        with self._lock:
            if not self._running:
                return
            self._running = False
            hwnd = self._hwnd
            hicon = self._hicon
        if hwnd:
            try:
                if self._added:
                    nid = self._make_nid(hwnd, hicon, "")
                    self._shell32.Shell_NotifyIconW(self._NIM_DELETE, ctypes.byref(nid))
                    self._added = False
            except Exception:
                pass
            try:
                self._user32.PostMessageW(hwnd, self._WM_CLOSE, 0, 0)
            except Exception:
                pass
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=1.5)
        self._hwnd = None

    def _show_context_menu(self, hwnd) -> None:
        menu = self._user32.CreatePopupMenu()
        if not menu:
            return
        try:
            asleep = False
            try:
                asleep = bool(self._is_asleep_cb())
            except Exception:
                asleep = False
            self._user32.AppendMenuW(menu, self._MF_STRING, self._ID_SHOW, "Show Basalt Manager")
            self._user32.AppendMenuW(menu, self._MF_SEPARATOR, 0, None)
            self._user32.AppendMenuW(menu, self._MF_STRING, self._ID_START, "Start Server")
            self._user32.AppendMenuW(menu, self._MF_STRING, self._ID_STOP, "Stop Server")
            self._user32.AppendMenuW(menu, self._MF_STRING, self._ID_RESTART, "Restart Server")
            self._user32.AppendMenuW(
                menu,
                self._MF_STRING,
                self._ID_SLEEP_WAKE,
                "Wake Model" if asleep else "Sleep Model",
            )
            self._user32.AppendMenuW(menu, self._MF_STRING, self._ID_WEBUI, "Open Web UI")
            self._user32.AppendMenuW(menu, self._MF_SEPARATOR, 0, None)
            self._user32.AppendMenuW(menu, self._MF_STRING, self._ID_QUIT, "Quit Basalt Manager")

            pt = wintypes.POINT()
            self._user32.GetCursorPos(ctypes.byref(pt))
            self._user32.SetForegroundWindow(hwnd)
            cmd_id = self._user32.TrackPopupMenu(
                menu,
                self._TPM_RIGHTBUTTON | self._TPM_NONOTIFY | self._TPM_RETURNCMD,
                pt.x,
                pt.y,
                0,
                hwnd,
                None,
            )
            self._user32.PostMessageW(hwnd, self._WM_NULL, 0, 0)
            actions = {
                self._ID_SHOW: self._on_show,
                self._ID_START: self._on_start,
                self._ID_STOP: self._on_stop,
                self._ID_RESTART: self._on_restart,
                self._ID_SLEEP_WAKE: self._on_sleep_wake,
                self._ID_WEBUI: self._on_webui,
                self._ID_QUIT: self._on_quit,
            }
            cb = actions.get(int(cmd_id))
            if cb is not None:
                self._dispatch_cb(cb)
        finally:
            self._user32.DestroyMenu(menu)

    def _run_loop(self) -> None:
        hinst = self._kernel32.GetModuleHandleW(None)

        def _wndproc(hwnd, msg, wparam, lparam):
            if msg == self._WM_TRAY:
                ev = lparam & 0xFFFF
                if ev == self._WM_LBUTTONDBLCLK:
                    self._dispatch_cb(self._on_show)
                    return 0
                if ev == self._WM_RBUTTONUP:
                    self._show_context_menu(hwnd)
                    return 0
            elif msg == self._WM_CLOSE:
                self._user32.DestroyWindow(hwnd)
                return 0
            elif msg == self._WM_DESTROY:
                self._user32.PostQuitMessage(0)
                return 0
            return self._user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = _WNDPROC(_wndproc)
        wc = _WNDCLASSW()
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = self._class_name
        atom = self._user32.RegisterClassW(ctypes.byref(wc))
        if not atom:
            self._running = False
            self._ready.set()
            return

        hwnd = self._user32.CreateWindowExW(
            0, self._class_name, "BasaltManagerTray", 0,
            0, 0, 0, 0, None, None, hinst, None,
        )
        if not hwnd:
            self._user32.UnregisterClassW(self._class_name, hinst)
            self._running = False
            self._ready.set()
            return
        self._hwnd = hwnd

        hicon = None
        if getattr(sys, "frozen", False):
            try:
                ico = self._shell32.ExtractIconW(hinst, sys.executable, 0)
                if ico and int(ico) > 1:
                    hicon = ico
            except Exception:
                hicon = None
        if not hicon:
            hicon = self._user32.LoadIconW(None, ctypes.cast(self._IDI_APPLICATION, wintypes.LPCWSTR))
        self._hicon = hicon

        nid = self._make_nid(hwnd, hicon, self._tooltip)
        self._added = bool(self._shell32.Shell_NotifyIconW(self._NIM_ADD, ctypes.byref(nid)))
        self._ready.set()

        msg = wintypes.MSG()
        while self._user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            self._user32.TranslateMessage(ctypes.byref(msg))
            self._user32.DispatchMessageW(ctypes.byref(msg))

        if self._added:
            try:
                nid = self._make_nid(hwnd, hicon, "")
                self._shell32.Shell_NotifyIconW(self._NIM_DELETE, ctypes.byref(nid))
            except Exception:
                pass
            self._added = False
        self._user32.UnregisterClassW(self._class_name, hinst)
        self._running = False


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
        make_btn(ftr, "Open models/ Folder", lambda: os.startfile(str(MODELS_DIR)), bg_color=BORDER).pack(side=tk.LEFT)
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
            target = APP_DIR if APP_DIR.exists() else EXE_DIR
            free_gib = shutil.disk_usage(target).free / (1024 ** 3)
            self.disk_lbl_var.set(f"{MODELS_DIR}  ·  {free_gib:.1f} GiB free on {target.drive or target}")
        except Exception:
            self.disk_lbl_var.set(str(MODELS_DIR))

    def _populate(self) -> None:
        for child in self.inner.winfo_children():
            child.destroy()

        downloadable = [m for m in MODEL_CATALOG if m.get("repo")]
        query = self.search_var.get().strip().lower()
        mode = self.filter_var.get()
        total_vram_gib = sum(float(g.get("total_gib", 0)) for g in (self.app.hw_mem.get("gpus") or {}).values())
        models_dir_norm = os.path.normcase(os.path.abspath(str(MODELS_DIR)))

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
        free_gib = shutil.disk_usage(APP_DIR).free / (1024 ** 3)
        warn = f"\n\nWARNING: Only {free_gib:.1f} GiB free on {APP_DIR.drive}!" if meta["size_gib"] > free_gib - 5 else ""
        if not messagebox.askyesno(
            "Download Model Pack?",
            f"Download {meta['filename']}\nSize: ~{meta['size_gib']} GiB from {meta['repo']}\nDestination: {MODELS_DIR}{warn}\n\nProgress streams in the Server Log.",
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
            req = urllib.request.Request(GITHUB_RELEASES_API, headers={"User-Agent": "BasaltManager"})
            with urllib.request.urlopen(req, timeout=12) as resp:
                raw_list = json.loads(resp.read().decode("utf-8", errors="ignore"))
            parsed: list[dict] = []
            cur_ver = _parse_semver(self.app.basalt_version)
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
                t_ver = _parse_semver(tag)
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
        cur_ver = _parse_semver(cur)
        tag_ver = _parse_semver(tag)

        status = f"Installed: {cur}   ·   Selected: {tag} ({pub})"
        if cur == "missing" or not BASALT_EXE.exists():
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
            dst_bin = APP_DIR / "bin"
            dst_bin.mkdir(parents=True, exist_ok=True)
            if src_bin.exists():
                for item in src_bin.iterdir():
                    if item.is_file():
                        shutil.copy2(item, dst_bin / item.name)

            # Replace engine support trees cleanly
            for folder in ("serve", "tools", "data", "docs"):
                s = src_root / folder
                d = APP_DIR / folder
                if s.exists():
                    if d.exists():
                        shutil.rmtree(d)
                    shutil.copytree(s, d)

            # Copy top-level metadata files
            for fname in ("requirements.txt", "pyproject.toml", "uv.lock", "README.md", "LICENSE", "THIRD_PARTY_LICENSES"):
                s = src_root / fname
                if s.exists():
                    shutil.copy2(s, APP_DIR / fname)

            # Bootstrap .venv on fresh install if missing and system Python is available
            fresh_venv = False
            if not VENV_PIP.exists():
                sys_py = shutil.which("python") or shutil.which("py")
                if sys_py:
                    self._set_progress(f"Creating Python virtual environment (.venv) with {Path(sys_py).name}...")
                    venv_res = subprocess.run(
                        [sys_py, "-m", "venv", str(APP_DIR / ".venv")],
                        capture_output=True,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        timeout=120,
                    )
                    fresh_venv = venv_res.returncode == 0

            # Sync Python dependencies from uv.lock (preferred over stale requirements.txt)
            if VENV_PIP.exists():
                uv_lock = APP_DIR / "uv.lock"
                lock_specs: list[str] = []
                if uv_lock.exists():
                    try:
                        import tomllib
                        ldata = tomllib.loads(uv_lock.read_text(encoding="utf-8"))
                        pkgs = ldata.get("package") or []
                        ver_map = {str(p.get("name", "")).lower(): str(p.get("version", "")) for p in pkgs if isinstance(p, dict)}
                        for p in pkgs:
                            if not isinstance(p, dict) or str(p.get("name", "")).lower() != "basalt":
                                continue
                            reqs = (p.get("metadata") or {}).get("requires-dist") or []
                            for r in reqs:
                                rname = str(r.get("name", "")).strip()
                                rspec = str(r.get("specifier", "")).strip()
                                if rname and rspec:
                                    lock_specs.append(f"{rname}{rspec}")
                                elif rname and ver_map.get(rname.lower()):
                                    lock_specs.append(f"{rname}=={ver_map[rname.lower()]}")
                            break
                    except Exception:
                        lock_specs = []
                if lock_specs:
                    self._set_progress("Syncing Python dependencies from uv.lock...")
                    subprocess.run(
                        [str(VENV_PIP), "install", "-q", *lock_specs],
                        capture_output=True,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        timeout=180,
                    )
                elif (APP_DIR / "requirements.txt").exists():
                    self._set_progress("Syncing Python dependencies (.venv pip install -r requirements.txt)...")
                    subprocess.run(
                        [str(VENV_PIP), "install", "-q", "-r", str(APP_DIR / "requirements.txt")],
                        capture_output=True,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        timeout=180,
                    )
                if fresh_venv:
                    self._set_progress("Installing huggingface_hub for model downloads...")
                    subprocess.run(
                        [str(VENV_PIP), "install", "-q", "huggingface_hub"],
                        capture_output=True,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        timeout=180,
                    )

            new_ver = get_local_basalt_version()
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

        cfg = load_manager_settings()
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
        _, w_lbl = disk_free_info(Path(self.weights_dir_var.get().strip() or str(MODELS_DIR)))
        _, e_lbl = disk_free_info(Path(self.engram_dir_var.get().strip() or str(MODELS_DIR / "engram")))
        self.weights_free_var.set(w_lbl)
        self.engram_free_var.set(e_lbl)

    def _browse_weights_dir(self) -> None:
        d = filedialog.askdirectory(initialdir=self.weights_dir_var.get() or str(MODELS_DIR), title="Select Primary Weights / Part 1 Folder", parent=self)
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
        save_manager_settings({"weights_dir": w, "engram_dir": e, "default_max_part_gb": mp})
        self._refresh_disk_labels()
        if not silent:
            self._set_status(f"Saved storage locations -> Weights: {w} | NVMe Engram: {e}")
            self.app._append_log(f"Updated storage locations: Weights={w} | NVMe Engram={e}\n")
        return True

    def _refresh_pack_list(self) -> None:
        self.pack_map.clear()
        dirs = []
        w_dir = Path(self.weights_dir_var.get().strip() or str(MODELS_DIR))
        e_dir = Path(self.engram_dir_var.get().strip() or str(MODELS_DIR / "engram"))
        for d in (w_dir, MODELS_DIR, e_dir):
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
            initialdir=self.weights_dir_var.get() or str(MODELS_DIR),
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

        engram_dir = Path(self.engram_dir_var.get().strip() or str(MODELS_DIR / "engram"))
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
            free_gb, free_lbl = disk_free_info(engram_dir)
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
            free_out, out_lbl = disk_free_info(out_dir)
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
        free_gb, free_lbl = disk_free_info(engram_dir)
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
        engram_dir = Path(self.engram_dir_var.get().strip() or str(MODELS_DIR / "engram"))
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

        free_gb, free_lbl = disk_free_info(dst_dir)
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
                    rel_model = new_first_path.relative_to(APP_DIR).as_posix()
                except ValueError:
                    rel_model = new_first_path.as_posix()

                updated_cfgs: list[str] = []
                for cfg_file in APP_DIR.glob("basalt_config*.json"):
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
        free_gb, free_lbl = disk_free_info(out_dir)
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
            exists = (APP_DIR / rel).exists()
            tag = "✓ " if exists else "⬇ "
            self.model_choices.append((tag + item["label"], rel, item))
            known_files.add(item["filename"].lower())

        # Include any local custom .basalt files in models/
        if MODELS_DIR.exists():
            for p in sorted(MODELS_DIR.glob("*.basalt")):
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
        exists = (APP_DIR / rel).exists()
        if meta:
            if exists:
                self.model_status_var.set(f"✓ Downloaded · {meta['hw_note']}")
                self.dl_model_btn.configure(state=tk.DISABLED, text="⬇ Download")
            elif meta.get("repo"):
                self.model_status_var.set(f"⬇ Not downloaded ({meta['size_gib']} GiB on HF) · {meta['hw_note']}")
                self.dl_model_btn.configure(state=tk.NORMAL, text="⬇ Download")
            elif meta.get("source_repo") and meta.get("source_filename"):
                src_exists = (MODELS_DIR / meta["source_filename"]).exists()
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
        if not meta.get("repo") and (MODELS_DIR / fname).exists():
            self.app._open_split_storage()
            return
        hf_bin = str(VENV_HF) if VENV_HF.exists() else (shutil.which("hf") or shutil.which("huggingface-cli"))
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
            f"Download {fname} (~{meta['size_gib']} GiB)\nfrom {repo} into {get_weights_dir()}?{extra}\n\nProgress will appear in the Basalt Manager Server Log.",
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
        target = APP_DIR / f"basalt_config_{slug}.json"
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
        target = APP_DIR / f"basalt_config_{slug}.json"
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
        target = APP_DIR / f"basalt_config_{slug}.json"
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
        self.on_saved(APP_DIR / "basalt_config.json")
        self.destroy()

    def _open_raw_json(self) -> None:
        if self.cfg_path.exists():
            os.startfile(str(self.cfg_path))


class BasaltManagerApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.basalt_version = get_local_basalt_version()
        self.hw_mem = probe_hardware_memory()
        refresh_dynamic_gpu_options(self.hw_mem)
        self.root.title(f"{APP_NAME} v{APP_VERSION}")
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
        self.lan_ip = get_lan_ip()
        self.profiles: list[tuple[str, Path]] = []
        self.running_port = 8091
        self.running_lan = False
        self.running_cfg_name: str | None = None
        self.running_cfg_data: dict | None = None

        mgr_cfg = load_manager_settings()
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
        if self.auto_start_var.get() and BASALT_EXE.exists() and self._selected_config_path() is not None:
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
                for p in APP_DIR.glob("basalt_config*.json")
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
            value=f"  v{APP_VERSION} · Engine {self.basalt_version} · {format_gpu_banner(self.hw_mem)}"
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
        self.key_var = tk.StringVar(value=read_or_create_key(create=False))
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
        self.basalt_version = get_local_basalt_version()
        self.version_lbl_var.set(
            f"  v{APP_VERSION} · Engine {self.basalt_version} · {format_gpu_banner(self.hw_mem)}"
        )

    def _refresh_setup_banner(self) -> None:
        if not BASALT_EXE.exists():
            self.setup_msg_var.set(f"Basalt engine (bin\\basalt.exe) not found in {APP_DIR}")
            if not self.setup_banner.winfo_manager():
                self.setup_banner.pack(fill=tk.X, pady=(0, 10), before=self.top_row)
        else:
            if self.setup_banner.winfo_manager():
                self.setup_banner.pack_forget()

    def _select_basalt_folder(self) -> None:
        chosen = filedialog.askdirectory(
            initialdir=str(APP_DIR if APP_DIR.exists() else EXE_DIR),
            title="Select Basalt Installation Folder",
            parent=self.root,
        )
        if not chosen:
            return
        set_app_dir(Path(chosen), persist=True)
        load_cached_model_catalog()
        self.refresh_basalt_version()
        self._load_profiles()
        self.profile_combo.configure(values=[label for label, _ in self.profiles])
        self.profile_var.set(self.profiles[0][0] if self.profiles else "")
        self._refresh_profile_summary()
        self._refresh_setup_banner()
        self._append_log(f">>> Switched Basalt folder to: {APP_DIR}\n")

    def _run_basalt_doctor(self) -> None:
        if not BASALT_EXE.exists():
            messagebox.showwarning("Basalt Missing", f"Not found: {BASALT_EXE}\n\nUse the setup banner to select or install Basalt.", parent=self.root)
            return
        cmd = [str(BASALT_EXE), "doctor"]
        cfg_path = self._selected_config_path()
        if cfg_path and cfg_path.exists():
            cmd.extend(["--config", str(cfg_path)])
        if VENV_PYTHON.exists():
            cmd.extend(["--python", str(VENV_PYTHON)])
        self._append_log(f"\n>>> Running: {' '.join(cmd)}\n")

        def _worker() -> None:
            try:
                res = subprocess.run(
                    cmd,
                    cwd=str(APP_DIR),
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
            model_path = (APP_DIR / model_rel) if model_rel else None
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
        cfg_path = self._selected_config_path() or (APP_DIR / "basalt_config.json")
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
        dl_dir = get_weights_dir()
        dl_dir.mkdir(parents=True, exist_ok=True)
        hf_bin = str(VENV_HF) if VENV_HF.exists() else (shutil.which("hf") or shutil.which("huggingface-cli"))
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
                cwd=str(APP_DIR),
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
            if ok and dl_dir.resolve() != MODELS_DIR.resolve():
                MODELS_DIR.mkdir(parents=True, exist_ok=True)
                target = dl_dir / filename
                link = MODELS_DIR / filename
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
            self.key_var.set(read_or_create_key(create=True))
            self._append_log(f"Generated API key and saved to {API_KEY_FILE.name}\n")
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
        save_key(key)
        self._append_log(f"New API key saved to {API_KEY_FILE.name}\n")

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
        log = find_latest_engine_log()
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
        if not BASALT_EXE.exists():
            messagebox.showerror("Missing Binary", f"Not found: {BASALT_EXE}")
            return

        # Check if configured model pack exists and fits memory before launching
        launched_data: dict | None = None
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                launched_data = copy.deepcopy(data)
            model_rel = str(data.get("models", [{}])[0].get("model", ""))
            if model_rel and not (APP_DIR / model_rel).exists():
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
                    if src_repo and src_file and not (MODELS_DIR / src_file).exists():
                        if messagebox.askyesno(
                            "Base Model Not Downloaded",
                            f"Split pack {meta['filename']} requires first downloading the base pack:\n"
                            f"{src_file} (~{meta['size_gib']} GiB) from {src_repo}.\n\n"
                            "Download the base pack now? (After download, use '✂ Split & Storage' to create -01/-02 parts.)",
                        ):
                            self.start_model_download(src_repo, src_file)
                        return
                    if src_file and (MODELS_DIR / src_file).exists():
                        if messagebox.askyesno(
                            "Split Required",
                            f"Base pack {src_file} is downloaded, but split pack {meta['filename']} has not been created yet.\n\nOpen '✂ Split & Storage' now?",
                        ):
                            self._open_split_storage()
                        return
                    messagebox.showerror("Missing Model", f"Model file not found:\n{APP_DIR / model_rel}")
                    return
                messagebox.showerror("Missing Model", f"Model file not found:\n{APP_DIR / model_rel}")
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
            str(BASALT_EXE),
            "serve",
            "--config",
            str(cfg_path),
            "--python",
            str(VENV_PYTHON),
            "--port",
            str(port),
        ]

        if lan:
            key = self.key_var.get().strip()
            if not key:
                key = read_or_create_key(create=True)
                self.key_var.set(key)
            else:
                save_key(key)
            cmd.extend(["--host", "0.0.0.0", "--api-key-file", str(API_KEY_FILE)])
        else:
            cmd.extend(["--host", "127.0.0.1"])

        self.running_port = port
        self.running_lan = lan
        try:
            save_manager_settings({"last_profile": cfg_path.name})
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
                cwd=str(APP_DIR),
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
            tip = f"{APP_NAME} · {text}"
            if prof:
                tip = f"{APP_NAME} · {text} — {prof}"
            self.tray_icon.update_tooltip(tip)

    def _save_behavior_settings(self) -> None:
        try:
            save_manager_settings({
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
            if model_rel and not (APP_DIR / model_rel).exists():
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
            tooltip=f"{APP_NAME} · {self.last_badge_text}",
            dispatch_cb=lambda fn: self.root.after(0, fn),
            on_show=self._show_from_tray,
            on_start=self._start_server,
            on_stop=self._stop_server,
            on_restart=self._restart_server,
            on_sleep_wake=self._toggle_sleep_wake,
            on_webui=self._open_webui,
            on_quit=lambda: self._on_close(force_quit=True),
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

    def _on_close(self, force_quit: bool = False) -> None:
        if not force_quit and self.minimize_to_tray_var.get() and sys.platform == "win32":
            self._hide_to_tray()
            return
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
        print(f"{APP_NAME} v{APP_VERSION}")
        return
    for i, a in enumerate(args):
        if a == "--smoke-test" and i + 1 < len(args):
            out_path = Path(args[i + 1])
            hw = probe_hardware_memory()
            refresh_dynamic_gpu_options(hw)
            report = {
                "app_name": APP_NAME,
                "app_version": APP_VERSION,
                "frozen": bool(getattr(sys, "frozen", False)),
                "app_dir": str(APP_DIR),
                "basalt_version": get_local_basalt_version(),
                "gpu_banner": format_gpu_banner(hw),
                "gpu_count": len(hw.get("gpus") or {}),
            }
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            return
    root = tk.Tk()
    BasaltManagerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
