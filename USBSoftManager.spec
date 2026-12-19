# -*- mode: python ; coding: utf-8 -*-
# Lean PyQt5 desktop build (onedir, noarchive=True for small .mpdelta patches, upx=False for EDR)

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=[
        ('icon/pmusb.ico', '.'),
        ('icon/compare_soft.ico', '.'),
        ('release.json', '.'),
        ('update_sources.default.json', '.'),
        ('docs/HUONG_DAN_SU_DUNG.html', 'docs'),
    ],
    hiddenimports=[
        'win32com.client',
        'pythoncom',
        'pywintypes',
        'openpyxl',
        'services.update_security',
        'services.update_delivery',
        'services.app_updates',
        'pc0680_box_sync.inbox_sorter',
    ],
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
    name='USBSoftManager_App',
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
    name='USBSoftManager_App',
)
