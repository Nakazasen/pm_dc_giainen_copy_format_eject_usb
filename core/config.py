import json
import sys
import os
import re

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_local_config():
    """Load optional local runtime config (ignored by git) and AppData override."""
    candidates = []
    if hasattr(sys, "_MEIPASS"):
        candidates.append(os.path.join(sys._MEIPASS, "config.local.json"))
    if getattr(sys, "frozen", False):
        candidates.append(os.path.join(os.path.dirname(sys.executable), "config.local.json"))
    candidates.append(os.path.join(PROJECT_ROOT, "config.local.json"))
    appdata = os.getenv("APPDATA")
    if appdata:
        candidates.append(os.path.join(appdata, "USB_Copy_Soft", "app_config.json"))

    merged = {}
    for path in candidates:
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    merged.update(data)
            except Exception:
                continue
    return merged


_LOCAL_CFG = _load_local_config()

UPDATE_FOLDERS = _LOCAL_CFG.get("copy_usb_update_folders", [])
UPDATE_FILE_PATTERN = "CopySoftUSB_new_ver*.exe"
BOX_SSO_URL = _LOCAL_CFG.get("box_sso_url", "")
BOX_MAIN_URL = _LOCAL_CFG.get("box_main_url", "")


def get_current_version():
    """Lấy version từ tên file exe đang chạy"""
    try:
        if not getattr(sys, "frozen", False):
            return "6.5"  # Version Dev

        filename = os.path.basename(sys.executable)
        match = re.search(r"ver(\d+(\.\d+)*)", filename, re.IGNORECASE)
        if match:
            return match.group(1)
    except Exception:
        pass
    return "UNKNOWN"


CURRENT_VERSION = get_current_version()
mei_path = None
