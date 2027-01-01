"""Shared mutable runtime state, paths, settings, and environment helpers."""
from __future__ import annotations

import json
import re
import secrets
import shutil
import socket
import subprocess
import sys
from pathlib import Path

APP_NAME = "Basalt Manager"
APP_VERSION = "1.3.0"
EXE_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[2]
PACKAGE_ROOT = Path(__file__).resolve().parents[2]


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


def resolve_asset_path(rel_path: str) -> Path | None:
    """Locate a bundled asset inside PyInstaller _MEIPASS, source package root, or EXE_DIR."""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidates.append(Path(sys._MEIPASS) / "assets" / rel_path)
    candidates.append(PACKAGE_ROOT / "assets" / rel_path)
    candidates.append(EXE_DIR / "assets" / rel_path)
    for c in candidates:
        if c.exists():
            return c
    return None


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
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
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
