# Building & Releasing

## Prerequisites

- Windows 10/11 x64
- Python 3.12–3.14 (with `tkinter` installed)
- PowerShell 5.1+

---

## Build the Portable Executable

From the repository root:

```powershell
.\build_portable.ps1
```

What `build_portable.ps1` does:
1. Reads the version from [`VERSION`](../VERSION).
2. Creates or reuses an isolated `.build-venv` (leaving any Basalt `.venv` untouched).
3. Installs `pyinstaller` inside `.build-venv` if missing.
4. Runs `version_info.py` to generate Windows PE version metadata (`version_info.txt`).
5. Builds a single-file windowed executable via `BasaltManager.spec` (bundling the `basalt_manager` package and `assets\basalt_manager.ico`).
6. Outputs:
   - `dist\BasaltManager-v<VERSION>-win64-portable.exe`
   - `dist\SHA256SUMS.txt`

---

## Running Tests & Regenerating the Icon

```powershell
# Run automated unit and privacy tests (stdlib unittest, pytest-compatible)
python -m unittest discover -s tests -v

# Regenerate assets\basalt_manager.ico (pure Python stdlib, no Pillow needed)
python .\scripts\generate_icon.py
```

---

## Smoke-Testing the Portable Executable

Verify the frozen executable without opening a GUI window:

```powershell
.\dist\BasaltManager-v1.3.0-win64-portable.exe --version
.\dist\BasaltManager-v1.3.0-win64-portable.exe --dir "D:\Path\To\Basalt" --smoke-test "$env:TEMP\bm_smoke.json"
Get-Content "$env:TEMP\bm_smoke.json"
```

---

## Bumping the Version & Cutting a GitHub Release

1. Update the version string in both:
   - [`VERSION`](../VERSION)
   - `APP_VERSION` in [`basalt_manager/core/state.py`](../basalt_manager/core/state.py)
2. Document changes in [`CHANGELOG.md`](../CHANGELOG.md).
3. Run `python -m unittest discover -s tests -v`, rebuild with `.\build_portable.ps1`, and verify with `--smoke-test`.
4. Commit, tag, and push (do not stage untracked local files):
   ```powershell
   git tag -a v1.3.0 -m "Basalt Manager v1.3.0"
   git push origin main --tags
   ```
5. Pushing a `v*` tag triggers [`.github/workflows/release.yml`](../.github/workflows/release.yml), which verifies the tag matches `VERSION`, runs all tests, builds the portable `.exe`, smoke-tests it, and publishes the GitHub Release with `SHA256SUMS.txt`.
