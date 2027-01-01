# Changelog

All notable changes to **Basalt Manager** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.3.0] - 2026-12-31

### Added
- **Modular Package Architecture** — Split the monolithic `basalt_manager.pyw` into the `basalt_manager/` package (`core/state.py`, `core/storage.py`, `core/catalog.py`, `core/hardware.py`, `core/calibration.py`, `core/updater.py`, `ui/theme.py`, `ui/tray.py`, `dialogs/`, and `app.py`), keeping `basalt_manager.pyw` as a thin backwards-compatible launcher and re-export shim.
- **Basalt Manager Self-Updater** — Added a background release checker (`abelbranislav/basalt-manager`) and **App** header button opening `ManagerUpdaterDialog`. Downloads the portable `.exe` and `SHA256SUMS.txt` strictly from trusted GitHub HTTPS release hosts, verifies SHA-256 before applying, and swaps the running executable cleanly via a detached `.cmd` updater script (or saves it cleanly when running from source).
- **Custom Multi-Resolution App Icon** — Generated `assets/basalt_manager.ico` (16/24/32/48/64/128/256 px) using pure Python stdlib (`scripts/generate_icon.py`), embedded it in PyInstaller builds, and applied it to all app windows and the Windows system tray icon.
- **Automated Test Suite** — Added pure-stdlib `unittest` (and `pytest`-compatible) tests under `tests/`: `test_core.py` (version sync, semver parsing, `uv.lock` parsing, settings preservation, `set_app_dir` propagation, single/split model detection, memory/speed estimator & calibration fingerprints, SSE/metrics validation, self-updater helpers, icon asset integrity, and Windows RAM/tray checks) and `test_privacy.py` (automated secret/private-string leak check).
- **GitHub Actions CI & Auto-Release Workflows** — Added `.github/workflows/ci.yml` (syntax check, unit/privacy tests, portable build, smoke test, artifact upload) and `.github/workflows/release.yml` (tag-triggered build, version check, and GitHub Release publication).

## [1.2.0] - 2026-12-29

### Added
- **System Tray & Background Server Mode** — Pure-stdlib Windows system tray icon (`Win32TrayIcon` via `ctypes`, zero third-party dependencies) with double-click restore and context menu (`Show`, `Start`, `Stop`, `Restart`, `Sleep / Wake`, `Open Web UI`, `Quit`), plus a header **Tray** button, **Minimize to tray on close**, and **Auto-start last profile** checkboxes persisted in `manager_settings.json`.
- **Live GPU VRAM, Temperature & System RAM Bars** — Compact color-coded hardware bars inside the **LIVE TELEMETRY** card showing real-time per-GPU VRAM usage and temperature (via `nvidia-smi`) alongside system RAM usage (via Win32 `GlobalMemoryStatusEx`). Polling pauses automatically while hidden in the tray.
- **Quick Test & Speed Calibration** — One-click **Quick Test** button that verifies `/v1/models` connectivity/auth, streams a short `/v1/chat/completions` benchmark prompt, reports real **TTFT**, **prefill (`pp tok/s`)**, and **decode (`tg tok/s`)**, and persists measurements per profile in `speed_calibration.json` (gitignored). `estimate_profile_speed()` displays `✓ Measured` speeds whenever the profile fingerprint matches, falling back to heuristics if key settings change.
- **Sleep / Wake & Live VRAM Reserve Controls** — Added **Sleep / Wake** (`POST /sleep`, `POST /wake`) and **Live VRAM** (`POST /v1/vram` with `{"reserve_mib": N | null}`) controls directly in the main window, syncing sleeping state with `/metrics` and the tray menu.

### Fixed
- **Accurate System RAM Detection** — Switched `probe_hardware_memory()` to Windows `GlobalMemoryStatusEx` via `ctypes` so machines without `psutil` report exact installed and available RAM instead of falling back to a hardcoded default.
- **Settings Key Preservation** — `save_manager_settings()` now merges into the existing `manager_settings.json` instead of overwriting it, preserving keys such as `basalt_dir` when running alongside the executable.

