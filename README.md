# Basalt Manager

A portable Windows desktop GUI launcher, profile wizard, model downloader, updater, and live monitor for [Basalt](https://github.com/jesdga95/basalt).

**Version:** `1.0.0` · **License:** MIT

---

## Features

- **Visual Profile Wizard** — Create, rename, duplicate, delete, and validate `basalt_config*.json` (v2) profiles without hand-editing JSON.
- **Dynamic Hardware Detection** — Automatically detects installed NVIDIA GPUs (via `nvidia-smi`), VRAM, system RAM, and free disk space.
- **Memory Fit & Speed Estimator** — Live VRAM/RAM/disk overflow warnings and expected decode speed (`tok/s`) estimates for every profile.
- **Auto-Updating Model Catalog & Downloader** — Syncs supported models from Basalt's upstream `docs/models/models.json`, resolves `.basalt` packs and sizes from Hugging Face, detects already-downloaded and split (`-01.basalt`) packs across configured directories, and supports smooth mouse-wheel scrolling.
- **Auto-Generated Hardware Profiles** — After each completed model download, automatically creates 4 tailored profiles: `default`, `max_speed`, `max_context`, and `optimized`.
- **Split-Pack & Storage Manager** — Split large `.basalt` packs, manage secondary Engram parts across drives via NTFS symlinks, co-locate parts, or rejoin them.
- **Safe Basalt Engine Updater** — Downloads and installs the latest Windows x64 Basalt release while preserving CUDA/FFmpeg DLLs, models, configs, and `.venv`. Syncs Python dependencies directly from `uv.lock` (falling back to `requirements.txt`).
- **LAN Access & API Key Helper** — Toggle `0.0.0.0` LAN exposure, generate/copy `api_key.txt`, and create a Windows Firewall inbound rule for the configured port.
- **Live Telemetry & Logs** — Real-time `/metrics` cards (decode speed, VRAM hit rate, PCIe/peer share, VRAM experts, active slots, context/KV) alongside the live server log.

---

## Quick Start

### Option 1: Portable Executable (Recommended)

1. Download `BasaltManager-v1.0.0-win64-portable.exe` from **Releases** (and optionally verify it against `SHA256SUMS.txt`).
2. Place it inside your Basalt folder (next to `bin\basalt.exe` and `.venv\`), then double-click to launch.
3. Alternatively, run it from any location pointing at your Basalt directory:
   ```powershell
   .\BasaltManager-v1.0.0-win64-portable.exe --dir "D:\Path\To\Basalt"
   ```

### Option 2: Run From Source

Requires **Python 3.12–3.14** (stdlib only, including `tkinter` and `tomllib`):

```powershell
python .\basalt_manager.pyw
# or target another Basalt directory:
python .\basalt_manager.pyw --dir "D:\Path\To\Basalt"
```

### CLI Flags

| Flag | Description |
| :--- | :--- |
| `--dir <path>` | Path to your Basalt installation directory (defaults to the `.exe` or script folder). |
| `--version` | Prints `Basalt Manager v1.0.0` and exits. |
| `--smoke-test <file.json>` | Writes a JSON self-check report (version, frozen state, detected GPUs, Basalt engine version) and exits without opening the GUI. |

---

## Requirements

- Windows 10/11 x64
- An existing [Basalt](https://github.com/jesdga95/basalt) installation (`bin\basalt.exe` and `.venv\`)
- NVIDIA driver with `nvidia-smi` for GPU detection and VRAM checks
- `hf` CLI (`huggingface_hub`) in `.venv\Scripts\` or `PATH` for downloading models

---

## Versioning

Basalt Manager follows [Semantic Versioning](https://semver.org/) (`MAJOR.MINOR.PATCH`):

- Single source of truth: [`VERSION`](VERSION) (kept in sync with `APP_VERSION` in `basalt_manager.pyw` and embedded into the Windows `.exe` `VSVersionInfo` metadata at build time).
- Release notes: [`CHANGELOG.md`](CHANGELOG.md).

---

## Privacy & Security

- **No telemetry or external analytics.** Network calls are made only to:
  - GitHub (`api.github.com` / `raw.githubusercontent.com`) for Basalt release checks and `docs/models/models.json`.
  - Hugging Face (`huggingface.co`) for model file metadata and user-initiated downloads.
  - Your local Basalt server (`127.0.0.1:<port>`) for live `/metrics`.
- **Secrets stay local:** `api_key.txt`, `manager_settings.json`, `model_catalog_cache.json`, `basalt_config*.json`, and `*.totals.json` are excluded in `.gitignore`. Never commit them to a public repository.
- This repository does **not** bundle Basalt binaries, CUDA/FFmpeg DLLs, or model weights.

---

## Documentation

- [Configuration & Profiles Guide](docs/CONFIGURATION.md)
- [Building & Releasing Guide](docs/BUILDING.md)
- [Changelog](CHANGELOG.md)

---

## License

MIT — see [LICENSE](LICENSE).
