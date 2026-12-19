"""Main role-routed PyQt5 window with WM_DEVICECHANGE USB hub hot-plug detection."""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path
from typing import Optional

from PyQt5.QtCore import QTimer, QUrl
from PyQt5.QtGui import QDesktopServices, QFont, QIcon, QKeySequence
from PyQt5.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QShortcut,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.auth_roster import RosterManager, UserProfile
from core.config import CURRENT_VERSION, PROJECT_ROOT, SHARED_APP_DATA_DIR, resolve_install_root
from core.i18n import LANG_CODES, LANG_LABELS, tr
from core.logger import get_resource_path
from core.machine_catalog import MachineCatalog
from core.worker import TaskWorker
from gui.check_usb_view import CheckUsbView
from gui.copy_usb_view import CopyUsbView
from gui.dialogs import HistoryDialog
from gui.theme import BASE_STYLESHEET
from gui.update_dialog import UpdateDialog
from services.app_updates import AppUpdateManager
from services.history_store import HistoryStore
from services.outlook_notifier import OutlookNotifier
from services.update_delivery import UpdateCandidate, UpdateDeliveryService
from services.updater import check_for_app_update

WM_DEVICECHANGE = 0x0219
DBT_DEVICEARRIVAL = 0x8000
DBT_DEVICEREMOVECOMPLETE = 0x8004


