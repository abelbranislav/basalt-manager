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
5. Builds a single-file windowed executable via `BasaltManager.spec`.
6. Outputs:
   - `dist\BasaltManager-v<VERSION>-win64-portable.exe`
   - `dist\SHA256SUMS.txt`

---

## Smoke-Testing the Portable Executable

Verify the frozen executable without opening a GUI window:

```powershell
.\dist\BasaltManager-v1.0.0-win64-portable.exe --version
.\dist\BasaltManager-v1.0.0-win64-portable.exe --dir "D:\Path\To\Basalt" --smoke-test "$env:TEMP\bm_smoke.json"
Get-Content "$env:TEMP\bm_smoke.json"
```

---

## Bumping the Version & Cutting a GitHub Release

1. Update the version string in both:
   - [`VERSION`](../VERSION)
   - `APP_VERSION` in [`basalt_manager.pyw`](../basalt_manager.pyw)
2. Document changes in [`CHANGELOG.md`](../CHANGELOG.md).
3. Rebuild with `.\build_portable.ps1` and verify with `--smoke-test`.
4. Commit, tag, and push:
   ```powershell
   git add -A
   git commit -m "chore: release v1.0.1"
   git tag -a v1.0.1 -m "Basalt Manager v1.0.1"
   git push origin main --tags
   ```
5. Create a GitHub Release for tag `v1.0.1` and attach:
   - `dist\BasaltManager-v1.0.1-win64-portable.exe`
   - `dist\SHA256SUMS.txt`
