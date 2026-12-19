"""Technician view enforcing the 4-step Format -> Copy -> Verify -> Safe Eject workflow."""

from __future__ import annotations

import os
from typing import Dict, List, Optional

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.auth_roster import RosterManager, UserProfile
from core.config import WARNING_SOFT_ROOT
from core.i18n import tr
from core.machine_catalog import MachineCatalog, discover_shipment_txt_files, list_machine_folders
from core.worker import TaskWorker
from gui.dialogs import AddMachineDialog, ResultBadgeDialog, UrgentCheckDialog, ZipExtractDialog
from services.file_manager import parse_software_list_text, read_software_list_file
from services.history_store import HistoryEntry, HistoryStore
from services.outlook_notifier import OutlookNotifier
from services.pipeline_service import (
    IndependentCheckResult,
    PipelineResult,
    run_copy_verify_eject_pipeline,
    run_independent_usb_check,
)
from services.usb_manager import USBDriveInfo, list_usb_drives


class CopyUsbView(QWidget):
    """Role view for engineering staff preparing USB drives on multi-port hubs."""

    def __init__(
        self,
        *,
        user: UserProfile,
        roster_manager: RosterManager,
        history_store: HistoryStore,
        outlook_notifier: OutlookNotifier,
        machine_catalog: Optional[MachineCatalog] = None,
        lang: str = "vi",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.user = user
        self.roster_manager = roster_manager
        self.history_store = history_store
        self.outlook_notifier = outlook_notifier
        self.machine_catalog = machine_catalog or MachineCatalog()
        self.lang = lang
        self._worker: Optional[TaskWorker] = None
        self._machine_paths: Dict[str, str] = {}
        self._connected_drives: List[USBDriveInfo] = []
        self._last_failed_drives: List[str] = []
        self._last_source_root: str = ""
        self._last_software_list: List[str] = []

        self._build_ui()
        self.retranslate_ui()
        self.reload_machines()
        self.refresh_usb_list()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(10)

        # Unplug safety banner
        self.safety_banner = QLabel()
        self.safety_banner.setAlignment(Qt.AlignCenter)
        self.safety_banner.setFont(QFont("Segoe UI", 11, QFont.Bold))
        self.safety_banner.setWordWrap(True)
        root.addWidget(self.safety_banner)
        self._set_banner("idle")

        # 4-step strip
        step_row = QHBoxLayout()
        self.step_labels: List[QLabel] = []
        for _ in range(4):
            lbl = QLabel()
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setStyleSheet(
                "background:#E2E8F0; color:#334155; border-radius:6px; padding:6px; font-weight:600;"
            )
            self.step_labels.append(lbl)
            step_row.addWidget(lbl)
        root.addLayout(step_row)

        body = QHBoxLayout()
        root.addLayout(body, 1)

        # Left panel: source & software list
        self.source_group = QGroupBox()
        left = QVBoxLayout(self.source_group)

        m_row = QHBoxLayout()
        self.lbl_machine = QLabel()
        self.machine_combo = QComboBox()
        self.machine_combo.currentIndexChanged.connect(self._on_machine_changed)
        m_row.addWidget(self.lbl_machine)
        m_row.addWidget(self.machine_combo, 1)
        self.add_machine_btn = QPushButton()
        self.add_machine_btn.clicked.connect(self._open_add_machine_dialog)
        m_row.addWidget(self.add_machine_btn)
        left.addLayout(m_row)

        c_row = QHBoxLayout()
        self.lbl_custom = QLabel()
        self.custom_source_edit = QLineEdit()
        self.browse_source_btn = QPushButton()
        self.browse_source_btn.clicked.connect(self._browse_custom_source)
        c_row.addWidget(self.lbl_custom)
        c_row.addWidget(self.custom_source_edit, 1)
        c_row.addWidget(self.browse_source_btn)
        left.addLayout(c_row)

        t_row = QHBoxLayout()
        self.lbl_txt = QLabel()
        self.shipment_combo = QComboBox()
        self.shipment_combo.currentIndexChanged.connect(self._on_shipment_selected)
        self.load_txt_btn = QPushButton()
        self.load_txt_btn.clicked.connect(self._load_txt_dialog)
        t_row.addWidget(self.lbl_txt)
        t_row.addWidget(self.shipment_combo, 1)
        t_row.addWidget(self.load_txt_btn)
        left.addLayout(t_row)

        self.software_edit = QTextEdit()
        self.software_edit.setMinimumHeight(140)
        left.addWidget(self.software_edit, 1)

        list_btns = QHBoxLayout()
        self.clear_list_btn = QPushButton()
        self.clear_list_btn.clicked.connect(self.software_edit.clear)
        self.extract_zip_btn = QPushButton()
        self.extract_zip_btn.setObjectName("extractZipBtn")
        self.extract_zip_btn.clicked.connect(self._open_extract_dialog)
        list_btns.addWidget(self.clear_list_btn)
        list_btns.addStretch()
        list_btns.addWidget(self.extract_zip_btn)
        left.addLayout(list_btns)

        body.addWidget(self.source_group, 5)

        # Right panel: connected USB hub table
        self.usb_group = QGroupBox()
        right = QVBoxLayout(self.usb_group)

        usb_tools = QHBoxLayout()
        self.select_all_chk = QCheckBox()
        self.select_all_chk.setChecked(True)
        self.select_all_chk.toggled.connect(self._toggle_all_usb)
        self.refresh_usb_btn = QPushButton()
        self.refresh_usb_btn.clicked.connect(self.refresh_usb_list)
        usb_tools.addWidget(self.select_all_chk)
        usb_tools.addStretch()
        usb_tools.addWidget(self.refresh_usb_btn)
        right.addLayout(usb_tools)

        self.usb_table = QTableWidget(0, 5)
        self.usb_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.usb_table.horizontalHeader().setStretchLastSection(True)
        self.usb_table.setEditTriggers(QTableWidget.NoEditTriggers)
        right.addWidget(self.usb_table, 1)

        self.auto_eject_chk = QCheckBox()
        self.auto_eject_chk.setChecked(True)
        self.hash_chk = QCheckBox()
        self.hash_chk.setChecked(True)
        right.addWidget(self.auto_eject_chk)
        right.addWidget(self.hash_chk)

        body.addWidget(self.usb_group, 5)

        # Progress bar & status
        prog_row = QHBoxLayout()
        self.progress_bar = QProgressBar()
        self.progress_bar.setValue(0)
        self.status_label = QLabel("")
        prog_row.addWidget(self.progress_bar, 1)
        prog_row.addWidget(self.status_label)
        root.addLayout(prog_row)

        # Action bar
        actions = QHBoxLayout()
        self.run_btn = QPushButton()
        self.run_btn.setObjectName("primaryTechBtn")
        self.run_btn.clicked.connect(lambda: self._start_pipeline(retry_only=False))

        self.retry_btn = QPushButton()
        self.retry_btn.setEnabled(False)
        self.retry_btn.clicked.connect(lambda: self._start_pipeline(retry_only=True))

        self.urgent_btn = QPushButton()
        self.urgent_btn.setObjectName("urgentBtn")
        self.urgent_btn.clicked.connect(self._open_urgent_check)

        actions.addWidget(self.run_btn, 3)
        actions.addWidget(self.retry_btn, 1)
        actions.addWidget(self.urgent_btn, 2)
        root.addLayout(actions)

    def _set_banner(self, mode: str) -> None:
        if mode == "busy":
            text = tr(self.lang, "banner_busy")
            style = "background:#DC2626; color:#FFFFFF; padding:10px; border-radius:8px;"
        elif mode == "safe":
            text = tr(self.lang, "banner_safe_eject")
            style = "background:#16A34A; color:#FFFFFF; padding:10px; border-radius:8px;"
        elif mode == "error":
            text = tr(self.lang, "banner_error")
            style = "background:#FEF2F2; color:#B91C1C; border:2px solid #DC2626; padding:10px; border-radius:8px;"
        else:
            text = tr(self.lang, "banner_idle")
            style = "background:#E0F2FE; color:#0369A1; border:1px solid #7DD3FC; padding:10px; border-radius:8px;"
        self.safety_banner.setText(text)
        self.safety_banner.setStyleSheet(style)

    def _highlight_step(self, active_step: int) -> None:
        for idx, lbl in enumerate(self.step_labels, start=1):
            if idx < active_step:
                lbl.setStyleSheet("background:#DCFCE7; color:#166534; border-radius:6px; padding:6px; font-weight:700;")
            elif idx == active_step:
                lbl.setStyleSheet("background:#0078D4; color:#FFFFFF; border-radius:6px; padding:6px; font-weight:700;")
            else:
                lbl.setStyleSheet("background:#E2E8F0; color:#334155; border-radius:6px; padding:6px; font-weight:600;")

    def retranslate_ui(self, lang: Optional[str] = None) -> None:
        if lang:
            self.lang = lang
        for idx, lbl in enumerate(self.step_labels, start=1):
            lbl.setText(tr(self.lang, f"step_{idx}"))
        self.source_group.setTitle(tr(self.lang, "group_source"))
        self.lbl_machine.setText(tr(self.lang, "lbl_machine"))
        self.add_machine_btn.setText(tr(self.lang, "btn_add_machine"))
        self.add_machine_btn.setToolTip(tr(self.lang, "tip_add_machine"))
        self.lbl_custom.setText(tr(self.lang, "lbl_custom_source"))
        self.lbl_txt.setText(tr(self.lang, "lbl_shipment_txt"))
        self.browse_source_btn.setText(tr(self.lang, "btn_browse"))
        self.load_txt_btn.setText(tr(self.lang, "btn_load_txt"))
        self.clear_list_btn.setText(tr(self.lang, "btn_clear_list"))
        self.extract_zip_btn.setText(tr(self.lang, "btn_extract_zip"))
        self.software_edit.setPlaceholderText(tr(self.lang, "soft_placeholder"))
        self.usb_group.setTitle(tr(self.lang, "group_usbs"))
        self.select_all_chk.setText(tr(self.lang, "btn_select_all_usb"))
        self.refresh_usb_btn.setText(tr(self.lang, "btn_refresh_usb"))
        self.usb_table.setHorizontalHeaderLabels([
            tr(self.lang, "col_drive"),
            tr(self.lang, "col_label"),
            tr(self.lang, "col_size"),
            tr(self.lang, "col_serial"),
            tr(self.lang, "col_status"),
        ])
        self.auto_eject_chk.setText(tr(self.lang, "chk_auto_eject"))
        self.hash_chk.setText(tr(self.lang, "chk_hash"))
        self.run_btn.setText(tr(self.lang, "btn_run_pipeline"))
        self.retry_btn.setText(tr(self.lang, "btn_retry_failed"))
        self.urgent_btn.setText(tr(self.lang, "btn_urgent_check"))
        self.machine_combo.setToolTip(tr(self.lang, "tip_machine"))
        self.custom_source_edit.setToolTip(tr(self.lang, "tip_custom_source"))
        self.shipment_combo.setToolTip(tr(self.lang, "tip_shipment_txt"))
        self.load_txt_btn.setToolTip(tr(self.lang, "tip_shipment_txt"))
        self.software_edit.setToolTip(tr(self.lang, "tip_software_edit"))
        self.extract_zip_btn.setToolTip(tr(self.lang, "tip_extract_zip"))
        self.usb_table.setToolTip(tr(self.lang, "tip_usb_table"))
        self.auto_eject_chk.setToolTip(tr(self.lang, "tip_auto_eject"))
        self.hash_chk.setToolTip(tr(self.lang, "tip_hash"))
        self.run_btn.setToolTip(tr(self.lang, "tip_run_pipeline"))
        self.retry_btn.setToolTip(tr(self.lang, "tip_retry_failed"))
        self.urgent_btn.setToolTip(tr(self.lang, "tip_urgent_check"))
        self._set_banner("idle")

    def reload_machines(self) -> None:
        self.machine_combo.blockSignals(True)
        self.machine_combo.clear()
        self._machine_paths.clear()
        if WARNING_SOFT_ROOT:
            try:
                folders = list_machine_folders(WARNING_SOFT_ROOT, self.user.assigned_machines)
                for name, full in folders:
                    self._machine_paths[name] = full
                    self.machine_combo.addItem(name, full)
            except PermissionError as exc:
                self.status_label.setText(str(exc).splitlines()[0])
            except OSError as exc:
                self.status_label.setText(str(exc).splitlines()[0])
        self.machine_combo.blockSignals(False)
        self._on_machine_changed()

    def _on_machine_changed(self) -> None:
        self.shipment_combo.blockSignals(True)
        self.shipment_combo.clear()
        self.shipment_combo.addItem("-- Chọn file .txt --", "")
        folder = self.machine_combo.currentData()
        if folder:
            try:
                for fp in discover_shipment_txt_files(folder):
                    rel = os.path.relpath(fp, folder)
                    self.shipment_combo.addItem(rel, fp)
            except PermissionError:
                pass
        self.shipment_combo.blockSignals(False)

    def _on_shipment_selected(self) -> None:
        fp = self.shipment_combo.currentData()
        if fp and os.path.isfile(fp):
            try:
                codes = read_software_list_file(fp)
                self.software_edit.setPlainText("\n".join(codes))
            except Exception as exc:
                QMessageBox.warning(self, tr(self.lang, "msg_warn"), str(exc))

    def _browse_custom_source(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr(self.lang, "lbl_custom_source"))
        if folder:
            self.custom_source_edit.setText(folder)

    def _load_txt_dialog(self) -> None:
        fp, _ = QFileDialog.getOpenFileName(
            self, tr(self.lang, "btn_load_txt"), "", "Text files (*.txt);;All files (*.*)"
        )
        if fp:
            try:
                codes = read_software_list_file(fp)
                self.software_edit.setPlainText("\n".join(codes))
            except Exception as exc:
                QMessageBox.critical(self, tr(self.lang, "msg_error"), str(exc))

    def _open_add_machine_dialog(self) -> None:
        if not WARNING_SOFT_ROOT:
            QMessageBox.warning(self, tr(self.lang, "msg_warn"), "Chưa cấu hình đường dẫn kho (WARNING) SOFT.")
            return
        dlg = AddMachineDialog(
            self,
            catalog=self.machine_catalog,
            warning_soft_root=WARNING_SOFT_ROOT,
            existing_machines=list(self._machine_paths.keys()),
            lang=self.lang,
        )
        if dlg.exec_() == QDialog.Accepted and dlg.registered_machine:
            self.reload_machines()
            idx = self.machine_combo.findText(dlg.registered_machine)
            if idx >= 0:
                self.machine_combo.setCurrentIndex(idx)

    def _open_extract_dialog(self) -> None:
        default_dir = self.custom_source_edit.text().strip() or (self.machine_combo.currentData() or "")
        dlg = ZipExtractDialog(
            self,
            default_dir=default_dir,
            warning_soft_root=WARNING_SOFT_ROOT,
            machine_names=list(self._machine_paths.keys()),
            catalog=self.machine_catalog,
            lang=self.lang,
        )
        if dlg.exec_() == QDialog.Accepted and dlg.autofill_selected and dlg.extracted_codes:
            self.reload_machines()
            if dlg.target_machine:
                idx = self.machine_combo.findText(dlg.target_machine)
                if idx >= 0:
                    self.machine_combo.setCurrentIndex(idx)
            self.software_edit.setPlainText("\n".join(dlg.extracted_codes))

    def refresh_usb_list(self) -> None:
        prev_state: Dict[tuple[str, str], tuple[Qt.CheckState, str, object]] = {}
        had_prior_rows = self.usb_table.rowCount() > 0
        for r in range(self.usb_table.rowCount()):
            d_it = self.usb_table.item(r, 0)
            s_it = self.usb_table.item(r, 3)
            st_it = self.usb_table.item(r, 4)
            if d_it is not None:
                key = (d_it.text().strip().upper(), s_it.text().strip() if s_it else "")
                prev_state[key] = (
                    d_it.checkState(),
                    st_it.text() if st_it else "",
                    st_it.foreground() if st_it else None,
                )

        try:
            self._connected_drives = list_usb_drives()
        except Exception as exc:
            self._connected_drives = []
            self.status_label.setText(f"Lỗi quét USB: {exc}")
        if not self._connected_drives:
            self.select_all_chk.blockSignals(True)
            self.select_all_chk.setChecked(True)
            self.select_all_chk.blockSignals(False)
        self.usb_table.setRowCount(len(self._connected_drives))
        check_all = self.select_all_chk.isChecked()
        for row, info in enumerate(self._connected_drives):
            key = (info.drive.strip().upper(), info.volume_serial.strip())
            chk_item = QTableWidgetItem(info.drive)
            chk_item.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            if key in prev_state:
                prev_chk, prev_txt, prev_fg = prev_state[key]
                chk_item.setCheckState(prev_chk)
                st_item = QTableWidgetItem(prev_txt or "Sẵn sàng")
                if prev_fg is not None:
                    st_item.setForeground(prev_fg)
            else:
                auto_check = had_prior_rows or bool(self._last_failed_drives) or check_all
                chk_item.setCheckState(Qt.Checked if auto_check else Qt.Unchecked)
                st_item = QTableWidgetItem("Sẵn sàng")
            self.usb_table.setItem(row, 0, chk_item)
            self.usb_table.setItem(row, 1, QTableWidgetItem(info.label))
            self.usb_table.setItem(row, 2, QTableWidgetItem(info.size_display))
            self.usb_table.setItem(row, 3, QTableWidgetItem(info.volume_serial))
            self.usb_table.setItem(row, 4, st_item)
        if self._connected_drives:
            all_checked = all(
                self.usb_table.item(r, 0) is not None
                and self.usb_table.item(r, 0).checkState() == Qt.Checked
                for r in range(self.usb_table.rowCount())
            )
            self.select_all_chk.blockSignals(True)
            self.select_all_chk.setChecked(all_checked)
            self.select_all_chk.blockSignals(False)

    def _toggle_all_usb(self, checked: bool) -> None:
        state = Qt.Checked if checked else Qt.Unchecked
        for r in range(self.usb_table.rowCount()):
            item = self.usb_table.item(r, 0)
            if item is not None:
                item.setCheckState(state)

    def get_selected_drives(self) -> List[str]:
        drives: List[str] = []
        for r in range(self.usb_table.rowCount()):
            item = self.usb_table.item(r, 0)
            if item is not None and item.checkState() == Qt.Checked:
                drives.append(item.text().strip())
        return drives

    def _resolve_source_and_list(self) -> tuple[str, List[str], str]:
        custom = self.custom_source_edit.text().strip()
        if custom:
            source = custom
            machine_name = os.path.basename(custom) or custom
        else:
            source = str(self.machine_combo.currentData() or "")
            machine_name = self.machine_combo.currentText().strip()
        codes = parse_software_list_text(self.software_edit.toPlainText())
        return source, codes, machine_name

    def _set_busy(self, busy: bool) -> None:
        self.run_btn.setEnabled(not busy)
        self.urgent_btn.setEnabled(not busy)
        self.refresh_usb_btn.setEnabled(not busy)
        self.retry_btn.setEnabled((not busy) and bool(self._last_failed_drives))

    def _mark_drive_status(self, drive: str, text: str, ok: Optional[bool]) -> None:
        for r in range(self.usb_table.rowCount()):
            item = self.usb_table.item(r, 0)
            if item and item.text().strip().upper() == drive.upper():
                st_item = QTableWidgetItem(text)
                if ok is True:
                    st_item.setForeground(Qt.darkGreen)
                elif ok is False:
                    st_item.setForeground(Qt.red)
                self.usb_table.setItem(r, 4, st_item)

    def _start_pipeline(self, *, retry_only: bool) -> None:
        if retry_only:
            source = self._last_source_root
            codes = list(self._last_software_list)
            drives = self.get_selected_drives()
            machine_name = self.machine_combo.currentText().strip() or os.path.basename(source)
        else:
            source, codes, machine_name = self._resolve_source_and_list()
            drives = self.get_selected_drives()

        if not source or not os.path.isdir(source):
            QMessageBox.warning(self, tr(self.lang, "msg_warn"), "Hãy chọn loại máy hoặc thư mục nguồn hợp lệ.")
            return
        if not codes:
            QMessageBox.warning(self, tr(self.lang, "msg_warn"), "Hãy nhập hoặc nạp file danh sách phần mềm.")
            return
        if not drives:
            QMessageBox.warning(self, tr(self.lang, "msg_warn"), "Chưa chọn ổ USB nào đang cắm trên Hub.")
            return

        self._last_source_root = source
        self._last_software_list = list(codes)
        auto_eject = self.auto_eject_chk.isChecked()
        check_hash = self.hash_chk.isChecked()

        self._set_busy(True)
        self._set_banner("busy")
        self.progress_bar.setValue(0)
        self._highlight_step(1)

        def _job() -> PipelineResult:
            return run_copy_verify_eject_pipeline(
                source_root=source,
                software_list=codes,
                usb_drives=drives,
                auto_eject=auto_eject,
                check_hash=check_hash,
                step_cb=lambda s, m: self._worker.step_changed.emit(s, m) if self._worker else None,
                progress_cb=lambda p, m: self._worker.progress.emit(p, m) if self._worker else None,
            )

        self._worker = TaskWorker(_job)
        self._worker.step_changed.connect(lambda s, m: (self._highlight_step(s), self.status_label.setText(m)))
        self._worker.progress.connect(lambda p, m: (self.progress_bar.setValue(p), self.status_label.setText(m)))
        self._worker.finished_ok.connect(lambda res: self._on_pipeline_done(res, machine_name, drives, codes))
        self._worker.failed.connect(self._on_worker_error)
        self._worker.start()

    def _on_pipeline_done(
        self,
        res: PipelineResult,
        machine_name: str,
        drives: List[str],
        codes: List[str],
    ) -> None:
        self._last_failed_drives = res.failed_drives
        self._set_busy(False)

        if res.aborted_reason:
            self._set_banner("error")
            ResultBadgeDialog(
                self,
                is_ok=False,
                title=tr(self.lang, "msg_error"),
                headline="ĐÃ DỪNG TRƯỚC KHI FORMAT",
                details=res.aborted_reason,
                lang=self.lang,
            ).exec_()
            return

        detail_lines: List[str] = []
        if res.stage.collision_warnings:
            detail_lines.append("Cảnh báo trùng tên file:")
            detail_lines.extend(res.stage.collision_warnings)
            detail_lines.append("")
        for drv, err in res.format_errors.items():
            self._mark_drive_status(drv, "Lỗi Format", False)
            detail_lines.append(f"[{drv}] Lỗi format: {err}")
        for drv, err in res.copy_errors.items():
            self._mark_drive_status(drv, "Lỗi Copy", False)
            detail_lines.append(f"[{drv}] Lỗi copy: {err}")
        for drv, rep in res.reports.items():
            if rep.is_ok:
                tag = "ĐẠT (OK) - Đã ngắt" if drv in res.ejected_drives else "ĐẠT (OK)"
                self._mark_drive_status(drv, tag, True)
            else:
                self._mark_drive_status(drv, "KHÔNG ĐẠT (NG)", False)
            detail_lines.append(rep.summary_text)
            detail_lines.append("")

        self.history_store.record(
            HistoryEntry(
                action_type="COPY_USB",
                employee_code=self.user.employee_code,
                full_name=self.user.full_name,
                section=self.user.section,
                machine_name=machine_name,
                software_list=", ".join(codes),
                usb_drives=", ".join(drives),
                result="OK" if res.all_ok else "NG",
                details="\n".join(detail_lines[:20]),
            )
        )

        if res.all_ok and not res.eject_failed_drives:
            self._highlight_step(5)
            self._set_banner("safe")
            ResultBadgeDialog(
                self,
                is_ok=True,
                title=tr(self.lang, "result_ok"),
                headline=f"ĐẠT (OK) - {len(res.reports)}/{len(drives)} USB",
                details="\n".join(detail_lines),
                lang=self.lang,
            ).exec_()
        else:
            if res.failed_drives:
                failed_set = {d.upper() for d in res.failed_drives}
                self.select_all_chk.blockSignals(True)
                self.select_all_chk.setChecked(False)
                self.select_all_chk.blockSignals(False)
                for r in range(self.usb_table.rowCount()):
                    item = self.usb_table.item(r, 0)
                    if item is not None:
                        item.setCheckState(
                            Qt.Checked if item.text().strip().upper() in failed_set else Qt.Unchecked
                        )
            self._set_banner("error")
            ResultBadgeDialog(
                self,
                is_ok=False,
                title=tr(self.lang, "result_ng"),
                headline=tr(self.lang, "result_ng"),
                details="\n".join(detail_lines),
                lang=self.lang,
            ).exec_()

    def _open_urgent_check(self) -> None:
        source, codes, machine_name = self._resolve_source_and_list()
        drives = self.get_selected_drives()
        if not source or not os.path.isdir(source):
            QMessageBox.warning(self, tr(self.lang, "msg_warn"), "Hãy chọn loại máy hoặc thư mục chứa file .zip gốc.")
            return
        if not codes:
            QMessageBox.warning(self, tr(self.lang, "msg_warn"), "Hãy nhập hoặc nạp danh sách phần mềm cần kiểm tra gấp.")
            return
        if not drives:
            QMessageBox.warning(self, tr(self.lang, "msg_warn"), "Chưa chọn ổ USB nào đang cắm trên Hub.")
            return

        dlg = UrgentCheckDialog(self, lang=self.lang)
        if dlg.exec_() != UrgentCheckDialog.Accepted:
            return
        reason = dlg.get_reason()
        auto_eject = self.auto_eject_chk.isChecked()
        check_hash = self.hash_chk.isChecked()

        self._set_busy(True)
        self._set_banner("busy")
        self.progress_bar.setValue(0)

        def _job() -> IndependentCheckResult:
            return run_independent_usb_check(
                source_root=source,
                software_list=codes,
                usb_drives=drives,
                auto_eject=auto_eject,
                check_hash=check_hash,
                progress_cb=lambda p, m: self._worker.progress.emit(p, m) if self._worker else None,
            )

        self._worker = TaskWorker(_job)
        self._worker.progress.connect(lambda p, m: (self.progress_bar.setValue(p), self.status_label.setText(m)))
        self._worker.finished_ok.connect(
            lambda res: self._on_urgent_check_done(res, machine_name, drives, codes, reason)
        )
        self._worker.failed.connect(self._on_worker_error)
        self._worker.start()

    def _on_urgent_check_done(
        self,
        res: IndependentCheckResult,
        machine_name: str,
        drives: List[str],
        codes: List[str],
        reason: str,
    ) -> None:
        self._set_busy(False)
        if res.aborted_reason:
            self._set_banner("error")
            ResultBadgeDialog(
                self,
                is_ok=False,
                title=tr(self.lang, "msg_error"),
                headline="THIẾU FILE .ZIP GỐC",
                details=res.aborted_reason,
                lang=self.lang,
            ).exec_()
            return

        usb_summary: Dict[str, str] = {}
        detail_lines: List[str] = []
        if res.fallback_warning:
            detail_lines.append(f"[LƯU Ý NGUỒN ĐỐI CHIẾU] {res.fallback_warning}")
            detail_lines.append("")
        for drv, rep in res.reports.items():
            tag = "OK" if rep.is_ok else "NG"
            usb_summary[drv] = f"{tag} ({rep.count_target}/{rep.count_ref} file, {rep.size_target} bytes)"
            self._mark_drive_status(drv, f"Kiểm tra gấp: {tag}", rep.is_ok)
            detail_lines.append(rep.summary_text)

        self.history_store.record(
            HistoryEntry(
                action_type="KY_THUAT_TU_KIEM_TRA_GAP",
                employee_code=self.user.employee_code,
                full_name=self.user.full_name,
                section=self.user.section,
                machine_name=machine_name,
                software_list=", ".join(codes),
                usb_drives=", ".join(drives),
                result="OK" if res.all_ok else "NG",
                reason=reason,
                details="\n".join(detail_lines[:20]),
            )
        )

        # Notify Quản lý KTCT + engineer via Outlook COM (with offline queue fallback)
        office_emails = self.roster_manager.get_office_emails()
        cc_list = [self.user.email] if self.user.email else []
        subject, body = self.outlook_notifier.build_urgent_check_html(
            employee_code=self.user.employee_code,
            full_name=self.user.full_name,
            section=self.user.section,
            machine_name=machine_name,
            software_list=codes,
            usb_results=usb_summary,
            overall_ok=res.all_ok,
            reason=reason,
        )
        mail_ok, mail_msg = self.outlook_notifier.send_email(
            to_emails=office_emails,
            cc_emails=cc_list,
            subject=subject,
            html_body=body,
        )
        detail_lines.append(f"\nEmail thông báo: {mail_msg}")

        self._set_banner("safe" if (res.all_ok and not res.eject_failed_drives) else "error")
        ResultBadgeDialog(
            self,
            is_ok=res.all_ok,
            title=tr(self.lang, "urgent_title"),
            headline=tr(self.lang, "result_ok") if res.all_ok else tr(self.lang, "result_ng"),
            details="\n".join(detail_lines),
            lang=self.lang,
        ).exec_()

    def _on_worker_error(self, message: str) -> None:
        self._set_busy(False)
        self._set_banner("error")
        QMessageBox.critical(self, tr(self.lang, "msg_error"), message)
