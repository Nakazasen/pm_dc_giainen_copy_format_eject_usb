"""Background LAN SMB update checker using numeric tuple version comparison."""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
from typing import List, Optional, Tuple

from core.config import CURRENT_VERSION, UPDATE_FILE_PATTERN, UPDATE_FOLDERS, compare_versions
from core.logger import write_log

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def _probe_folder(folder: str, pattern: str) -> List[Tuple[str, str]]:
    found: List[Tuple[str, str]] = []
    if not os.path.isdir(folder):
        return found
    for f_path in glob.glob(os.path.join(folder, pattern)):
        name = os.path.basename(f_path)
        m = re.search(r"ver(\d+(?:\.\d+)*)", name, re.IGNORECASE)
        if m:
            found.append((m.group(1), f_path))
    return found


def find_newer_release(
    folders: Optional[List[str]] = None,
    pattern: str = UPDATE_FILE_PATTERN,
    current_version: str = CURRENT_VERSION,
    timeout_sec: float = 4.0,
) -> Optional[Tuple[str, str]]:
    """Return (newest_version, file_path) if a newer SMB release exists, else None."""
    targets = folders if folders is not None else UPDATE_FOLDERS
    if not targets:
        return None
    best_ver: Optional[str] = None
    best_path: Optional[str] = None
    for folder in targets:
        with ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(_probe_folder, folder, pattern)
            try:
                candidates = fut.result(timeout=max(3.5, timeout_sec))
            except FuturesTimeout:
                write_log(f"Update check timed out on {folder}")
                continue
            except Exception as exc:
                write_log(f"Update check failed on {folder}: {exc}", error=True)
                continue
        for ver_str, f_path in candidates:
            if best_ver is None or compare_versions(ver_str, best_ver):
                best_ver = ver_str
                best_path = f_path
    if best_ver and best_path and compare_versions(best_ver, current_version):
        return best_ver, best_path
    return None


def apply_update_frozen(new_file_path: str) -> None:
    """Replace the running frozen executable using a safe temporary batch handoff."""
    if not getattr(sys, "frozen", False):
        raise RuntimeError("Cập nhật tự động chỉ hoạt động trên file .exe đã đóng gói.")
    current_exe = sys.executable
    install_dir = os.path.dirname(current_exe)
    target_exe = os.path.join(install_dir, os.path.basename(new_file_path))
    temp_exe = os.path.join(install_dir, "Update_Temp.exe")
    shutil.copy2(new_file_path, temp_exe)
    bat_path = os.path.join(install_dir, "update_script.bat")
    with open(bat_path, "w", encoding="utf-8") as f:
        f.write("@echo off\n")
        f.write("chcp 65001 > nul\n")
        f.write("timeout /t 2 /nobreak > NUL\n")
        f.write(f'del "{current_exe}"\n')
        f.write(f'move "{temp_exe}" "{target_exe}"\n')
        f.write(f'start "" "{target_exe}"\n')
        f.write('(goto) 2>nul & del "%~f0"\n')
    subprocess.Popen(["cmd.exe", "/c", bat_path], creationflags=CREATE_NO_WINDOW)
