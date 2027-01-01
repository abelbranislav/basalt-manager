"""Helpers for Basalt uv.lock dependency parsing and Basalt Manager self-updates."""
from __future__ import annotations

import hashlib
import json
import re
import tomllib
import urllib.parse
import urllib.request
from pathlib import Path

from . import state

MANAGER_GITHUB_REPO = "abelbranislav/basalt-manager"
MANAGER_LATEST_RELEASE_API = f"https://api.github.com/repos/{MANAGER_GITHUB_REPO}/releases/latest"
TRUSTED_RELEASE_HOSTS = frozenset({
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
})


def parse_uv_lock_requirements(uv_lock_text: str) -> list[str]:
    """Parse runtime dependency specs for the `basalt` package from a uv.lock TOML string."""
    if not uv_lock_text or not uv_lock_text.strip():
        return []
    try:
        ldata = tomllib.loads(uv_lock_text)
    except Exception:
        return []
    pkgs = ldata.get("package") or []
    ver_map = {
        str(p.get("name", "")).lower(): str(p.get("version", ""))
        for p in pkgs
        if isinstance(p, dict)
    }
    lock_specs: list[str] = []
    for p in pkgs:
        if not isinstance(p, dict) or str(p.get("name", "")).lower() != "basalt":
            continue
        reqs = (p.get("metadata") or {}).get("requires-dist") or []
        for r in reqs:
            if not isinstance(r, dict):
                continue
            rname = str(r.get("name", "")).strip()
            rspec = str(r.get("specifier", "")).strip()
            if rname and rspec:
                lock_specs.append(f"{rname}{rspec}")
            elif rname and ver_map.get(rname.lower()):
                lock_specs.append(f"{rname}=={ver_map[rname.lower()]}")
        break
    return lock_specs


def parse_sha256sums(text: str) -> dict[str, str]:
    """Parse SHA256SUMS.txt lines (`<64-hex>  <filename>`) into {filename: sha256_lower}."""
    sums: dict[str, str] = {}
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+)$", line)
        if m:
            sums[Path(m.group(2).strip()).name] = m.group(1).lower()
    return sums


def verify_file_sha256(path: Path, expected_hex: str) -> tuple[bool, str]:
    """Compute SHA-256 of path and compare case-insensitively with expected_hex."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    actual = h.hexdigest().lower()
    expected = (expected_hex or "").strip().lower()
    return bool(expected and actual == expected), actual


def is_trusted_release_url(url: str) -> bool:
    """Ensure self-update download URLs use HTTPS on GitHub release domains."""
    try:
        parsed = urllib.parse.urlparse((url or "").strip())
    except Exception:
        return False
    if parsed.scheme.lower() != "https":
        return False
    host = (parsed.hostname or "").lower()
    return host in TRUSTED_RELEASE_HOSTS


def fetch_manager_latest_release(timeout: float = 12.0) -> dict:
    """Query GitHub for the latest Basalt Manager release and compare against APP_VERSION."""
    req = urllib.request.Request(
        MANAGER_LATEST_RELEASE_API,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"BasaltManager/{state.APP_VERSION}",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))

    tag = str(data.get("tag_name") or "").strip()
    local_ver = state._parse_semver(state.APP_VERSION)
    remote_ver = state._parse_semver(tag)
    update_available = bool(remote_ver and local_ver and remote_ver > local_ver)

    exe_asset: dict | None = None
    sums_asset: dict | None = None
    for asset in data.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        aname = str(asset.get("name") or "")
        if aname.lower().endswith("-win64-portable.exe") and aname.lower().startswith("basaltmanager-"):
            exe_asset = {
                "name": aname,
                "url": str(asset.get("browser_download_url") or ""),
                "size": int(asset.get("size") or 0),
            }
        elif aname.lower() == "sha256sums.txt":
            sums_asset = {
                "name": aname,
                "url": str(asset.get("browser_download_url") or ""),
                "size": int(asset.get("size") or 0),
            }

    return {
        "tag": tag,
        "published_at": str(data.get("published_at") or "")[:10],
        "html_url": str(data.get("html_url") or f"https://github.com/{MANAGER_GITHUB_REPO}/releases"),
        "body": str(data.get("body") or ""),
        "update_available": update_available,
        "exe_asset": exe_asset,
        "sums_asset": sums_asset,
    }


def _cmd_quote(path_or_arg: str) -> str:
    return '"' + str(path_or_arg).replace('"', '""') + '"'


def build_self_update_cmd(
    current_pid: int,
    downloaded_exe: Path,
    target_exe: Path,
    old_exe_to_remove: Path | None,
    relaunch_args: list[str],
) -> str:
    """Build a Windows .cmd script that replaces the running exe safely after exit and relaunches."""
    lines = [
        "@echo off",
        "setlocal",
        f"set PID={int(current_pid)}",
        "set /a TRIES=0",
        ":waitloop",
        'tasklist /FI "PID eq %PID%" 2>NUL | find /I "%PID%" >NUL',
        "if errorlevel 1 goto apply",
        "set /a TRIES+=1",
        "if %TRIES% GEQ 60 goto apply",
        "timeout /t 1 /nobreak >NUL",
        "goto waitloop",
        ":apply",
        f"move /Y {_cmd_quote(str(downloaded_exe))} {_cmd_quote(str(target_exe))} >NUL",
        "if errorlevel 1 goto done",
    ]
    if old_exe_to_remove is not None and old_exe_to_remove.resolve() != target_exe.resolve():
        lines.append(f"del /F /Q {_cmd_quote(str(old_exe_to_remove))} >NUL 2>&1")
    args_str = " ".join(_cmd_quote(a) for a in relaunch_args)
    launch_cmd = f'start "" {_cmd_quote(str(target_exe))}'
    if args_str:
        launch_cmd += f" {args_str}"
    lines.extend([
        launch_cmd,
        ":done",
        'del /F /Q "%~f0" >NUL 2>&1',
    ])
    return "\r\n".join(lines) + "\r\n"