## [1.1.0] - 2026-12-29

### Added
- **Basalt Engine Version Switcher** — Replaced latest-only updater with a dropdown of the last 10 GitHub releases (`jesdga95/basalt`) supporting one-click upgrade, reinstall, and rollback (plus fresh `.venv` + `huggingface_hub` bootstrap when installing into a new folder).
- **First-Run Setup Banner & Folder Picker** — Automatically detects when `bin\basalt.exe` is missing and shows a banner with **Select Basalt Folder...** (persists `basalt_dir` locally) and **Install Basalt Here**.
- **In-App `Doctor` Button** — Runs `basalt.exe doctor` against the active profile and streams results directly into the Server Log.
- **Advanced Engine & Routing Controls in Profile Wizard** — Exposed GUI controls for `gpu-mode: tensor` (TP2 on supported multi-GPU MoE models), `resident-budget-gib`, `stall-seconds`, `route-prior`, `route-tail-skip`, and `--grammar on`.
- **Scrollable Profile Wizard** — Wrapped Profile Wizard cards in a mouse-wheel scrollable canvas so controls never clip on shorter screens.
- **Model Manager Upgrades** — Added live search box, filter dropdown (`All` / `Installed` / `Not Installed` / `Fits VRAM`), installed/shown counter, **4 Profiles** generator button for any installed model (including split/external packs), and **Delete** button (handles sibling `-02`/`-03` split parts safely).
- **Reusable `bind_mousewheel()` helper** shared across scrollable dialogs.

## [1.0.0] - 2026-12-24

### Added
- **Portable Windows executable (`BasaltManager-v1.0.0-win64-portable.exe`)** with embedded version metadata, SHA-256 checksums, and `--dir` / `--version` / `--smoke-test` CLI flags.
- **Visual multi-model Profile Wizard** for configuring context window, KV precision, parallel slots, GPU layout (`peer`, `split`, `single`), speculative decoding drafter, vision/video mode, CPU pool workers, RAM reserves, and prefill checkpoints, with live `basalt config check` validation.
- **Automatic hardware detection** via `nvidia-smi` and system RAM probing, dynamically populating GPU layout and vision sidecar options plus the header banner.
- **Automatic VRAM / RAM / Disk fit calculator** with color-coded fit banners and save/start warnings.
- **Expected decode speed estimator (`tok/s`)** displayed live in both the main window and the Profile Wizard, accounting for GPU layout, KV cache format, context size, drafter, and parallel slots.
- **Auto-updating model catalog & Hugging Face downloader** syncing from Basalt's official `docs/models/models.json`, detecting installed packs across `models/`, custom weights directories, and split `-01.basalt` parts, with mouse-wheel scrolling.
- **Automatic 4-profile generation** (`default`, `max_speed`, `max_context`, `optimized`) after downloading a new model pack.
- **Split-pack & storage manager** for multi-part `.basalt` models (split, symlink secondary parts to NVMe, co-locate parts, rejoin).
- **Built-in Basalt Engine updater** downloading Windows x64 GitHub releases while preserving CUDA/FFmpeg DLLs, models, configs, and `.venv`, with semver comparison and `uv.lock` Python dependency syncing via stdlib `tomllib`.
- **LAN & API key controls** for optional `0.0.0.0` binding, local `api_key.txt` generation, and Windows Firewall rule helper.
- **Live telemetry & server log viewer** polling `/metrics` for decode speed, VRAM hit rate, PCIe/peer share, VRAM experts, active slots, and context/KV status.
- **Windows WDDM single-GPU isolation** setting `CUDA_DEVICE_ORDER=PCI_BUS_ID` and `CUDA_VISIBLE_DEVICES=0` when launching single-GPU (`"gpu": "0"`) profiles.
