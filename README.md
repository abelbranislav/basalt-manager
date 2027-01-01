# Basalt Manager

A portable Windows desktop GUI launcher, profile wizard, model downloader, updater, and live monitor for [Basalt](https://github.com/jesdga95/basalt).

**Version:** `1.3.0` · **License:** MIT

---

## Features

- **Visual Profile Wizard** — Create, rename, duplicate, delete, and validate `basalt_config*.json` (v2) profiles in a scrollable GUI without hand-editing JSON, including advanced controls (`tensor` TP2 mode, `resident-budget-gib`, `stall-seconds`, `route-prior`, `route-tail-skip`, `--grammar on`).
- **Dynamic Hardware Detection** — Automatically detects installed NVIDIA GPUs (via `nvidia-smi`), VRAM, system RAM, and free disk space.
- **First-Run Setup & `Doctor`** — When launched outside a Basalt folder, pick an existing installation or install Basalt directly; run `basalt doctor` right from the Server Log header.
- **Memory Fit & Speed Estimator** — Live VRAM/RAM/disk overflow warnings and expected decode speed (`tok/s`) estimates for every profile.
- **Model Manager (Search, Filter & Cleanup)** — Syncs supported models from Basalt's upstream `docs/models/models.json`, resolves `.basalt` packs and sizes from Hugging Face, detects downloaded/split packs across configured directories, filters by `All` / `Installed` / `Not Installed` / `Fits VRAM`, generates 4 profiles on demand, and deletes packs cleanly (including split parts).
- **Auto-Generated Hardware Profiles** — After each completed model download, automatically creates 4 tailored profiles: `default`, `max_speed`, `max_context`, and `optimized`.
- **Split-Pack & Storage Manager** — Split large `.basalt` packs, manage secondary Engram parts across drives via NTFS symlinks, co-locate parts, or rejoin them.
- **Basalt Engine Version Switcher** — Upgrade, reinstall, or roll back across the last 10 Windows x64 Basalt releases while preserving CUDA/FFmpeg DLLs, models, configs, and `.venv` (and bootstrapping `.venv` on fresh installs). Syncs Python dependencies directly from `uv.lock`.
- **Basalt Manager Self-Updater & Custom Icon** — Checks `abelbranislav/basalt-manager` releases in the background, verifies `SHA256SUMS.txt`, and safely swaps the running portable `.exe`. Ships with a custom multi-resolution basalt crystal `.ico` icon embedded into the executable, dialogs, and system tray.
- **LAN Access & API Key Helper** — Toggle `0.0.0.0` LAN exposure, generate/copy `api_key.txt`, and create a Windows Firewall inbound rule for the configured port.
- **Live Telemetry, Hardware Bars & Logs** — Real-time `/metrics` cards (decode speed, VRAM hit rate, PCIe/peer share, VRAM experts, active slots, context/KV), live per-GPU VRAM/temperature and system RAM progress bars (`nvidia-smi` + `GlobalMemoryStatusEx`), and the live server log.
- **System Tray & Background Mode** — Pure-stdlib Windows tray icon (`Tray` button, optional **Minimize to tray on close**, **Auto-start last profile**) with quick Start/Stop/Restart/Sleep/Wake/Web UI/Quit menu actions.
- **Quick Test & Speed Calibration** — One-click **Quick Test** verifies `/v1/models` and `/v1/chat/completions`, measures real TTFT, prefill (`pp`), and decode (`tg`) speed, and saves per-profile calibration in `speed_calibration.json` so profiles show `✓ Measured` speeds instead of estimates.
- **Sleep / Wake & Live VRAM Controls** — Park/restore model VRAM via `POST /sleep` & `POST /wake` and tune `--vram-elastic` reserves on the fly via `POST /v1/vram`.

---

## Quick Start

### Option 1: Portable Executable (Recommended)

1. Download `BasaltManager-v1.3.0-win64-portable.exe` from **Releases** (and optionally verify it against `SHA256SUMS.txt`).
2. Place it inside your Basalt folder (next to `bin\basalt.exe` and `.venv\`), then double-click to launch.
3. Alternatively, run it from any location pointing at your Basalt directory:
   ```powershell
   .\BasaltManager-v1.3.0-win64-portable.exe --dir "D:\Path\To\Basalt"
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
| `--version` | Prints `Basalt Manager v1.3.0` and exits. |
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

- **Single source of truth:** [`VERSION`](VERSION) (kept in sync with `APP_VERSION` in `basalt_manager/core/state.py` and embedded into the Windows `.exe` `VSVersionInfo` metadata at build time).
- **Release notes:** [`CHANGELOG.md`](CHANGELOG.md).

---

## Project Layout & Testing

- `basalt_manager.pyw` — Thin launcher and backwards-compatible re-export shim.
- `basalt_manager/core/` — Mutable state/paths, pack storage, model catalog, hardware/memory probing, speed calibration, and updater helpers.
- `basalt_manager/ui/` — Theme palette, option presets, icon loader, and pure-stdlib Windows system tray icon.
- `basalt_manager/dialogs/` — Model Downloader, Basalt Engine Updater, Manager Self-Updater, Split & Storage, and Profile Wizard.
- `assets/basalt_manager.ico` — Multi-resolution app icon generated by `scripts/generate_icon.py`.
- `tests/` — Automated unit and privacy leak checks (`unittest`, also compatible with `pytest`).

Run the test suite locally:

```powershell
python -m unittest discover -s tests -v
```

GitHub Actions automatically runs syntax checks, tests, portable build, and smoke test on pushes and PRs (`.github/workflows/ci.yml`), and publishes a GitHub Release whenever a `v*` tag matching `VERSION` is pushed (`.github/workflows/release.yml`).

---

## Privacy & Security

- **No telemetry or external analytics.** Network calls are made only to:
  - GitHub (`api.github.com` / `raw.githubusercontent.com`) for Basalt engine & Basalt Manager release checks and `docs/models/models.json`.
  - Hugging Face (`huggingface.co`) for model file metadata and user-initiated downloads.
  - Your local Basalt server (`127.0.0.1:<port>`) for live `/metrics`.
- **Secrets stay local:** `api_key.txt`, `manager_settings.json`, `model_catalog_cache.json`, `speed_calibration.json`, `basalt_config*.json`, and `*.totals.json` are excluded in `.gitignore`. Never commit them to a public repository.
- This repository does **not** bundle Basalt binaries, CUDA/FFmpeg DLLs, or model weights.

---

## Documentation

- [Configuration & Profiles Guide](docs/CONFIGURATION.md)
- [Building & Releasing Guide](docs/BUILDING.md)
- [Changelog](CHANGELOG.md)

---

## License

MIT — see [LICENSE](LICENSE).
