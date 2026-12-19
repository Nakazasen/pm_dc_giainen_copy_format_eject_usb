"""Read-only independent USB verification, folder compare, and file search view for Office team."""

from __future__ import annotations

import os
import subprocess
from datetime import datetime
from typing import List, Optional

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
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
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.auth_roster import UserProfile
from core.config import WARNING_SOFT_ROOT
from core.i18n import tr
from core.machine_catalog import discover_shipment_txt_files, list_machine_folders
from core.worker import TaskWorker
from gui.dialogs import ResultBadgeDialog
from services.file_manager import (
    parse_software_list_text,
    read_software_list_file,
    resolve_and_stage_packages,
    validate_safe_pc_output_dir,
)
from services.file_search import find_files_by_name
from services.folder_compare import CompareReport, compare_folders_once
from services.history_store import HistoryEntry, HistoryStore
from services.pipeline_service import IndependentCheckResult, run_independent_usb_check
from services.usb_manager import USBDriveInfo, list_usb_drives


class CheckUsbView(QWidget):
    """Read-only verification UI for Quản lý KTCT (zero format or USB write controls)."""

    def __init__(
        self,
        *,
        user: UserProfile,
        history_store: HistoryStore,
        lang: str = "vi",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.user = user
        self.history_store = history_store
        self.lang = lang
        self._worker: Optional[TaskWorker] = None
        self._aux_worker: Optional[TaskWorker] = None
        self._connected_drives: List[USBDriveInfo] = []

        self._build_ui()
        self.retranslate_ui()
        self.reload_machines()
        self.refresh_usb_list()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(10)

        self.readonly_banner = QLabel()
        self.readonly_banner.setAlignment(Qt.AlignCenter)
        self.readonly_banner.setFont(QFont("Segoe UI", 11, QFont.Bold))
        self.readonly_banner.setStyleSheet(
            "background:#0F766E; color:#FFFFFF; padding:10px; border-radius:8px;"
        )
        root.addWidget(self.readonly_banner)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        # Sub-tab 1: Independent USB check directly from original .zip archives
        self.tab_usb = QWidget()
        self._build_usb_check_tab(self.tab_usb)
        self.tabs.addTab(self.tab_usb, "")

        # Sub-tab 2: Compare two folders & flatten .zip into PC reference folder
        self.tab_cmp = QWidget()
        self._build_compare_tab(self.tab_cmp)
        self.tabs.addTab(self.tab_cmp, "")

        # Sub-tab 3: Wildcard file search
        self.tab_search = QWidget()
        self._build_search_tab(self.tab_search)
        self.tabs.addTab(self.tab_search, "")

    def _build_usb_check_tab(self, parent: QWidget) -> None:
        layout = QVBoxLayout(parent)
        top = QHBoxLayout()
        layout.addLayout(top, 1)

        self.src_group = QGroupBox()
        left = QVBoxLayout(self.src_group)
        m_row = QHBoxLayout()
        self.lbl_machine = QLabel()
        self.machine_combo = QComboBox()
        self.machine_combo.currentIndexChanged.connect(self._on_machine_changed)
        m_row.addWidget(self.lbl_machine)
        m_row.addWidget(self.machine_combo, 1)
        left.addLayout(m_row)

        c_row = QHBoxLayout()
        self.lbl_custom = QLabel()
        self.custom_zip_edit = QLineEdit()
        self.browse_zip_btn = QPushButton()
        self.browse_zip_btn.clicked.connect(lambda: self._browse_dir(self.custom_zip_edit))
        c_row.addWidget(self.lbl_custom)
        c_row.addWidget(self.custom_zip_edit, 1)
        c_row.addWidget(self.browse_zip_btn)
        left.addLayout(c_row)

        t_row = QHBoxLayout()
        self.lbl_txt = QLabel()
        self.shipment_combo = QComboBox()
        self.shipment_combo.currentIndexChanged.connect(self._on_shipment_selected)
        self.load_txt_btn = QPushButton()
        self.load_txt_btn.clicked.connect(self._load_txt_file)
        t_row.addWidget(self.lbl_txt)
        t_row.addWidget(self.shipment_combo, 1)
        t_row.addWidget(self.load_txt_btn)
        left.addLayout(t_row)

        self.software_edit = QTextEdit()
        left.addWidget(self.software_edit, 1)
        self.clear_list_btn = QPushButton()
        self.clear_list_btn.clicked.connect(self.software_edit.clear)
        left.addWidget(self.clear_list_btn, 0, Qt.AlignLeft)
        top.addWidget(self.src_group, 5)

        self.usb_group = QGroupBox()
        right = QVBoxLayout(self.usb_group)
        ut = QHBoxLayout()
        self.select_all_chk = QCheckBox()
        self.select_all_chk.setChecked(True)
        self.select_all_chk.toggled.connect(self._toggle_all_usb)
        self.refresh_usb_btn = QPushButton()
        self.refresh_usb_btn.clicked.connect(self.refresh_usb_list)
        ut.addWidget(self.select_all_chk)
        ut.addStretch()
        ut.addWidget(self.refresh_usb_btn)
        right.addLayout(ut)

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
        top.addWidget(self.usb_group, 5)

        prog = QHBoxLayout()
        self.progress_bar = QProgressBar()
        self.status_label = QLabel("")
        prog.addWidget(self.progress_bar, 1)
        prog.addWidget(self.status_label)
        layout.addLayout(prog)

        self.run_check_btn = QPushButton()
        self.run_check_btn.setObjectName("primaryOfficeBtn")
        self.run_check_btn.clicked.connect(self._run_usb_check)
        layout.addWidget(self.run_check_btn)

    def _build_compare_tab(self, parent: QWidget) -> None:
        layout = QVBoxLayout(parent)

        self.prep_group = QGroupBox()
        pg = QVBoxLayout(self.prep_group)
        r1 = QHBoxLayout()
        self.lbl_src_zip = QLabel()
        self.prep_src_edit = QLineEdit()
        b1 = QPushButton("...")
        b1.clicked.connect(lambda: self._browse_dir(self.prep_src_edit))
        r1.addWidget(self.lbl_src_zip)
        r1.addWidget(self.prep_src_edit, 1)
        r1.addWidget(b1)
        pg.addLayout(r1)

        r2 = QHBoxLayout()
        self.lbl_dst_master = QLabel()
        self.prep_dst_edit = QLineEdit()
        b2 = QPushButton("...")
        b2.clicked.connect(lambda: self._browse_dir(self.prep_dst_edit))
        r2.addWidget(self.lbl_dst_master)
        r2.addWidget(self.prep_dst_edit, 1)
        r2.addWidget(b2)
        pg.addLayout(r2)

        r3 = QHBoxLayout()
        self.prep_list_edit = QLineEdit()
        self.prep_list_edit.setPlaceholderText("SC4N_S000.D01.004, ES_SKIP.ON")
        self.prep_load_txt_btn = QPushButton()
        self.prep_load_txt_btn.clicked.connect(self._load_prep_txt_file)
        r3.addWidget(self.prep_list_edit, 1)
        r3.addWidget(self.prep_load_txt_btn)
        pg.addLayout(r3)
        self.prep_run_btn = QPushButton()
        self.prep_run_btn.clicked.connect(self._run_flatten_prep)
        pg.addWidget(self.prep_run_btn, 0, Qt.AlignRight)
        layout.addWidget(self.prep_group)

        self.cmp_group = QGroupBox()
        cg = QVBoxLayout(self.cmp_group)
        f1 = QHBoxLayout()
        self.lbl_f1 = QLabel()
        self.f1_edit = QLineEdit()
        bf1 = QPushButton("...")
        bf1.clicked.connect(lambda: self._browse_dir(self.f1_edit))
        f1.addWidget(self.lbl_f1)
        f1.addWidget(self.f1_edit, 1)
        f1.addWidget(bf1)
        cg.addLayout(f1)

        f2 = QHBoxLayout()
        self.lbl_f2 = QLabel()
        self.f2_edit = QLineEdit()
        bf2 = QPushButton("...")
        bf2.clicked.connect(lambda: self._browse_dir(self.f2_edit))
        f2.addWidget(self.lbl_f2)
        f2.addWidget(self.f2_edit, 1)
        f2.addWidget(bf2)
        cg.addLayout(f2)

        ab = QHBoxLayout()
        self.cmp_hash_chk = QCheckBox()
        self.cmp_hash_chk.setChecked(True)
        self.cmp_btn = QPushButton()
        self.cmp_btn.clicked.connect(self._run_folder_compare)
        self.cmp_clear_btn = QPushButton()
        self.cmp_clear_btn.clicked.connect(lambda: self.cmp_result_box.clear())
        ab.addWidget(self.cmp_hash_chk)
        ab.addStretch()
        ab.addWidget(self.cmp_clear_btn)
        ab.addWidget(self.cmp_btn)
        cg.addLayout(ab)

        self.cmp_result_box = QTextEdit()
        self.cmp_result_box.setReadOnly(True)
        self.cmp_result_box.setFont(QFont("Consolas", 9))
        cg.addWidget(self.cmp_result_box, 1)
        layout.addWidget(self.cmp_group, 1)

    def _build_search_tab(self, parent: QWidget) -> None:
        layout = QVBoxLayout(parent)
        r1 = QHBoxLayout()
        self.lbl_find_root = QLabel()
        self.find_root_edit = QLineEdit(WARNING_SOFT_ROOT)
        br = QPushButton("...")
        br.clicked.connect(lambda: self._browse_dir(self.find_root_edit))
        r1.addWidget(self.lbl_find_root)
        r1.addWidget(self.find_root_edit, 1)
        r1.addWidget(br)
        layout.addLayout(r1)

        r2 = QHBoxLayout()
        self.lbl_find_pattern = QLabel()
        self.find_pattern_edit = QLineEdit()
        self.find_btn = QPushButton()
        self.find_btn.clicked.connect(self._run_search)
        r2.addWidget(self.lbl_find_pattern)
        r2.addWidget(self.find_pattern_edit, 1)
        r2.addWidget(self.find_btn)
        layout.addLayout(r2)

        self.search_table = QTableWidget(0, 2)
        self.search_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.search_table.horizontalHeader().setStretchLastSection(True)
        self.search_table.setEditTriggers(QTableWidget.NoEditTriggers)
        layout.addWidget(self.search_table, 1)

        btn_row = QHBoxLayout()
        self.open_loc_btn = QPushButton()
        self.open_loc_btn.clicked.connect(self._open_selected_location)
        self.copy_path_btn = QPushButton()
        self.copy_path_btn.clicked.connect(self._copy_selected_path)
        btn_row.addStretch()
        btn_row.addWidget(self.copy_path_btn)
        btn_row.addWidget(self.open_loc_btn)
        layout.addLayout(btn_row)

    def retranslate_ui(self, lang: Optional[str] = None) -> None:
        if lang:
            self.lang = lang
        self.readonly_banner.setText(tr(self.lang, "readonly_banner"))
        self.tabs.setTabText(0, tr(self.lang, "tab_usb_check"))
        self.tabs.setTabText(1, tr(self.lang, "tab_folder_compare"))
        self.tabs.setTabText(2, tr(self.lang, "tab_find_file"))
        self.src_group.setTitle(tr(self.lang, "group_source"))
        self.lbl_machine.setText(tr(self.lang, "lbl_machine"))
        self.lbl_custom.setText(tr(self.lang, "lbl_custom_source"))
        self.browse_zip_btn.setText(tr(self.lang, "btn_browse"))
        self.lbl_txt.setText(tr(self.lang, "lbl_shipment_txt"))
        self.load_txt_btn.setText(tr(self.lang, "btn_load_txt"))
        self.clear_list_btn.setText(tr(self.lang, "btn_clear_list"))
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
        self.run_check_btn.setText(tr(self.lang, "btn_run_check"))
        self.prep_group.setTitle(tr(self.lang, "group_prep_master"))
        self.lbl_src_zip.setText(tr(self.lang, "lbl_src_zip"))
        self.lbl_dst_master.setText(tr(self.lang, "lbl_dst_master"))
        self.prep_load_txt_btn.setText(tr(self.lang, "btn_load_txt"))
        self.prep_run_btn.setText(tr(self.lang, "btn_copy_flatten"))
        self.cmp_group.setTitle(tr(self.lang, "group_compare_2"))
        self.lbl_f1.setText(tr(self.lang, "lbl_folder_1"))
        self.lbl_f2.setText(tr(self.lang, "lbl_folder_2"))
        self.cmp_hash_chk.setText(tr(self.lang, "chk_hash"))
        self.cmp_btn.setText(tr(self.lang, "btn_compare"))
        self.cmp_clear_btn.setText(tr(self.lang, "btn_clear_result"))
        self.lbl_find_root.setText(tr(self.lang, "lbl_find_root"))
        self.lbl_find_pattern.setText(tr(self.lang, "lbl_find_pattern"))
        self.find_btn.setText(tr(self.lang, "btn_find"))
        self.search_table.setHorizontalHeaderLabels([tr(self.lang, "col_file"), tr(self.lang, "col_path")])
        self.open_loc_btn.setText(tr(self.lang, "btn_open_location"))
        self.copy_path_btn.setText(tr(self.lang, "btn_copy_path"))
        self.machine_combo.setToolTip(tr(self.lang, "tip_machine"))
        self.software_edit.setToolTip(tr(self.lang, "tip_software_edit"))
        self.usb_table.setToolTip(tr(self.lang, "tip_usb_table"))
        self.auto_eject_chk.setToolTip(tr(self.lang, "tip_auto_eject"))
        self.hash_chk.setToolTip(tr(self.lang, "tip_hash"))
        self.run_check_btn.setToolTip(tr(self.lang, "tip_run_check"))
        self.prep_run_btn.setToolTip(tr(self.lang, "tip_copy_flatten"))
        self.cmp_btn.setToolTip(tr(self.lang, "tip_compare_2"))
        self.find_btn.setToolTip(tr(self.lang, "tip_find_file"))

    def _browse_dir(self, target: QLineEdit) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr(self.lang, "btn_browse"))
        if folder:
            target.setText(folder)

    def reload_machines(self) -> None:
        self.machine_combo.blockSignals(True)
        self.machine_combo.clear()
        if WARNING_SOFT_ROOT:
            try:
                for name, full in list_machine_folders(WARNING_SOFT_ROOT):
                    self.machine_combo.addItem(name, full)
            except (PermissionError, OSError) as exc:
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
                    self.shipment_combo.addItem(os.path.relpath(fp, folder), fp)
            except PermissionError:
                pass
        self.shipment_combo.blockSignals(False)

    def _on_shipment_selected(self) -> None:
        fp = self.shipment_combo.currentData()
        if fp and os.path.isfile(fp):
            try:
                self.software_edit.setPlainText("\n".join(read_software_list_file(fp)))
            except Exception as exc:
                QMessageBox.warning(self, tr(self.lang, "msg_warn"), str(exc))

    def _load_txt_file(self) -> None:
        fp, _ = QFileDialog.getOpenFileName(self, tr(self.lang, "btn_load_txt"), "", "Text files (*.txt);;All files (*.*)")
        if fp:
            try:
                self.software_edit.setPlainText("\n".join(read_software_list_file(fp)))
            except Exception as exc:
                QMessageBox.critical(self, tr(self.lang, "msg_error"), str(exc))

    def refresh_usb_list(self) -> None:
        prev_state: dict[tuple[str, str], tuple[Qt.CheckState, str, object]] = {}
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
        except Exception:
            self._connected_drives = []
        if not self._connected_drives:
            self.select_all_chk.blockSignals(True)
            self.select_all_chk.setChecked(True)
            self.select_all_chk.blockSignals(False)
        self.usb_table.setRowCount(len(self._connected_drives))
        checked = self.select_all_chk.isChecked()
        for r, info in enumerate(self._connected_drives):
            key = (info.drive.strip().upper(), info.volume_serial.strip())
            item = QTableWidgetItem(info.drive)
            item.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            if key in prev_state:
                prev_chk, prev_txt, prev_fg = prev_state[key]
                item.setCheckState(prev_chk)
                st_item = QTableWidgetItem(prev_txt or "Chờ kiểm tra")
                if prev_fg is not None:
                    st_item.setForeground(prev_fg)
            else:
                item.setCheckState(Qt.Checked if (had_prior_rows or checked) else Qt.Unchecked)
                st_item = QTableWidgetItem("Chờ kiểm tra")
            self.usb_table.setItem(r, 0, item)
            self.usb_table.setItem(r, 1, QTableWidgetItem(info.label))
            self.usb_table.setItem(r, 2, QTableWidgetItem(info.size_display))
            self.usb_table.setItem(r, 3, QTableWidgetItem(info.volume_serial))
            self.usb_table.setItem(r, 4, st_item)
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
            it = self.usb_table.item(r, 0)
            if it:
                it.setCheckState(state)

    def _selected_drives(self) -> List[str]:
        out: List[str] = []
        for r in range(self.usb_table.rowCount()):
            it = self.usb_table.item(r, 0)
            if it and it.checkState() == Qt.Checked:
                out.append(it.text().strip())
        return out

    def _run_usb_check(self) -> None:
        custom = self.custom_zip_edit.text().strip()
        source = custom or str(self.machine_combo.currentData() or "")
        machine_name = os.path.basename(custom) if custom else self.machine_combo.currentText().strip()
        codes = parse_software_list_text(self.software_edit.toPlainText())
        drives = self._selected_drives()
        if not source or not os.path.isdir(source):
            QMessageBox.warning(self, tr(self.lang, "msg_warn"), "Hãy chọn loại máy hoặc thư mục chứa file .zip gốc.")
            return
        if not codes:
            QMessageBox.warning(self, tr(self.lang, "msg_warn"), "Hãy nhập hoặc nạp danh sách phần mềm cần kiểm tra.")
            return
        if not drives:
            QMessageBox.warning(self, tr(self.lang, "msg_warn"), "Chưa chọn ổ USB nào.")
            return

        auto_eject = self.auto_eject_chk.isChecked()
        check_hash = self.hash_chk.isChecked()
        self.run_check_btn.setEnabled(False)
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
        self._worker.finished_ok.connect(lambda res: self._on_check_done(res, machine_name, drives, codes))
        self._worker.failed.connect(lambda err: (self.run_check_btn.setEnabled(True), QMessageBox.critical(self, tr(self.lang, "msg_error"), err)))
        self._worker.start()

    def _on_check_done(
        self,
        res: IndependentCheckResult,
        machine_name: str,
        drives: List[str],
        codes: List[str],
    ) -> None:
        self.run_check_btn.setEnabled(True)
        if res.aborted_reason:
            ResultBadgeDialog(
                self,
                is_ok=False,
                title=tr(self.lang, "msg_error"),
                headline="THIẾU FILE .ZIP GỐC",
                details=res.aborted_reason,
                lang=self.lang,
            ).exec_()
            return

        lines: List[str] = []
        if res.fallback_warning:
            lines.append(f"[LƯU Ý NGUỒN ĐỐI CHIẾU] {res.fallback_warning}")
            lines.append("")
        for drv, rep in res.reports.items():
            tag = "OK" if rep.is_ok else "NG"
            if rep.is_ok and drv in res.ejected_drives:
                tag = "OK (Đã ngắt)"
            for r in range(self.usb_table.rowCount()):
                it = self.usb_table.item(r, 0)
                if it and it.text().strip().upper() == drv.upper():
                    st = QTableWidgetItem(tag)
                    st.setForeground(Qt.darkGreen if rep.is_ok else Qt.red)
                    self.usb_table.setItem(r, 4, st)
            lines.append(rep.summary_text)
            lines.append("")

        self.history_store.record(
            HistoryEntry(
                action_type="OFFICE_DOUBLE_CHECK",
                employee_code=self.user.employee_code,
                full_name=self.user.full_name,
                section=self.user.section,
                machine_name=machine_name,
                software_list=", ".join(codes),
                usb_drives=", ".join(drives),
                result="OK" if res.all_ok else "NG",
                details="\n".join(lines[:20]),
            )
        )

        ResultBadgeDialog(
            self,
            is_ok=res.all_ok,
            title=tr(self.lang, "result_ok") if res.all_ok else tr(self.lang, "result_ng"),
            headline=tr(self.lang, "result_ok") if res.all_ok else tr(self.lang, "result_ng"),
            details="\n".join(lines),
            lang=self.lang,
        ).exec_()

    def _load_prep_txt_file(self) -> None:
        fp, _ = QFileDialog.getOpenFileName(self, tr(self.lang, "btn_load_txt"), "", "Text files (*.txt);;All files (*.*)")
        if fp:
            try:
                codes = read_software_list_file(fp)
                self.prep_list_edit.setText(", ".join(codes))
            except Exception as exc:
                QMessageBox.critical(self, tr(self.lang, "msg_error"), str(exc))

    def _run_flatten_prep(self) -> None:
        if self._aux_worker is not None and self._aux_worker.isRunning():
            return
        src = self.prep_src_edit.text().strip()
        dst = self.prep_dst_edit.text().strip()
        codes = parse_software_list_text(self.prep_list_edit.text())
        if not src or not dst or not codes:
            QMessageBox.warning(self, tr(self.lang, "msg_warn"), "Nhập đủ thư mục nguồn, thư mục đích và danh sách phần mềm.")
            return
        try:
            dst_abs = validate_safe_pc_output_dir(dst, src_dir=src, vault_root=WARNING_SOFT_ROOT)
        except (PermissionError, ValueError) as exc:
            QMessageBox.warning(self, tr(self.lang, "msg_warn"), str(exc))
            return

        if os.path.isdir(dst_abs) and os.listdir(dst_abs):
            actual_dst = os.path.join(dst_abs, f"Soft_giai_nen_{datetime.now().strftime('%Y%m%d_%H%M%S')}")
        else:
            actual_dst = dst_abs

        self.prep_run_btn.setEnabled(False)
        self.status_label.setText("Đang giải nén file ra thư mục trên máy tính...")

        def _job():
            return resolve_and_stage_packages(
                src,
                codes,
                actual_dst,
                prefer_zip=True,
                require_zip=False,
                clean_destination=False,
            )

        def _on_ok(stage) -> None:
            self.prep_run_btn.setEnabled(True)
            self.status_label.setText("")
            self.f2_edit.setText(actual_dst)
            msg = f"Đã giải nén {len(stage.staged_files)} file vào:\n{actual_dst}"
            if stage.folder_fallback_items:
                msg += (
                    "\n\nLưu ý (lấy từ thư mục giải nén sẵn do không có file .zip gốc): "
                    + ", ".join(stage.folder_fallback_items)
                )
            if stage.missing_items:
                msg += "\n\nKhông tìm thấy: " + ", ".join(stage.missing_items)
            if stage.collision_warnings:
                msg += "\n\nCảnh báo trùng tên:\n" + "\n".join(stage.collision_warnings)
            QMessageBox.information(self, tr(self.lang, "msg_info"), msg)

        def _on_err(err: str) -> None:
            self.prep_run_btn.setEnabled(True)
            self.status_label.setText("")
            QMessageBox.critical(self, tr(self.lang, "msg_error"), err)

        self._aux_worker = TaskWorker(_job)
        self._aux_worker.finished_ok.connect(_on_ok)
        self._aux_worker.failed.connect(_on_err)
        self._aux_worker.start()

    def _run_folder_compare(self) -> None:
        if self._aux_worker is not None and self._aux_worker.isRunning():
            return
        f1 = self.f1_edit.text().strip()
        f2 = self.f2_edit.text().strip()
        if not os.path.isdir(f1) or not os.path.isdir(f2):
            QMessageBox.warning(self, tr(self.lang, "msg_warn"), "Hãy chọn 2 thư mục hợp lệ.")
            return
        check_hash = self.cmp_hash_chk.isChecked()
        self.cmp_btn.setEnabled(False)
        self.cmp_result_box.setPlainText("Đang đọc và so sánh 2 thư mục, vui lòng chờ...")

        def _job() -> CompareReport:
            return compare_folders_once(f1, f2, check_hash=check_hash)

        def _on_ok(rep: CompareReport) -> None:
            self.cmp_btn.setEnabled(True)
            self.cmp_result_box.setPlainText(rep.summary_text)
            ResultBadgeDialog(
                self,
                is_ok=rep.is_ok,
                title=tr(self.lang, "result_ok") if rep.is_ok else tr(self.lang, "result_ng"),
                headline=tr(self.lang, "result_ok") if rep.is_ok else tr(self.lang, "result_ng"),
                details=rep.summary_text,
                lang=self.lang,
            ).exec_()

        def _on_err(err: str) -> None:
            self.cmp_btn.setEnabled(True)
            self.cmp_result_box.setPlainText(f"Lỗi so sánh: {err}")
            QMessageBox.critical(self, tr(self.lang, "msg_error"), err)

        self._aux_worker = TaskWorker(_job)
        self._aux_worker.finished_ok.connect(_on_ok)
        self._aux_worker.failed.connect(_on_err)
        self._aux_worker.start()

    def _run_search(self) -> None:
        if self._aux_worker is not None and self._aux_worker.isRunning():
            return
        root = self.find_root_edit.text().strip()
        pattern = self.find_pattern_edit.text().strip()
        if not os.path.isdir(root) or not pattern:
            QMessageBox.warning(self, tr(self.lang, "msg_warn"), "Hãy nhập thư mục và mẫu tên file cần tìm.")
            return
        self.find_btn.setEnabled(False)
        self.search_table.setRowCount(0)

        def _job():
            return find_files_by_name(root, pattern)

        def _on_ok(matches) -> None:
            self.find_btn.setEnabled(True)
            self.search_table.setRowCount(len(matches))
            for r, (full_path, _) in enumerate(matches):
                self.search_table.setItem(r, 0, QTableWidgetItem(os.path.basename(full_path)))
                self.search_table.setItem(r, 1, QTableWidgetItem(full_path))

        def _on_err(err: str) -> None:
            self.find_btn.setEnabled(True)
            QMessageBox.critical(self, tr(self.lang, "msg_error"), err)

        self._aux_worker = TaskWorker(_job)
        self._aux_worker.finished_ok.connect(_on_ok)
        self._aux_worker.failed.connect(_on_err)
        self._aux_worker.start()

    def _selected_search_path(self) -> str:
        row = self.search_table.currentRow()
        if row < 0:
            return ""
        item = self.search_table.item(row, 1)
        return item.text().strip() if item else ""

    def _open_selected_location(self) -> None:
        fp = self._selected_search_path()
        if fp and os.path.exists(fp):
            subprocess.Popen(["explorer.exe", f"/select,{os.path.normpath(fp)}"])

    def _copy_selected_path(self) -> None:
        fp = self._selected_search_path()
        if fp:
            QApplication.clipboard().setText(fp)
