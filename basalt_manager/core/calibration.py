"""Speed calibration persistence, SSE benchmark parsing, /metrics matching, and tok/s estimator."""
from __future__ import annotations

import json
import time
from pathlib import Path

from . import state
from .catalog import find_catalog_entry
from .hardware import estimate_profile_memory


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
    if not state.SPEED_CALIBRATION_FILE.exists():
        return {}
    try:
        raw = json.loads(state.SPEED_CALIBRATION_FILE.read_text(encoding="utf-8"))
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
        state.SPEED_CALIBRATION_FILE.write_text(json.dumps(cal, indent=2) + "\n", encoding="utf-8")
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
