"""Desktop entry point for USB Software Manager v7.0."""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import QApplication, QMessageBox

from core import config
from core.logger import write_log
from gui.main_window import MainWindow


def main() -> int:
    try:
        app = QApplication(sys.argv)
        app.setStyle("Fusion")
        app.setFont(QFont("Segoe UI", 9))

        if hasattr(sys, "_MEIPASS"):
            config.mei_path = getattr(sys, "_MEIPASS")
            write_log(f"Started frozen app from {config.mei_path}")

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
