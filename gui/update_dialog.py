"""PyQt5 dialog for reviewing, downloading (.mpdelta/.mpupdate), verifying, and applying updates."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
from typing import Optional

from PyQt5.QtCore import QThread, pyqtSignal, pyqtSlot
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr
from services.app_updates import AppUpdateManager
from services.update_delivery import UpdateCandidate, UpdateDeliveryService
from services.updater import resolve_relaunch_command

logger = logging.getLogger("update_dialog")

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)


class UpdateWorker(QThread):
    """Non-blocking background worker downloading and installing verified update packages."""

    progress_signal = pyqtSignal(int, int)
    status_signal = pyqtSignal(str)
    finished_signal = pyqtSignal(bool, str)

    def __init__(
        self,
        delivery_service: UpdateDeliveryService,
        update_manager: AppUpdateManager,
        candidate: UpdateCandidate,
        lang: str = "vi",
    ) -> None:
        super().__init__()
        self.delivery_service = delivery_service
        self.update_manager = update_manager
        self.candidate = candidate
        self.lang = lang

    def run(self) -> None:
        try:
            self.status_signal.emit(tr(self.lang, "update_status_downloading"))

            def _on_progress(copied: int, total: int) -> None:
                self.progress_signal.emit(int(copied), int(total))

            cached_pkg = self.delivery_service.download_package(
                self.candidate, progress_callback=_on_progress
            )
            self.status_signal.emit(tr(self.lang, "update_status_verifying"))
            try:
                self.update_manager.install_update_package(cached_pkg)
            except Exception as delta_exc:
                if self.candidate.is_delta and self.candidate.fallback_package_name:
                    logger.warning(
                        "Delta install failed (%s); falling back to %s",
                        delta_exc,
                        self.candidate.fallback_package_name,
                    )
                    self.status_signal.emit(tr(self.lang, "update_status_fallback"))
                    full_pkg = self.delivery_service.download_fallback_package(
                        self.candidate, progress_callback=_on_progress
                    )
                    self.status_signal.emit(tr(self.lang, "update_status_verifying"))
                    self.update_manager.install_update_package(full_pkg)
                else:
                    raise

            self.delivery_service.clear_pending_update_marker()
            msg = tr(self.lang, "update_status_done").format(version=self.candidate.version)
            self.status_signal.emit(msg)
            self.finished_signal.emit(True, msg)
        except Exception as exc:
            logger.error("Update worker failed: %s", exc)
            err_txt = str(exc)
            self.status_signal.emit(err_txt)
            self.finished_signal.emit(False, err_txt)


class UpdateDialog(QDialog):
    """Modal update dialog displaying release notes, delta size, progress, and safe restart."""

    def __init__(
        self,
        parent: Optional[QWidget],
        candidate: UpdateCandidate,
        current_version: str,
        delivery_service: UpdateDeliveryService,
        update_manager: AppUpdateManager,
        lang: str = "vi",
    ) -> None:
        super().__init__(parent)
        self.candidate = candidate
        self.current_version = current_version
        self.delivery_service = delivery_service
        self.update_manager = update_manager
        self.lang = lang
        self.worker: Optional[UpdateWorker] = None
        self._state = "idle"  # idle | success | error

        self.setModal(True)
        self.resize(560, 440)
        self.setMinimumSize(460, 360)
        self._init_ui()
        self.retranslate_ui(lang)

    def _init_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(16, 16, 16, 16)

        header_card = QFrame()
        header_card.setStyleSheet(
            "QFrame { background-color: #F8FAFC; border: 1px solid #CBD5E1; border-radius: 6px; }"
            "QLabel { background: transparent; border: none; color: #0F172A; }"
        )
        card_layout = QVBoxLayout(header_card)
        card_layout.setContentsMargins(14, 12, 14, 12)
        card_layout.setSpacing(6)

        self.title_lbl = QLabel()
        self.title_lbl.setFont(QFont("Segoe UI", 12, QFont.Bold))
        self.title_lbl.setStyleSheet("color: #1D4ED8;")
        card_layout.addWidget(self.title_lbl)

        self.version_lbl = QLabel(
            f"<span style='color:#475569;'>v{self.current_version}</span>"
            f" &rarr; <b style='color:#15803D;'>v{self.candidate.version}</b>"
        )
        self.version_lbl.setFont(QFont("Segoe UI", 10))
        card_layout.addWidget(self.version_lbl)

        self.meta_lbl = QLabel()
        self.meta_lbl.setStyleSheet("color: #475569; font-size: 9pt;")
        card_layout.addWidget(self.meta_lbl)
        layout.addWidget(header_card)

        self.notes_lbl = QLabel()
        self.notes_lbl.setStyleSheet("font-weight: 600; color: #0F172A;")
        layout.addWidget(self.notes_lbl)

        self.notes_edit = QTextEdit()
        self.notes_edit.setReadOnly(True)
        layout.addWidget(self.notes_edit, 1)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(False)
        layout.addWidget(self.progress_bar)

        self.status_lbl = QLabel()
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setStyleSheet("color: #475569; font-style: italic;")
        layout.addWidget(self.status_lbl)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.btn_later = QPushButton()
        self.btn_later.clicked.connect(self.reject)
        btn_row.addWidget(self.btn_later)

        self.btn_action = QPushButton()
        self.btn_action.setStyleSheet(
            "background-color: #2563EB; color: #FFFFFF; font-weight: bold; "
            "padding: 6px 16px; border-radius: 4px;"
        )
        self.btn_action.clicked.connect(self._on_action_clicked)
        btn_row.addWidget(self.btn_action)
        layout.addLayout(btn_row)

    def _format_meta_text(self) -> str:
        size_mb = f"{self.candidate.package_size / (1024 * 1024):.2f}"
        if self.candidate.is_delta:
            return tr(self.lang, "update_meta_delta").format(
                size_mb=size_mb,
                changed=int(self.candidate.changed_files or 0),
            )
        return tr(self.lang, "update_meta_full").format(size_mb=size_mb)

    def retranslate_ui(self, lang: str) -> None:
        self.lang = lang
        self.setWindowTitle(tr(lang, "update_title"))
        self.title_lbl.setText(tr(lang, "update_header"))
        self.meta_lbl.setText(self._format_meta_text())
        self.notes_lbl.setText(tr(lang, "update_notes_lbl"))
        self.notes_edit.setPlainText(self.candidate.release_notes or tr(lang, "update_no_notes"))
        self.btn_later.setText(tr(lang, "update_btn_later"))
        if self._state == "success":
            self.btn_action.setText(tr(lang, "update_btn_restart"))
        elif self._state == "error":
            self.btn_action.setText(tr(lang, "update_btn_retry"))
        else:
            self.btn_action.setText(tr(lang, "update_btn_now"))
            if not self.progress_bar.isVisible():
                self.status_lbl.setText(tr(lang, "update_status_ready"))

    def reject(self) -> None:
        """If the user postpones a delta update, pre-cache it for next startup."""
        if (
            self._state == "idle"
            and self.candidate.is_delta
            and "PYTEST_CURRENT_TEST" not in os.environ
            and "pytest" not in sys.modules
        ):
            def _bg_cache() -> None:
                try:
                    cached = self.delivery_service.download_package(self.candidate)
                    self.delivery_service.write_pending_update_marker(self.candidate, cached)
                except Exception as exc:
                    logger.debug("Deferred delta cache skipped: %s", exc)

            threading.Thread(target=_bg_cache, daemon=True).start()
        super().reject()

    def _on_action_clicked(self) -> None:
        if self._state == "success":
            self._restart_app()
        else:
            self._start_update()

    def _start_update(self) -> None:
        self.btn_action.setEnabled(False)
        self.btn_later.setEnabled(False)
        self.progress_bar.setVisible(True)
        self.progress_bar.setValue(0)

        self.worker = UpdateWorker(
            self.delivery_service,
            self.update_manager,
            self.candidate,
            lang=self.lang,
        )
        self.worker.progress_signal.connect(self._on_progress)
        self.worker.status_signal.connect(self._on_status)
        self.worker.finished_signal.connect(self._on_finished)
        self.worker.start()

    @pyqtSlot(int, int)
    def _on_progress(self, copied: int, total: int) -> None:
        if total > 0:
            self.progress_bar.setValue(min(100, int((copied / total) * 100)))

    @pyqtSlot(str)
    def _on_status(self, msg: str) -> None:
        self.status_lbl.setText(msg)

    @pyqtSlot(bool, str)
    def _on_finished(self, success: bool, message: str) -> None:
        self.btn_later.setEnabled(True)
        self.btn_action.setEnabled(True)
        if success:
            self._state = "success"
            self.progress_bar.setValue(100)
            self.status_lbl.setText(message)
            self.status_lbl.setStyleSheet("color: #15803D; font-weight: bold;")
            self.btn_action.setText(tr(self.lang, "update_btn_restart"))
            self.btn_action.setStyleSheet(
                "background-color: #16A34A; color: #FFFFFF; font-weight: bold; "
                "padding: 6px 16px; border-radius: 4px;"
            )
        else:
            self._state = "error"
            self.status_lbl.setText(message)
            self.status_lbl.setStyleSheet("color: #B91C1C; font-weight: bold;")
            self.btn_action.setText(tr(self.lang, "update_btn_retry"))

    def _restart_app(self) -> None:
        parent_win = self.parentWidget()
        if parent_win is not None and hasattr(parent_win, "is_usb_busy") and parent_win.is_usb_busy():
            QMessageBox.warning(
                self,
                tr(self.lang, "msg_warn"),
                tr(self.lang, "update_usb_busy_warn"),
            )
            return

        install_root = self.update_manager.install_root
        try:
            self.update_manager.clean_staging_cache()
        except Exception:
            pass

        cmd = resolve_relaunch_command(install_root, os.getpid())
        if cmd:
            kwargs = {
                "cwd": str(install_root),
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
                "close_fds": True,
            }
            if sys.platform == "win32":
                kwargs["creationflags"] = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
            subprocess.Popen(cmd, **kwargs)

        try:
            self.close()
        except Exception:
            pass
        if parent_win is not None:
            try:
                parent_win.close()
            except Exception:
                pass

        for stream in (sys.stdout, sys.stderr):
            try:
                if stream is not None:
                    stream.flush()
            except Exception:
                pass

        if "PYTEST_CURRENT_TEST" not in os.environ and "pytest" not in sys.modules:
            os._exit(0)
        app = QApplication.instance()
        if app is not None:
            app.quit()
