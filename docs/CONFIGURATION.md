# Configuration & Profiles Guide

Basalt Manager reads and writes standard **Basalt v2 JSON** configuration files (`basalt_config*.json`) stored in your Basalt folder (`APP_DIR`).

---

## Profile Wizard

Click **Configure** (edit active profile) or **+ New** (create a new profile) to open the visual Profile Wizard. Every save is validated by `basalt.exe config check` before writing.

Key sections:
- **Context Size & KV Cache** — Context presets (`32K` to `1M`), KV precision (`int8`, `fp8`, `q4_0`, `nvfp4`, `fp16`), and optional RAM KV streaming.
- **Parallel Slots & Session Cache** — Concurrent requests (`max-running`), RAM conversation cache (`conversation-cache-mib`), checkpoint pool, and prefix checkpointing.
- **GPU Layout & VRAM Reserve** — Dynamically populated from `nvidia-smi`:
  - `peer`: Primary GPU runs dense layers/KV while peer GPU caches routed experts (recommended for MoE models).
  - `split`: Layer split across multiple GPUs (recommended for dense models).
  - `single`: Single GPU only (frees secondary GPUs).
- **Features & CPU Usage** — Speculative decoding drafter (`dflash2`, `mtp`, `auto`, `off`), vision/video (`dynamic`, `off`, sidecar), CPU worker threads (`pool-workers`), expert adaptation, and N-gram/PLE placement.

---

## Automatic 4-Profile Generation on Download

When a model pack finishes downloading through Basalt Manager, 4 non-overwriting profiles are automatically generated based on your detected GPUs and RAM:

| Variant | Purpose |
| :--- | :--- |
| `*_default.json` | Balanced defaults with vision enabled (if supported) and safe memory reserves. |
| `*_max_speed.json` | Uses multi-GPU `peer`/`split` when available with tighter VRAM/RAM reserves. |
| `*_max_context.json` | Targets the model's maximum context using compact KV precision (`nvfp4`/`fp8`/`int8`) and RAM conversation caching. |
| `*_optimized.json` | Balanced multi-GPU layout with tuned `pool-workers` and conversation caching. |

---

## Windows WDDM Single-GPU Isolation

When launching a profile configured with `"gpu": "0"`, Basalt Manager automatically sets:
- `CUDA_DEVICE_ORDER=PCI_BUS_ID`
- `CUDA_VISIBLE_DEVICES=0`

On Windows WDDM systems with multiple GPUs, hiding secondary GPUs avoids shared host-VMM pinning limits when running single-GPU MoE models that spill experts to system RAM.

---

## Split-Drive Storage & Symlinks

Use **✂ Split & Storage** to manage large multi-part `.basalt` models (such as `-01.basalt` weights + `-02.basalt` Engram table):
- Primary and Engram directories are saved locally in `manager_settings.json` (gitignored).
- Default Engram folder is `<APP_DIR>\models\engram`.
- The **⬇ Models** dialog scans `models/`, your configured weights/Engram directories, and every folder referenced by `basalt_config*.json`, automatically detecting both single files and `-01.basalt` split packs.
- Note: some older Basalt Windows builds return `0` bytes for NTFS file symlinks; use **Co-locate Parts** in **✂ Split & Storage** if a split model fails with `not this pack`.

---

## LAN Access & API Keys

- By default, Basalt binds only to `127.0.0.1:<port>`.
- Enabling **Expose to Local Network (0.0.0.0)** requires an API key stored locally in `api_key.txt` (generated automatically if missing, gitignored).
- Click **Open Firewall Port (LAN)** to add a Windows Firewall inbound rule on the **Private** network profile for the selected port.

---

## Manager Settings, Speed Calibration & Runtime Controls

- **`manager_settings.json`** (gitignored) stores local manager preferences alongside directory settings:
  - `weights_dir` / `engram_dir` / `default_max_part_gb` — Storage & split defaults.
  - `minimize_to_tray` — Hide Basalt Manager to the Windows notification area when closing the window.
  - `auto_start_last_profile` — Automatically launch the last started profile on app startup.
  - `last_profile` — Filename of the most recently launched profile config.
  - `basalt_dir` — Remembered Basalt installation path when running from outside a Basalt folder.
- **`speed_calibration.json`** (gitignored) stores measured decode (`tg_tps`), prefill (`pp_tps`), and `ttft_s` results captured by **⚡ Quick Test**. Each entry includes a fingerprint of key model/GPU/context/KV/drafter/routing fields so edits automatically invalidate stale measurements.
- **Sleep / Wake** calls `POST /sleep` and `POST /wake` on the local Basalt server (using the active API key when configured) to park/restore VRAM in system RAM without stopping the process.
- **Live VRAM Reserve** calls `POST /v1/vram` with `{"reserve_mib": <int | null>}` to adjust VRAM headroom dynamically (`null` resets to the starting reserve). Requires the model to be running with `--vram-elastic`.
- **Self-Updater (`⬆ App`)** checks the latest release of `abelbranislav/basalt-manager`, downloads the portable `.exe` and `SHA256SUMS.txt` only over HTTPS from trusted GitHub release hosts, verifies the SHA-256 digest before touching the running binary, and applies the update cleanly on restart.
