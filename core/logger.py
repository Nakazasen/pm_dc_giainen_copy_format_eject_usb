"""Thread-safe application logging and PyInstaller resource lookup."""

from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
import threading
import traceback
from datetime import datetime

from core.config import LOG_DIR, PROJECT_ROOT

_LOG_LOCK = threading.Lock()


def write_log(message: str, error: bool = False) -> None:
    """Append a UTF-8 timestamped entry to the daily log file."""
    try:
        with _LOG_LOCK:
            os.makedirs(LOG_DIR, exist_ok=True)
            log_file = os.path.join(LOG_DIR, f"app_{datetime.now().strftime('%Y%m%d')}.txt")
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            with open(log_file, "a", encoding="utf-8") as f:
                if error:
                    f.write(f"[ERROR] {timestamp}: {message}\n")
                    tb = traceback.format_exc()
                    if tb and "NoneType: None" not in tb:
                        f.write(f"Traceback: {tb}\n")
                else:
                    f.write(f"[INFO] {timestamp}: {message}\n")
    except Exception:
        pass


def cleanup_mei_folder() -> None:
    """Delete PyInstaller onefile _MEIPASS folder only if it sits inside system TEMP."""
    from core import config

    target = config.mei_path
    if not target or not os.path.exists(target):
        return
    try:
        temp_dir = os.path.abspath(tempfile.gettempdir()).lower()
        target_abs = os.path.abspath(target).lower()
        if target_abs.startswith(temp_dir):
            shutil.rmtree(target, ignore_errors=True)
    except Exception as exc:
        write_log(f"Error cleaning MEI folder: {exc}", error=True)


atexit.register(cleanup_mei_folder)


def get_resource_path(relative_path: str) -> str | None:
    """Locate bundled or project resource file across frozen and source runs."""
    candidates: list[str] = []
    if hasattr(sys, "_MEIPASS"):
        meipass = getattr(sys, "_MEIPASS")
        candidates.append(os.path.join(meipass, relative_path))
        candidates.append(os.path.join(meipass, "icon", relative_path))
    candidates.append(os.path.join(PROJECT_ROOT, relative_path))
    candidates.append(os.path.join(PROJECT_ROOT, "icon", relative_path))
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None
