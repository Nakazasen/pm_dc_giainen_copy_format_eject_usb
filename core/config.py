"""Application configuration loaded from optional gitignored local JSON files."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, List, Tuple

APP_ID = "USBSoftManager"
APP_NAME = "Phần mềm Copy & Kiểm tra Soft USB"
APP_VERSION = "7.0.8"
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def resolve_install_root() -> Path:
    """Resolve stable install root across source runs and versioned apps/<ver>/ layouts."""
    env_root = os.environ.get("USB_SOFT_INSTALL_ROOT", "").strip()
    if env_root:
        return Path(env_root).resolve()
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        if exe_dir.parent.name.lower() == "apps":
            return exe_dir.parent.parent
        return exe_dir
    return Path(PROJECT_ROOT).resolve()


INSTALL_ROOT: str = str(resolve_install_root())

APPDATA_DIR = os.path.join(
    os.getenv("APPDATA") or tempfile.gettempdir(),
    "USB_Soft_Manager",
)
CACHE_DIR = os.path.join(APPDATA_DIR, "cache")
LOG_DIR = os.path.join(APPDATA_DIR, "logs")
LOCAL_HISTORY_DB = os.path.join(APPDATA_DIR, "usb_check_history.db")
PENDING_MAILS_FILE = os.path.join(CACHE_DIR, "pending_mails.json")
ROSTER_CACHE_FILE = os.path.join(CACHE_DIR, "roster_cache.json")
MACHINE_CACHE_FILE = os.path.join(CACHE_DIR, "machine_catalog_cache.json")


def _load_local_config() -> dict[str, Any]:
    """Merge optional local config from bundle, app dir, install root, project root, and AppData."""
    candidates: List[str] = []
    if hasattr(sys, "_MEIPASS"):
        candidates.append(os.path.join(getattr(sys, "_MEIPASS"), "config.local.json"))
    if getattr(sys, "frozen", False):
        candidates.append(os.path.join(os.path.dirname(sys.executable), "config.local.json"))
        candidates.append(os.path.join(str(resolve_install_root()), "config.local.json"))
    else:
        candidates.append(os.path.join(PROJECT_ROOT, "config.local.json"))
    candidates.append(os.path.join(APPDATA_DIR, "app_config.json"))

    seen: set[str] = set()
    merged: dict[str, Any] = {}
    for path in candidates:
        norm = os.path.normcase(os.path.abspath(path))
        if norm in seen:
            continue
        seen.add(norm)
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

ROSTER_EXCEL_PATHS: List[str] = [
    str(p) for p in (_LOCAL_CFG.get("roster_excel_paths") or []) if str(p).strip()
]
MACHINE_DICT_EXCEL_PATH: str = str(_LOCAL_CFG.get("machine_dict_excel_path") or "").strip()
WARNING_SOFT_ROOT: str = str(_LOCAL_CFG.get("warning_soft_root") or "").strip()
SHARED_APP_DATA_DIR: str = str(_LOCAL_CFG.get("shared_app_data_dir") or "").strip()
UPDATE_FOLDERS: List[str] = [
    str(p) for p in (_LOCAL_CFG.get("update_folders") or _LOCAL_CFG.get("copy_usb_update_folders") or []) if str(p).strip()
]
UPDATE_FILE_PATTERN = "USBSoftManager_ver*.exe"
BOX_SSO_URL: str = str(_LOCAL_CFG.get("box_sso_url") or "").strip()
BOX_MAIN_URL: str = str(_LOCAL_CFG.get("box_main_url") or "").strip()

mei_path: str | None = None


def parse_version_tuple(ver_str: str) -> Tuple[int, ...]:
    """Parse version string like '7.0.1' or '1.10' into an integer tuple."""
    if not ver_str:
        return (0,)
    nums = re.findall(r"\d+", str(ver_str))
    return tuple(int(n) for n in nums) if nums else (0,)


def compare_versions(ver1: str, ver2: str) -> bool:
    """Return True if ver1 is strictly newer than ver2 using numeric tuple comparison."""
    t1 = list(parse_version_tuple(ver1))
    t2 = list(parse_version_tuple(ver2))
    max_len = max(len(t1), len(t2))
    t1.extend([0] * (max_len - len(t1)))
    t2.extend([0] * (max_len - len(t2)))
    return tuple(t1) > tuple(t2)


def get_current_version() -> str:
    """Return version from release.json, frozen exe name, or APP_VERSION fallback."""
    candidates: List[Path] = []
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / "release.json")
        if hasattr(sys, "_MEIPASS"):
            candidates.append(Path(getattr(sys, "_MEIPASS")) / "release.json")
    else:
        candidates.append(Path(PROJECT_ROOT) / "release.json")

    for rel_file in candidates:
        if rel_file.is_file():
            try:
                data = json.loads(rel_file.read_text(encoding="utf-8"))
                ver = str(data.get("version") or "").strip() if isinstance(data, dict) else ""
                if ver:
                    return ver
            except Exception:
                continue

    try:
        if getattr(sys, "frozen", False):
            filename = os.path.basename(sys.executable)
            match = re.search(r"ver(\d+(?:\.\d+)*)", filename, re.IGNORECASE)
            if match:
                return match.group(1)
    except Exception:
        pass
    return APP_VERSION


CURRENT_VERSION = get_current_version()


def reload_config() -> dict[str, Any]:
    """Reload local configuration (useful in tests or after settings update)."""
    global _LOCAL_CFG, ROSTER_EXCEL_PATHS, MACHINE_DICT_EXCEL_PATH, WARNING_SOFT_ROOT
    global SHARED_APP_DATA_DIR, UPDATE_FOLDERS, BOX_SSO_URL, BOX_MAIN_URL
    global INSTALL_ROOT, CURRENT_VERSION
    INSTALL_ROOT = str(resolve_install_root())
    CURRENT_VERSION = get_current_version()
    _LOCAL_CFG = _load_local_config()
    ROSTER_EXCEL_PATHS = [
        str(p) for p in (_LOCAL_CFG.get("roster_excel_paths") or []) if str(p).strip()
    ]
    MACHINE_DICT_EXCEL_PATH = str(_LOCAL_CFG.get("machine_dict_excel_path") or "").strip()
    WARNING_SOFT_ROOT = str(_LOCAL_CFG.get("warning_soft_root") or "").strip()
    SHARED_APP_DATA_DIR = str(_LOCAL_CFG.get("shared_app_data_dir") or "").strip()
    UPDATE_FOLDERS = [
        str(p) for p in (_LOCAL_CFG.get("update_folders") or _LOCAL_CFG.get("copy_usb_update_folders") or []) if str(p).strip()
    ]
    BOX_SSO_URL = str(_LOCAL_CFG.get("box_sso_url") or "").strip()
    BOX_MAIN_URL = str(_LOCAL_CFG.get("box_main_url") or "").strip()
    return _LOCAL_CFG
