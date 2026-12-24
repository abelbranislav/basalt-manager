"""Generate PyInstaller Windows VSVersionInfo file from VERSION."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main() -> None:
    raw = (ROOT / "VERSION").read_text(encoding="utf-8").strip().lstrip("v")
    parts = [int(p) for p in raw.split(".")[:3]]
    while len(parts) < 4:
        parts.append(0)
    ver_tuple = tuple(parts[:4])
    ver_str = ".".join(str(p) for p in parts[:3])

    content = f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={ver_tuple},
    prodvers={ver_tuple},
    mask=0x3F,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo(
      [
        StringTable(
          '040904B0',
          [
            StringStruct('CompanyName', 'Basalt Manager Contributors'),
            StringStruct('FileDescription', 'Basalt Manager - Portable GUI Launcher for Basalt'),
            StringStruct('FileVersion', '{ver_str}'),
            StringStruct('InternalName', 'BasaltManager'),
            StringStruct('LegalCopyright', 'Copyright (c) 2026 Basalt Manager Contributors (MIT License)'),
            StringStruct('OriginalFilename', 'BasaltManager.exe'),
            StringStruct('ProductName', 'Basalt Manager'),
            StringStruct('ProductVersion', '{ver_str}')
          ]
        )
      ]
    ),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
    (ROOT / "version_info.txt").write_text(content, encoding="utf-8")
    print(f"Generated version_info.txt for v{ver_str}")


if __name__ == "__main__":
    main()
