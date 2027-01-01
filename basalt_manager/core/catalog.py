"""Model catalog, GitHub sync, profile labels, auto-profile generator, and config validation."""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from . import state
from .storage import _is_secondary_part_name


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
    if hw is None:
        from .hardware import probe_hardware_memory
        hw = probe_hardware_memory()
    meta = find_catalog_entry(filename) or {}
    slug = _slugify_model_name(filename)
    if model_path is not None:
        try:
            in_models = os.path.normcase(os.path.abspath(str(model_path.parent))) == os.path.normcase(os.path.abspath(str(state.MODELS_DIR)))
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
        out_path = state.APP_DIR / f"basalt_config_{slug}_{variant}.json"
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

    _add_dir(state.MODELS_DIR)
    try:
        _add_dir(state.get_weights_dir())
    except Exception:
        pass
    try:
        _add_dir(state.get_engram_dir())
    except Exception:
        pass

    for cfg_path in sorted(state.APP_DIR.glob("basalt_config*.json")):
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
                    mp = state.APP_DIR / mp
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
    models_key = os.path.normcase(os.path.abspath(str(state.MODELS_DIR)))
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
    if not state.MODEL_CATALOG_CACHE_FILE.exists():
        return [], ""
    try:
        data = json.loads(state.MODEL_CATALOG_CACHE_FILE.read_text(encoding="utf-8"))
        entries = data.get("remote_models", [])
        updated_at = str(data.get("updated_at", ""))
        added = merge_remote_catalog_entries(entries) if isinstance(entries, list) else []
        return added, updated_at
    except Exception:
        return [], ""


def sync_model_catalog_from_github(timeout: int = 12) -> tuple[list[str], int, str]:
    """Fetch Basalt's docs/models/models.json and discover new HF .basalt packs."""
    req = urllib.request.Request(state.MODELS_JSON_URL, headers={"User-Agent": "BasaltManager"})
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
    if state.MODEL_CATALOG_CACHE_FILE.exists():
        try:
            old = json.loads(state.MODEL_CATALOG_CACHE_FILE.read_text(encoding="utf-8"))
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
        state.MODEL_CATALOG_CACHE_FILE.write_text(
            json.dumps({"updated_at": stamp, "remote_models": merged_cache}, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass

    added = merge_remote_catalog_entries(new_entries)
    return added, len(remote_list), stamp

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
        if str(state.APP_DIR) not in sys.path:
            sys.path.insert(0, str(state.APP_DIR))
        import serve.config as cfg  # type: ignore

        with tempfile.NamedTemporaryFile(
            mode="w",
            suffix=".json",
            prefix="_basalt_validate_",
            dir=str(state.APP_DIR),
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
