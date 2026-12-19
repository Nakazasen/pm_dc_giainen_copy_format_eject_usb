"""Desktop entry point for USB Software Manager v7.0."""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _ensure_stdio_streams() -> None:
    """Keep stdout/stderr valid when running as a windowless console=False executable."""
    for s_name in ("stdout", "stderr"):
        if getattr(sys, s_name, None) is None:
            try:
                setattr(sys, s_name, open(os.devnull, "w", encoding="utf-8", errors="replace"))
            except OSError:
                pass


def _parse_wait_for_pid(argv: list[str]) -> tuple[int | None, list[str]]:
    wait_pid: int | None = None
    filtered: list[str] = []
    idx = 0
    while idx < len(argv):
        arg = argv[idx]
        if arg == "--wait-for-pid" and idx + 1 < len(argv):
            raw = argv[idx + 1].strip()
            if raw.isdigit():
                wait_pid = int(raw)
            idx += 2
            continue
        if arg.startswith("--wait-for-pid="):
            raw = arg.split("=", 1)[1].strip()
            if raw.isdigit():
                wait_pid = int(raw)
            idx += 1
            continue
        filtered.append(arg)
        idx += 1
    return wait_pid, filtered


def _wait_for_pid_exit(pid: int, timeout_sec: float = 15.0) -> None:
    if pid <= 0 or pid == os.getpid():
        return
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            kernel32.WaitForSingleObject.restype = wintypes.DWORD
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            handle = kernel32.OpenProcess(0x00100000, False, int(pid))
            if not handle:
                return
            try:
                kernel32.WaitForSingleObject(handle, int(max(0.0, timeout_sec) * 1000))
            finally:
                kernel32.CloseHandle(handle)
            return
        except Exception:
            pass
    deadline = time.monotonic() + max(0.0, timeout_sec)
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            return
        time.sleep(0.1)


def run_health_check() -> int:
    """Validate bundled imports, SQLite storage, and roster loader in an isolated directory."""
    _ensure_stdio_streams()
    try:
        import openpyxl  # noqa: F401
        import sqlite3  # noqa: F401
        from PyQt5.QtWidgets import QApplication  # noqa: F401

        from core import config
        from core.auth_roster import RosterManager
        from gui.main_window import MainWindow  # noqa: F401
        from services.app_updates import AppUpdateManager  # noqa: F401
        from services.history_store import HistoryEntry, HistoryStore
        from services.update_delivery import UpdateDeliveryService  # noqa: F401
        from services.update_security import SafeArchiveExtractor  # noqa: F401

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            db_path = os.path.join(tmp_dir, "health_check.db")
            store = HistoryStore(local_db_path=db_path, shared_dir="")
            store.record(
                HistoryEntry(
                    action_type="HEALTH_CHECK",
                    employee_code="SYS",
                    full_name="Health Check",
                    section="SYSTEM",
                    machine_name="N/A",
                    software_list="N/A",
                    usb_drives="N/A",
                    result="OK",
                )
            )
            _ = store.list_recent(limit=5)
            roster = RosterManager(cache_file=os.path.join(tmp_dir, "roster.json"), excel_paths=[])
            _ = roster.resolve_current_user("health_check_user")

        print(f"[OK] USBSoftManager: Health check passed for version {config.CURRENT_VERSION}.")
        return 0
    except Exception as exc:
        print(f"[FAIL] USBSoftManager: Health check failed: {exc}", file=sys.stderr)
        return 1


def _schedule_post_startup_housekeeping(install_root: Path) -> None:
    """Sync upgraded root launcher and defer old apps/ pruning to a background daemon thread."""
    if not getattr(sys, "frozen", False) or os.environ.get("PYTEST_CURRENT_TEST"):
        return

    def _bg_worker() -> None:
        time.sleep(2.5)
        try:
            from services.app_updates import AppUpdateManager, sync_root_launcher_executable

            app_dir = Path(sys.executable).resolve().parent
            sync_root_launcher_executable(install_root, app_dir, create_if_missing=True)

            is_dev_repo = (install_root / ".git").exists() or (install_root / "USBSoftManager.spec").exists()
            if not is_dev_repo:
                AppUpdateManager(install_root).prune_old_versions()
        except Exception:
            pass

    threading.Thread(target=_bg_worker, name="usb-post-startup", daemon=True).start()


def main() -> int:
    _ensure_stdio_streams()
    wait_pid, args = _parse_wait_for_pid(sys.argv[1:])
    if "--health-check" in args:
        return run_health_check()

    if wait_pid is not None:
        _wait_for_pid_exit(wait_pid, timeout_sec=15.0)

    from PyQt5.QtGui import QFont
    from PyQt5.QtWidgets import QApplication, QMessageBox

    from core import config
    from core.logger import write_log
    from gui.main_window import MainWindow

    try:
        app = QApplication([sys.argv[0]] + args)
        app.setStyle("Fusion")
        app.setFont(QFont("Segoe UI", 9))

        if hasattr(sys, "_MEIPASS"):
            config.mei_path = getattr(sys, "_MEIPASS")
            write_log(f"Started frozen app v{config.CURRENT_VERSION} from {config.mei_path}")

        _schedule_post_startup_housekeeping(config.resolve_install_root())

        user_override = os.getenv("USB_SOFT_MOCK_USER") or None
        win = MainWindow(windows_username_override=user_override)
        win.show()
        return app.exec_()
    except Exception as exc:
        write_log(f"Fatal startup error: {exc}", error=True)
        QMessageBox.critical(None, "Lỗi khởi động", str(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
