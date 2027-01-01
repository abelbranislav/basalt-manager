# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

block_cipher = None
root = Path.cwd()
ver_file = root / "VERSION"
version = ver_file.read_text(encoding="utf-8").strip().lstrip("v") if ver_file.exists() else "1.0.0"
version_info_path = str(root / "version_info.txt") if (root / "version_info.txt").exists() else None
icon_file = root / "assets" / "basalt_manager.ico"
datas = [(str(icon_file), "assets")] if icon_file.exists() else []
icon_path = str(icon_file) if icon_file.exists() else None

a = Analysis(
    ["basalt_manager.pyw"],
    pathex=[str(root)],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["numpy", "PIL", "pytest", "yaml", "pypdf", "scipy", "matplotlib", "pandas"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name=f"BasaltManager-v{version}-win64-portable",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version=version_info_path,
    icon=icon_path,
)