class MainWindow(QMainWindow):
    """Top-level window automatically displaying the right view per employee role."""

    @staticmethod
    def resolve_user_guide_path() -> Optional[Path]:
        """Locate offline interactive HUONG_DAN_SU_DUNG.html across frozen, install, and NAS paths."""
        candidates: list[Path] = []
        if hasattr(sys, "_MEIPASS"):
            candidates.append(Path(getattr(sys, "_MEIPASS")) / "docs" / "HUONG_DAN_SU_DUNG.html")
        if getattr(sys, "frozen", False):
            exe_dir = Path(sys.executable).resolve().parent
            candidates.append(exe_dir / "_internal" / "docs" / "HUONG_DAN_SU_DUNG.html")
            candidates.append(exe_dir / "docs" / "HUONG_DAN_SU_DUNG.html")
        candidates.append(resolve_install_root() / "docs" / "HUONG_DAN_SU_DUNG.html")
        candidates.append(Path(PROJECT_ROOT) / "docs" / "HUONG_DAN_SU_DUNG.html")
        if SHARED_APP_DATA_DIR:
            candidates.append(Path(SHARED_APP_DATA_DIR) / "HUONG_DAN_SU_DUNG.html")
        for cand in candidates:
            try:
                if cand.is_file():
                    return cand
            except OSError:
                continue
        return None

    def __init__(
        self,
        *,
        roster_manager: Optional[RosterManager] = None,
        machine_catalog: Optional[MachineCatalog] = None,
        history_store: Optional[HistoryStore] = None,
        outlook_notifier: Optional[OutlookNotifier] = None,
        windows_username_override: Optional[str] = None,
        check_updates: bool = True,
    ) -> None:
        super().__init__()
        self.lang = "vi"
        self._windows_username_override = windows_username_override
        self.roster_manager = roster_manager or RosterManager()
        self.roster_manager.ensure_loaded()
        if machine_catalog is not None:
            self.machine_catalog = machine_catalog
        elif roster_manager is None:
            self.machine_catalog = MachineCatalog()
        else:
            self.machine_catalog = MachineCatalog(dict_excel_path="", cache_file="", warning_soft_root="")
        self.machine_catalog.ensure_loaded()
        self.user: UserProfile = self.roster_manager.resolve_current_user(windows_username_override)
        self.history_store = history_store or HistoryStore()
        self.outlook_notifier = outlook_notifier or OutlookNotifier()

        self.copy_view: Optional[CopyUsbView] = None
        self.check_view: Optional[CheckUsbView] = None
        self.unregistered_banner: Optional[QLabel] = None
        self._mode_btn_layout: Optional[QHBoxLayout] = None
        self.mode_copy_btn: Optional[QPushButton] = None
        self.mode_check_btn: Optional[QPushButton] = None
        self._update_worker: Optional[TaskWorker] = None
        self._mail_worker: Optional[TaskWorker] = None
        self._pending_candidate: Optional[UpdateCandidate] = None
        self._prompted_update_version: Optional[str] = None
        self._manual_update_check = False

        # Debounce Windows USB hot-plug notifications so hub bursts refresh cleanly once
        self._hotplug_timer = QTimer(self)
        self._hotplug_timer.setSingleShot(True)
        self._hotplug_timer.setInterval(400)
        self._hotplug_timer.timeout.connect(self._refresh_active_usb_lists)

        self._update_poll_timer = QTimer(self)
        self._update_poll_timer.setInterval(30 * 60 * 1000)
        self._update_poll_timer.timeout.connect(lambda: self._check_updates_async(manual=False))

        self.setStyleSheet(BASE_STYLESHEET)
        self.resize(1240, 780)
        icon_path = get_resource_path("pmusb.ico")
        if icon_path:
            self.setWindowIcon(QIcon(icon_path))

        self._build_ui()
        self.retranslate_ui()
        self._help_shortcut = QShortcut(QKeySequence("F1"), self)
        self._help_shortcut.activated.connect(self.open_user_guide)

        if check_updates:
            QTimer.singleShot(1200, lambda: self._check_updates_async(manual=False))
            QTimer.singleShot(2500, self._flush_pending_mails_async)
            self._update_poll_timer.start()

    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("rootBg")
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(10)

        # Header bar
        header = QHBoxLayout()
        self.user_label = QLabel()
        self.user_label.setFont(QFont("Segoe UI", 10, QFont.Bold))
        header.addWidget(self.user_label)

        header.addStretch()

        self._mode_btn_layout = QHBoxLayout()
        header.addLayout(self._mode_btn_layout)

        self.sync_roster_btn = QPushButton()
        self.sync_roster_btn.clicked.connect(self._sync_roster)
        self.history_btn = QPushButton()
        self.history_btn.clicked.connect(lambda: HistoryDialog(self.history_store, self, self.lang).exec_())
        self.check_update_btn = QPushButton()
        self.check_update_btn.clicked.connect(self._on_check_update_clicked)
        self.help_btn = QPushButton()
        self.help_btn.setObjectName("helpBtn")
        self.help_btn.clicked.connect(self.open_user_guide)
        header.addWidget(self.sync_roster_btn)
        header.addWidget(self.history_btn)
        header.addWidget(self.check_update_btn)
        header.addWidget(self.help_btn)

        self.lang_label = QLabel()
        self.lang_combo = QComboBox()
        self.lang_combo.addItems(LANG_LABELS)
        self.lang_combo.currentIndexChanged.connect(self._on_lang_changed)
        header.addWidget(self.lang_label)
        header.addWidget(self.lang_combo)
        outer.addLayout(header)

        self.unregistered_banner = QLabel(tr(self.lang, "unregistered_banner"))
        self.unregistered_banner.setStyleSheet(
            "background:#FEF3C7; color:#92400E; border:1px solid #F59E0B; "
            "border-radius:6px; padding:8px; font-weight:600;"
        )
        self.unregistered_banner.setVisible(not self.user.is_registered)
        outer.addWidget(self.unregistered_banner)

        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)
        self._populate_role_views()

    def _populate_role_views(self) -> None:
        """Build or rebuild active role view(s) and ADMIN mode switcher buttons."""
        while self.stack.count():
            old_w = self.stack.widget(0)
            self.stack.removeWidget(old_w)
            old_w.deleteLater()
        self.copy_view = None
        self.check_view = None

        if self._mode_btn_layout is not None:
            while self._mode_btn_layout.count():
                item = self._mode_btn_layout.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.deleteLater()
        self.mode_copy_btn = None
        self.mode_check_btn = None

        if self.user.role == "ADMIN":
            if self._mode_btn_layout is not None:
                self.mode_copy_btn = QPushButton()
                self.mode_check_btn = QPushButton()
                self.mode_copy_btn.clicked.connect(lambda: self._switch_mode(0))
                self.mode_check_btn.clicked.connect(lambda: self._switch_mode(1))
                self._mode_btn_layout.addWidget(self.mode_copy_btn)
                self._mode_btn_layout.addWidget(self.mode_check_btn)
            self.copy_view = CopyUsbView(
                user=self.user,
                roster_manager=self.roster_manager,
                history_store=self.history_store,
                outlook_notifier=self.outlook_notifier,
                machine_catalog=self.machine_catalog,
                lang=self.lang,
            )
            self.check_view = CheckUsbView(
                user=self.user,
                history_store=self.history_store,
                lang=self.lang,
            )
            self.stack.addWidget(self.copy_view)
            self.stack.addWidget(self.check_view)
            self._switch_mode(0)
        elif self.user.role == "TECH":
            self.copy_view = CopyUsbView(
                user=self.user,
                roster_manager=self.roster_manager,
                history_store=self.history_store,
                outlook_notifier=self.outlook_notifier,
                machine_catalog=self.machine_catalog,
                lang=self.lang,
            )
            self.stack.addWidget(self.copy_view)
        else:
            # OFFICE or unregistered account -> strictly read-only CheckUsbView
            self.check_view = CheckUsbView(
                user=self.user,
                history_store=self.history_store,
                lang=self.lang,
            )
            self.stack.addWidget(self.check_view)

    def _switch_mode(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        if self.mode_copy_btn and self.mode_check_btn:
            self.mode_copy_btn.setObjectName("modeBtnActiveTech" if index == 0 else "")
            self.mode_check_btn.setObjectName("modeBtnActiveOffice" if index == 1 else "")
            self.mode_copy_btn.style().unpolish(self.mode_copy_btn)
            self.mode_copy_btn.style().polish(self.mode_copy_btn)
            self.mode_check_btn.style().unpolish(self.mode_check_btn)
            self.mode_check_btn.style().polish(self.mode_check_btn)

    def _on_lang_changed(self, idx: int) -> None:
        if 0 <= idx < len(LANG_CODES):
            self.lang = LANG_CODES[idx]
            self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.setWindowTitle(f"{tr(self.lang, 'app_title')} - v{CURRENT_VERSION}")
        role_txt = {"ADMIN": "Admin", "TECH": "Kỹ thuật", "OFFICE": "Quản lý KTCT"}.get(self.user.role, self.user.role)
        self.user_label.setText(f"{self.user.full_name} ({self.user.employee_code}) | {self.user.section} [{role_txt}]")
        if self.mode_copy_btn and self.mode_check_btn:
            self.mode_copy_btn.setText(tr(self.lang, "mode_copy"))
            self.mode_check_btn.setText(tr(self.lang, "mode_check"))
        self.sync_roster_btn.setText(tr(self.lang, "btn_sync_roster"))
        self.sync_roster_btn.setToolTip(tr(self.lang, "tip_sync_roster"))
        self.history_btn.setText(tr(self.lang, "btn_history"))
        self.history_btn.setToolTip(tr(self.lang, "tip_history"))
        self.help_btn.setText(tr(self.lang, "btn_help"))
        self.help_btn.setToolTip(tr(self.lang, "tip_help"))
        self.check_update_btn.setToolTip(tr(self.lang, "tip_check_update"))
        self._refresh_update_button_text()
        if self.unregistered_banner is not None:
            self.unregistered_banner.setText(tr(self.lang, "unregistered_banner"))
            self.unregistered_banner.setVisible(not self.user.is_registered)
        self.lang_label.setText(tr(self.lang, "lang_label"))
        if self.copy_view:
            self.copy_view.retranslate_ui(self.lang)
        if self.check_view:
            self.check_view.retranslate_ui(self.lang)

    def open_user_guide(self) -> None:
        """Open standalone interactive HTML5 user guide synced to active UI language and role."""
        guide_path = self.resolve_user_guide_path()
        if guide_path is None:
            expected = Path(PROJECT_ROOT) / "docs" / "HUONG_DAN_SU_DUNG.html"
            QMessageBox.information(
                self,
                tr(self.lang, "btn_help"),
                tr(self.lang, "help_missing_msg").format(path=expected),
            )
            return
        url = QUrl.fromLocalFile(str(guide_path))
        url.setQuery(f"lang={self.lang}&role={self.user.role.lower()}")
        url.setFragment(self.lang)
        if not QDesktopServices.openUrl(url):
            try:
                if sys.platform == "win32":
                    os.startfile(str(guide_path))  # type: ignore[attr-defined]
            except Exception as exc:
                QMessageBox.warning(self, tr(self.lang, "msg_warn"), str(exc))

    def _sync_roster(self) -> None:
        ok, msg = self.roster_manager.sync_from_excel()
        if self.machine_catalog and self.machine_catalog.dict_excel_path:
            _, mc_msg = self.machine_catalog.sync_from_excel()
            if mc_msg:
                msg = f"{msg}\n{mc_msg}"
        if ok:
            old_role = self.user.role
            self.user = self.roster_manager.resolve_current_user(self._windows_username_override)
            if self.user.role != old_role and not self.is_usb_busy():
                self._populate_role_views()
            else:
                if self.copy_view:
                    self.copy_view.user = self.user
                    self.copy_view.reload_machines()
                if self.check_view:
                    self.check_view.user = self.user
                    self.check_view.reload_machines()
            self.retranslate_ui()
            QMessageBox.information(self, tr(self.lang, "msg_info"), msg)
        else:
            QMessageBox.warning(self, tr(self.lang, "msg_warn"), msg)

    def _refresh_active_usb_lists(self) -> None:
        if self.is_usb_busy():
            self._hotplug_timer.start(800)
            return
        if self.copy_view:
            self.copy_view.refresh_usb_list()
        if self.check_view:
            self.check_view.refresh_usb_list()

    def nativeEvent(self, eventType, message):
        """Auto-detect USB hub insertions/removals via Win32 WM_DEVICECHANGE."""
        if sys.platform == "win32" and eventType == b"windows_generic_MSG" and message:
            try:
                msg = ctypes.wintypes.MSG.from_address(int(message))
                if msg.message == WM_DEVICECHANGE and msg.wParam in (DBT_DEVICEARRIVAL, DBT_DEVICEREMOVECOMPLETE):
                    self._hotplug_timer.start()
            except Exception:
                pass
        return super().nativeEvent(eventType, message)

    def is_usb_busy(self) -> bool:
        """Return True while any USB Format/Copy/Verify/Eject or background compare/search worker is running."""
        for view in (self.copy_view, self.check_view):
            if view is None:
                continue
            for attr in ("_worker", "_aux_worker"):
                worker = getattr(view, attr, None)
                if worker is not None and worker.isRunning():
                    return True
        return False

    def _refresh_update_button_text(self) -> None:
        if self._pending_candidate is not None:
            self.check_update_btn.setText(
                tr(self.lang, "btn_update_ready").format(version=self._pending_candidate.version)
            )
            self.check_update_btn.setStyleSheet(
                "background-color: #16A34A; color: #FFFFFF; font-weight: bold; "
                "padding: 5px 10px; border-radius: 5px;"
            )
        else:
            self.check_update_btn.setText(tr(self.lang, "btn_check_update"))
            self.check_update_btn.setStyleSheet("")

    def _on_check_update_clicked(self) -> None:
        if self._pending_candidate is not None:
            self._open_update_dialog(self._pending_candidate)
            return
        self._check_updates_async(manual=True)

    def _open_update_dialog(self, candidate: UpdateCandidate) -> None:
        install_root = resolve_install_root()
        delivery = UpdateDeliveryService(install_root, current_version=CURRENT_VERSION)
        manager = AppUpdateManager(install_root)
        dlg = UpdateDialog(
            parent=self,
            candidate=candidate,
            current_version=CURRENT_VERSION,
            delivery_service=delivery,
            update_manager=manager,
            lang=self.lang,
        )
        dlg.exec_()

    def _check_updates_async(self, manual: bool = False) -> None:
        if self._update_worker is not None and self._update_worker.isRunning():
            return
        self._manual_update_check = manual
        self._update_worker = TaskWorker(check_for_app_update)
        self._update_worker.finished_ok.connect(self._on_update_found)
        self._update_worker.start()

    def _on_update_found(self, candidate: Optional[UpdateCandidate]) -> None:
        manual = self._manual_update_check
        self._manual_update_check = False
        if not candidate:
            self._pending_candidate = None
            self._refresh_update_button_text()
            if manual:
                QMessageBox.information(
                    self,
                    tr(self.lang, "update_title"),
                    tr(self.lang, "update_up_to_date").format(version=CURRENT_VERSION),
                )
            return

        self._pending_candidate = candidate
        self._refresh_update_button_text()
        if manual or (
            self._prompted_update_version != candidate.version and not self.is_usb_busy()
        ):
            self._prompted_update_version = candidate.version
            self._open_update_dialog(candidate)

    def closeEvent(self, event) -> None:
        if self.is_usb_busy():
            QMessageBox.warning(
                self,
                tr(self.lang, "msg_warn"),
                tr(self.lang, "close_usb_busy_warn"),
            )
            event.ignore()
            return
        self._update_poll_timer.stop()
        super().closeEvent(event)

    def _flush_pending_mails_async(self) -> None:
        self._mail_worker = TaskWorker(self.outlook_notifier.flush_pending_mails)
        self._mail_worker.start()
