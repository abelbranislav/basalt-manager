"""Basalt pack inspection, splitting, NTFS symlink, and file-move utilities."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import state


def _import_model_file():
    tools_dir = str(state.APP_DIR / "tools")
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
