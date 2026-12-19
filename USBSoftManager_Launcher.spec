# -*- mode: python ; coding: utf-8 -*-
# Lean onefile launcher (no Tkinter, no PyQt5, upx=False for corporate EDR hygiene)

from pathlib import Path

project_root = Path.cwd()
icon_path = project_root / "icon" / "pmusb.ico"

a = Analysis(
    [str(project_root / "scripts" / "update_launcher.py")],
    pathex=[str(project_root)],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "_tkinter",
        "PyQt5",
        "openpyxl",
        "selenium",
        "win32com",
        "pythoncom",
        "pywintypes",
        "pytest",
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="USBSoftManager_Launcher",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    icon=str(icon_path) if icon_path.is_file() else None,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
