# -*- mode: python ; coding: utf-8 -*-
# Lean PyQt5 desktop build (no Tkinter, no Selenium, upx=False for corporate EDR hygiene)

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=[('icon/pmusb.ico', '.'), ('icon/compare_soft.ico', '.')],
    hiddenimports=['win32com.client', 'openpyxl'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', '_tkinter', 'selenium', 'webdriver_manager', 'pyautogui', 'pyperclip'],
    noarchive=True,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='USBSoftManager_ver7.0.0',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['icon\\pmusb.ico'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='USBSoftManager_ver7.0.0',
)
