"""High-level updater helpers wrapping UpdateDeliveryService and AppUpdateManager."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import List, Optional

from core import config as app_config
from services.app_updates import APP_EXE_NAME, LAUNCHER_EXE_NAME, AppUpdateManager
from services.update_delivery import UpdateCandidate, UpdateDeliveryService

logger = logging.getLogger("updater")


def check_for_app_update(
    install_root: Optional[Path] = None,
    current_version: Optional[str] = None,
    auto_precache_delta: bool = True,
) -> Optional[UpdateCandidate]:
    """Query configured update sources and optionally pre-cache tiny .mpdelta patches."""
    root = Path(install_root or app_config.resolve_install_root()).resolve()
    version = str(current_version or app_config.CURRENT_VERSION).strip()
    delivery = UpdateDeliveryService(root, current_version=version)
    candidate = delivery.check_for_updates()
    if candidate is None:
        return None

    if (
        auto_precache_delta
        and candidate.is_delta
        and not os.environ.get("PYTEST_CURRENT_TEST")
        and "pytest" not in sys.modules
    ):
        try:
            cfg = delivery.load_sources_configuration()
            if cfg.get("auto_download", True):
                cached = delivery.download_package(candidate)
                delivery.write_pending_update_marker(candidate, cached)
        except Exception as exc:
            logger.debug("Background delta pre-cache skipped: %s", exc)
    return candidate


def resolve_relaunch_command(install_root: Path, wait_pid: int) -> Optional[List[str]]:
    """Build deterministic relaunch command using --wait-for-pid (never PowerShell/VBS)."""
    root = Path(install_root).resolve()
    wait_args = ["--wait-for-pid", str(int(wait_pid))]

    launcher_exe = root / LAUNCHER_EXE_NAME
    if launcher_exe.is_file():
        return [str(launcher_exe)] + wait_args

    launcher_py = root / "USBSoftManager_Launcher.py"
    if launcher_py.is_file() and not getattr(sys, "frozen", False):
        return [sys.executable, str(launcher_py)] + wait_args

    mgr = AppUpdateManager(root)
    state = mgr.get_current_state()
    entry_rel = str(state.get("entrypoint") or "").strip()
    if entry_rel:
        entry_path = (root / entry_rel).resolve()
        if entry_path.is_file() and entry_path.suffix.lower() == ".exe":
            return [str(entry_path)] + wait_args

    fallback_exe = root / "apps" / mgr.get_active_version() / APP_EXE_NAME
    if fallback_exe.is_file():
        return [str(fallback_exe)] + wait_args
    return None
