"""Dialogs for OK/NG result badge, urgent self-check confirmation, history viewer, and ZIP extract."""

from __future__ import annotations

import os
from pathlib import Path
from typing import List, Optional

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
    QPushButton,
    QRadioButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
)

from core.i18n import tr
from core.machine_catalog import MachineCatalog, extract_canonical_model_code
from pc0680_box_sync.inbox_sorter import sort_zip_files_into_vault, verify_zip_integrity
from services.file_manager import extract_all_zip
from services.history_store import HistoryStore


class ResultBadgeDialog(QDialog):
    """High-visibility green OK or red NG modal showing per-drive verification details."""

    def __init__(
        self,
        parent=None,
        *,
        is_ok: bool,
        title: str,
        headline: str,
        details: str = "",
        lang: str = "vi",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumSize(480, 320)
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(20, 20, 20, 20)

        color = "#16A34A" if is_ok else "#DC2626"
        bg = "#F0FDF4" if is_ok else "#FEF2F2"

        badge = QLabel(headline)
        badge.setAlignment(Qt.AlignCenter)
        badge.setFont(QFont("Segoe UI", 18, QFont.Bold))
        badge.setStyleSheet(
            f"background-color: {bg}; color: {color}; border: 2px solid {color}; "
            "border-radius: 10px; padding: 14px;"
        )
        layout.addWidget(badge)

        if details:
            text_box = QTextEdit()
            text_box.setReadOnly(True)
            text_box.setPlainText(details)
            text_box.setFont(QFont("Consolas", 9))
            layout.addWidget(text_box, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        close_btn = QPushButton(tr(lang, "btn_close"))
        close_btn.setMinimumWidth(110)
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)


class UrgentCheckDialog(QDialog):
    """Confirmation dialog capturing reason before a technician runs an urgent self-check."""

    def __init__(self, parent=None, lang: str = "vi") -> None:
        super().__init__(parent)
        self.lang = lang
        self.setWindowTitle(tr(lang, "urgent_title"))
        self.setMinimumWidth(520)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.setContentsMargins(18, 18, 18, 18)

        desc = QLabel(tr(lang, "urgent_desc"))
        desc.setWordWrap(True)
        desc.setStyleSheet(
            "background-color: #FFFBEB; border: 1px solid #F59E0B; "
            "border-radius: 6px; padding: 10px; color: #78350F;"
        )
        layout.addWidget(desc)

        layout.addWidget(QLabel(tr(lang, "urgent_reason_label")))
        self.reason_combo = QComboBox()
        self.reason_combo.addItems([
            "Phát gấp cho chuyền sản xuất",
            "Ngoài giờ hành chính / ngày nghỉ",
            "Chuyền đang dừng máy chờ phần mềm",
            "Lý do khác (nhập bên dưới)",
        ])
        layout.addWidget(self.reason_combo)

        self.reason_edit = QLineEdit()
        self.reason_edit.setPlaceholderText("Nhập chi tiết lý do kiểm tra gấp (nếu cần)...")
        layout.addWidget(self.reason_edit)

        self.confirm_chk = QCheckBox(tr(lang, "urgent_confirm_chk"))
        self.confirm_chk.setStyleSheet("font-weight: 600; color: #92400E;")
        layout.addWidget(self.confirm_chk)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel_btn = QPushButton(tr(lang, "btn_close"))
        cancel_btn.clicked.connect(self.reject)
        self.start_btn = QPushButton(tr(lang, "btn_urgent_start"))
        self.start_btn.setObjectName("urgentBtn")
        self.start_btn.setEnabled(False)
        self.confirm_chk.toggled.connect(self.start_btn.setEnabled)
        self.start_btn.clicked.connect(self.accept)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(self.start_btn)
        layout.addLayout(btn_row)

    def get_reason(self) -> str:
        combo_txt = self.reason_combo.currentText().strip()
        extra = self.reason_edit.text().strip()
        if combo_txt.startswith("Lý do khác") and extra:
            return extra
        if extra:
            return f"{combo_txt}: {extra}"
        return combo_txt


class HistoryDialog(QDialog):
    """Browse recent copy/double-check history records and export to .xlsx."""

    def __init__(self, history_store: HistoryStore, parent=None, lang: str = "vi") -> None:
        super().__init__(parent)
        self.history_store = history_store
        self.lang = lang
        self.setWindowTitle(tr(lang, "history_title"))
        self.resize(1020, 560)

        layout = QVBoxLayout(self)
        top_row = QHBoxLayout()
        title = QLabel(tr(lang, "history_title"))
        title.setFont(QFont("Segoe UI", 12, QFont.Bold))
        top_row.addWidget(title)
        top_row.addStretch()
        export_btn = QPushButton(tr(lang, "btn_export_excel"))
        export_btn.clicked.connect(self._export_excel)
        top_row.addWidget(export_btn)
        layout.addLayout(top_row)

        self.table = QTableWidget(0, 9)
        self.table.setHorizontalHeaderLabels([
            "Thời gian", "Loại thao tác", "Mã NV", "Họ và tên", "Phòng",
            "Loại máy", "Ổ USB", "Kết quả", "Lý do / Ghi chú",
        ])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        layout.addWidget(self.table, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        close_btn = QPushButton(tr(lang, "btn_close"))
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

        self._load_rows()

    def _load_rows(self) -> None:
        rows = self.history_store.list_recent(limit=300)
        self.table.setRowCount(len(rows))
        for r_idx, e in enumerate(rows):
            vals = [
                e.timestamp, e.action_type, e.employee_code, e.full_name, e.section,
                e.machine_name, e.usb_drives, e.result, e.reason or e.details[:100],
            ]
            for c_idx, v in enumerate(vals):
                item = QTableWidgetItem(str(v))
                if c_idx == 7:
                    item.setForeground(Qt.darkGreen if v == "OK" else Qt.red)
                self.table.setItem(r_idx, c_idx, item)

    def _export_excel(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            tr(self.lang, "btn_export_excel"),
            "lich_su_kiem_tra_usb.xlsx",
            "Excel Files (*.xlsx)",
        )
        if not path:
            return
        try:
            count = self.history_store.export_excel(path)
            QMessageBox.information(self, tr(self.lang, "msg_info"), f"Đã xuất {count} dòng ra:\n{path}")
        except Exception as exc:
            QMessageBox.critical(self, tr(self.lang, "msg_error"), str(exc))


class AddMachineDialog(QDialog):
    """Create a new (WARNING) SOFT machine folder and/or attach 4-char firmware codes."""

    def __init__(
        self,
        parent=None,
        *,
        catalog: Optional[MachineCatalog] = None,
        warning_soft_root: str = "",
        existing_machines: Optional[List[str]] = None,
        prefill_codes: Optional[List[str]] = None,
        sample_files: Optional[List[str]] = None,
        lang: str = "vi",
    ) -> None:
        super().__init__(parent)
        self.lang = lang
        self.warning_soft_root = warning_soft_root
        self.catalog = catalog or MachineCatalog(warning_soft_root=warning_soft_root)
        self.registered_machine: str = ""
        self.registered_codes: List[str] = []

        self.setWindowTitle(tr(lang, "add_machine_title"))
        self.setMinimumWidth(520)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        if sample_files:
            samples = ", ".join(sample_files[:5])
            if len(sample_files) > 5:
                samples += f", +{len(sample_files) - 5}"
            banner = QLabel(
                tr(lang, "add_machine_sample_note").format(count=len(sample_files), samples=samples)
            )
            banner.setWordWrap(True)
            banner.setStyleSheet(
                "background:#FEF3C7; color:#92400E; border:1px solid #F59E0B; "
                "border-radius:6px; padding:8px; font-weight:600;"
            )
            layout.addWidget(banner)

        self.rb_new = QRadioButton(tr(lang, "add_machine_mode_new"))
        self.rb_existing = QRadioButton(tr(lang, "add_machine_mode_existing"))
        self.rb_new.setChecked(True)
        self.rb_existing.setEnabled(bool(existing_machines))
        self.rb_new.toggled.connect(self._sync_mode)
        layout.addWidget(self.rb_new)

        new_row = QHBoxLayout()
        new_row.addWidget(QLabel(tr(lang, "add_machine_name_lbl")))
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText(tr(lang, "add_machine_name_ph"))
        new_row.addWidget(self.name_edit, 1)
        layout.addLayout(new_row)

        layout.addWidget(self.rb_existing)
        self.existing_combo = QComboBox()
        for name in (existing_machines or []):
            clean = str(name).strip()
            if clean:
                self.existing_combo.addItem(clean, clean)
        layout.addWidget(self.existing_combo)

        codes_lbl = QLabel(tr(lang, "add_machine_codes_lbl"))
        codes_lbl.setWordWrap(True)
        layout.addWidget(codes_lbl)
        self.codes_edit = QLineEdit("; ".join(prefill_codes or []))
        self.codes_edit.setPlaceholderText(tr(lang, "add_machine_codes_ph"))
        layout.addWidget(self.codes_edit)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel_btn = QPushButton(tr(lang, "btn_close"))
        cancel_btn.clicked.connect(self.reject)
        self.save_btn = QPushButton(tr(lang, "add_machine_save_btn"))
        self.save_btn.setObjectName("primaryTechBtn")
        self.save_btn.clicked.connect(self._on_save)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(self.save_btn)
        layout.addLayout(btn_row)

        self._sync_mode()

    def _sync_mode(self) -> None:
        is_new = self.rb_new.isChecked()
        self.name_edit.setEnabled(is_new)
        self.existing_combo.setEnabled(not is_new and self.existing_combo.count() > 0)

    def _on_save(self) -> None:
        target_name = (
            self.name_edit.text().strip()
            if self.rb_new.isChecked()
            else self.existing_combo.currentText().strip()
        )
        raw_codes = self.codes_edit.text().strip()
        try:
            res = self.catalog.register_machine_model(
                target_name,
                raw_codes=raw_codes,
                warning_soft_root=self.warning_soft_root,
            )
        except ValueError as exc:
            QMessageBox.warning(self, tr(self.lang, "msg_warn"), str(exc))
            return
        except PermissionError as exc:
            QMessageBox.warning(self, tr(self.lang, "msg_warn"), str(exc))
            return
        except Exception as exc:
            QMessageBox.critical(self, tr(self.lang, "msg_error"), str(exc))
            return

        self.registered_machine = res.folder_name
        self.registered_codes = list(res.codes_added)
        QMessageBox.information(self, tr(self.lang, "msg_info"), res.message)
        self.accept()


class ZipExtractDialog(QDialog):
    """Import .zip downloads into (WARNING) SOFT/<Machine> or extract directly inside one folder."""

    def __init__(
        self,
        parent=None,
        default_dir: str = "",
        warning_soft_root: str = "",
        machine_names: Optional[List[str]] = None,
        catalog: Optional[MachineCatalog] = None,
        lang: str = "vi",
    ) -> None:
        super().__init__(parent)
        self.lang = lang
        self.catalog = catalog
        self._machine_names: List[str] = [str(m).strip() for m in (machine_names or []) if str(m).strip()]
        self.extracted_codes: List[str] = []
        self.target_machine: str = ""
        self.autofill_selected: bool = True
        self._selected_zip_files: List[str] = []

        self.setWindowTitle(tr(lang, "extract_title"))
        self.setMinimumWidth(620)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        # Mode selector
        self.rb_vault = QRadioButton(
            "Nhập .zip vừa tải (từ Downloads) -> Tự phân loại vào kho (WARNING) SOFT && xả nén"
        )
        self.rb_inplace = QRadioButton(
            "Giải nén trực tiếp ngay tại 1 thư mục (giữ .zip gốc trong ZIP_GOC)"
        )
        has_vault = bool(warning_soft_root and os.path.isdir(warning_soft_root))
        self.rb_vault.setChecked(has_vault)
        self.rb_inplace.setChecked(not has_vault)
        self.rb_vault.toggled.connect(self._sync_mode_ui)
        layout.addWidget(self.rb_vault)

        # Mode A group: Intake from Downloads / selected files into (WARNING) SOFT
        self.vault_group = QGroupBox("Nguồn .zip và kho đích (WARNING) SOFT")
        v_lay = QVBoxLayout(self.vault_group)

        src_row = QHBoxLayout()
        downloads_dir = Path.home() / "Downloads"
        self.src_edit = QLineEdit(str(downloads_dir) if downloads_dir.is_dir() else "")
        self.src_edit.setPlaceholderText("Chọn thư mục chứa file .zip (ví dụ Downloads)...")
        self.pick_files_btn = QPushButton("Chọn lẻ file .zip...")
        self.pick_files_btn.clicked.connect(self._pick_zip_files)
        self.pick_src_dir_btn = QPushButton("Chọn cả thư mục...")
        self.pick_src_dir_btn.clicked.connect(self._pick_src_dir)
        src_row.addWidget(self.src_edit, 1)
        src_row.addWidget(self.pick_files_btn)
        src_row.addWidget(self.pick_src_dir_btn)
        v_lay.addLayout(src_row)

        self.src_hint_lbl = QLabel("Đang quét toàn bộ file .zip trong thư mục nguồn.")
        self.src_hint_lbl.setStyleSheet("color: #475569; font-size: 9pt;")
        v_lay.addWidget(self.src_hint_lbl)

        vault_row = QHBoxLayout()
        vault_row.addWidget(QLabel("Kho đích:"))
        self.vault_edit = QLineEdit(warning_soft_root)
        self.vault_browse_btn = QPushButton("Chọn kho...")
        self.vault_browse_btn.clicked.connect(self._browse_vault)
        vault_row.addWidget(self.vault_edit, 1)
        vault_row.addWidget(self.vault_browse_btn)
        v_lay.addLayout(vault_row)

        m_row = QHBoxLayout()
        m_row.addWidget(QLabel("Loại máy đích:"))
        self.machine_override_combo = QComboBox()
        self.machine_override_combo.addItem("Tự nhận diện loại máy theo mã 4 ký tự", "")
        for name in (machine_names or []):
            clean = str(name).strip()
            if clean:
                self.machine_override_combo.addItem(clean, clean)
        m_row.addWidget(self.machine_override_combo, 1)
        self.add_machine_btn = QPushButton(tr(lang, "btn_create_machine_short"))
        self.add_machine_btn.setToolTip(tr(lang, "tip_add_machine"))
        self.add_machine_btn.clicked.connect(self._open_add_machine_dialog)
        m_row.addWidget(self.add_machine_btn)
        v_lay.addLayout(m_row)

        self.chk_archive_old = QCheckBox(
            "Tự cất bản cũ hơn cùng mã sang OLD (giữ lại nếu còn file .txt đang dùng)"
        )
        self.chk_archive_old.setChecked(True)
        v_lay.addWidget(self.chk_archive_old)

        self.chk_delete_src = QCheckBox("Xóa file .zip ở thư mục tải về sau khi đã cất vào kho")
        self.chk_delete_src.setChecked(False)
        v_lay.addWidget(self.chk_delete_src)
        layout.addWidget(self.vault_group)

        # Mode B group: In-place extraction inside one folder
        layout.addWidget(self.rb_inplace)
        self.inplace_group = QGroupBox("Thư mục giải nén trực tiếp")
        ip_lay = QVBoxLayout(self.inplace_group)
        ip_row = QHBoxLayout()
        self.path_edit = QLineEdit(default_dir)
        browse_btn = QPushButton(tr(lang, "btn_browse"))
        browse_btn.clicked.connect(self._browse)
        ip_row.addWidget(self.path_edit, 1)
        ip_row.addWidget(browse_btn)
        ip_lay.addLayout(ip_row)
        note = QLabel(
            "File .zip gốc sẽ được giữ nguyên trong thư mục con ZIP_GOC để nhóm Văn phòng đối chiếu độc lập."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #475569; font-size: 9pt;")
        ip_lay.addWidget(note)
        layout.addWidget(self.inplace_group)

        self.chk_autofill = QCheckBox("Điền luôn danh sách phần mềm vừa giải nén vào màn hình Copy USB")
        self.chk_autofill.setChecked(True)
        self.chk_autofill.setStyleSheet("font-weight: 600; color: #0F172A;")
        layout.addWidget(self.chk_autofill)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        close_btn = QPushButton(tr(lang, "btn_close"))
        close_btn.clicked.connect(self.reject)
        self.run_btn = QPushButton(tr(lang, "extract_btn"))
        self.run_btn.setObjectName("primaryTechBtn")
        self.run_btn.clicked.connect(self._run_extract)
        btn_row.addWidget(close_btn)
        btn_row.addWidget(self.run_btn)
        layout.addLayout(btn_row)

        self._sync_mode_ui()

    def _sync_mode_ui(self) -> None:
        vault_mode = self.rb_vault.isChecked()
        self.vault_group.setEnabled(vault_mode)
        self.inplace_group.setEnabled(not vault_mode)
        self.run_btn.setText(
            "Kiểm tra, phân loại && Giải nén vào kho" if vault_mode else tr(self.lang, "extract_btn")
        )

    def _pick_zip_files(self) -> None:
        start_dir = self.src_edit.text().strip() or str(Path.home() / "Downloads")
        files, _ = QFileDialog.getOpenFileNames(
            self, "Chọn các file .zip phần mềm", start_dir, "ZIP Archives (*.zip)"
        )
        if files:
            self._selected_zip_files = list(files)
            self.src_edit.setText(os.path.dirname(files[0]))
            self.src_hint_lbl.setText(f"Đang chọn {len(files)} file .zip lẻ.")

    def _pick_src_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục chứa file .zip", self.src_edit.text().strip())
        if folder:
            self._selected_zip_files = []
            self.src_edit.setText(folder)
            self.src_hint_lbl.setText("Đang quét toàn bộ file .zip trong thư mục nguồn.")

    def _browse_vault(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục kho (WARNING) SOFT", self.vault_edit.text().strip())
        if folder:
            self.vault_edit.setText(folder)

    def _register_combo_machine(self, folder_name: str, *, select: bool = False) -> None:
        if not folder_name:
            return
        idx = self.machine_override_combo.findData(folder_name)
        if idx < 0:
            self.machine_override_combo.addItem(folder_name, folder_name)
            idx = self.machine_override_combo.findData(folder_name)
        if folder_name not in self._machine_names:
            self._machine_names.append(folder_name)
        if select and idx >= 0:
            self.machine_override_combo.setCurrentIndex(idx)

    def _open_add_machine_dialog(self) -> None:
        vault_root = self.vault_edit.text().strip()
        if not vault_root or not os.path.isdir(vault_root):
            QMessageBox.warning(self, tr(self.lang, "msg_warn"), "Hãy chọn thư mục kho (WARNING) SOFT hợp lệ.")
            return
        cat = self.catalog or MachineCatalog(warning_soft_root=vault_root)
        dlg = AddMachineDialog(
            self,
            catalog=cat,
            warning_soft_root=vault_root,
            existing_machines=list(self._machine_names),
            lang=self.lang,
        )
        if dlg.exec_() == QDialog.Accepted and dlg.registered_machine:
            self._register_combo_machine(dlg.registered_machine, select=True)

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr(self.lang, "extract_title"), self.path_edit.text().strip())
        if folder:
            self.path_edit.setText(folder)

    def _run_extract(self) -> None:
        self.autofill_selected = self.chk_autofill.isChecked()
        if self.rb_vault.isChecked():
            self._run_vault_intake()
            return
        self._run_inplace_extract()

    def _run_vault_intake(self) -> None:
        vault_root = self.vault_edit.text().strip()
        if not vault_root or not os.path.isdir(vault_root):
            QMessageBox.warning(self, tr(self.lang, "msg_warn"), "Hãy chọn thư mục kho (WARNING) SOFT hợp lệ.")
            return

        if self._selected_zip_files:
            zip_paths = list(self._selected_zip_files)
        else:
            src_dir = self.src_edit.text().strip()
            if not src_dir or not os.path.isdir(src_dir):
                QMessageBox.warning(self, tr(self.lang, "msg_warn"), "Hãy chọn file .zip hoặc thư mục nguồn hợp lệ.")
                return
            zip_paths = [
                os.path.join(src_dir, name)
                for name in sorted(os.listdir(src_dir))
                if name.lower().endswith(".zip") and os.path.isfile(os.path.join(src_dir, name))
            ]

        if not zip_paths:
            QMessageBox.warning(self, tr(self.lang, "msg_warn"), "Không tìm thấy file .zip nào để xử lý.")
            return

        override = str(self.machine_override_combo.currentData() or "").strip() or None
        cat = self.catalog or MachineCatalog(warning_soft_root=vault_root)
        cat.ensure_loaded()

        if override is None:
            unknown_names: List[str] = []
            suggested_codes: List[str] = []
            seen_codes: set[str] = set()
            for zp in zip_paths:
                if not zp.lower().endswith(".zip") or not os.path.isfile(zp):
                    continue
                if not verify_zip_integrity(zp):
                    continue
                fname = os.path.basename(zp)
                if not cat.classify_firmware_filename(fname):
                    unknown_names.append(fname)
                    canon = extract_canonical_model_code(fname)
                    if canon and canon not in seen_codes:
                        seen_codes.add(canon)
                        suggested_codes.append(canon)
            if unknown_names:
                learn_dlg = AddMachineDialog(
                    self,
                    catalog=cat,
                    warning_soft_root=vault_root,
                    existing_machines=list(self._machine_names),
                    prefill_codes=suggested_codes,
                    sample_files=unknown_names,
                    lang=self.lang,
                )
                if learn_dlg.exec_() == QDialog.Accepted and learn_dlg.registered_machine:
                    self._register_combo_machine(learn_dlg.registered_machine, select=False)

        try:
            rep = sort_zip_files_into_vault(
                zip_paths,
                vault_root,
                catalog=cat,
                target_machine_override=override,
                delete_source=self.chk_delete_src.isChecked(),
                archive_superseded=self.chk_archive_old.isChecked(),
            )
        except Exception as exc:
            QMessageBox.critical(self, tr(self.lang, "msg_error"), str(exc))
            return

        lines: List[str] = []
        if rep.sorted_items:
            machines = sorted({item["machine"] for item in rep.sorted_items})
            lines.append(f"Đã kiểm tra và giải nén {len(rep.sorted_items)} file .zip vào: {', '.join(machines)}.")
            self.extracted_codes = [item["stem"] for item in rep.sorted_items]
            self.target_machine = machines[0] if len(machines) == 1 else ""
        if rep.archived_old:
            lines.append(f"Đã cất {len(rep.archived_old)} bản cũ vào OLD.")
        if rep.kept_referenced:
            lines.append(
                f"Giữ lại {len(rep.kept_referenced)} bản vẫn đang dùng trong file .txt hướng xuất."
            )
        if rep.unclassified:
            lines.append(
                f"Chưa nhận diện được loại máy ({len(rep.unclassified)} file): "
                + ", ".join(rep.unclassified[:8])
                + "\nHãy chọn thủ công ở ô 'Loại máy đích' rồi chạy lại."
            )
        if rep.corrupt_zips:
            lines.append(
                f"File .zip bị hỏng, không mở được ({len(rep.corrupt_zips)} file): " + ", ".join(rep.corrupt_zips[:8])
            )

        msg = "\n".join(lines) or "Không có file nào được xử lý."
        if rep.sorted_items:
            QMessageBox.information(self, tr(self.lang, "msg_info"), msg)
            self.accept()
        else:
            QMessageBox.warning(self, tr(self.lang, "msg_warn"), msg)

    def _run_inplace_extract(self) -> None:
        folder = self.path_edit.text().strip()
        if not folder:
            QMessageBox.warning(self, tr(self.lang, "msg_warn"), "Hãy chọn thư mục chứa file .zip.")
            return
        try:
            has_zip, txt_path, folders = extract_all_zip(folder, archive_subdir="ZIP_GOC")
            if has_zip:
                self.extracted_codes = list(folders)
                self.target_machine = ""
                QMessageBox.information(
                    self,
                    tr(self.lang, "msg_info"),
                    f"Đã giải nén {len(folders)} file .zip.\n"
                    f"Bản gốc đã chuyển vào thư mục ZIP_GOC.\n"
                    f"Danh sách đã lưu tại:\n{txt_path}",
                )
                self.accept()
            else:
                QMessageBox.warning(self, tr(self.lang, "msg_warn"), "Không tìm thấy file .zip nào trong thư mục đã chọn.")
        except Exception as exc:
            QMessageBox.critical(self, tr(self.lang, "msg_error"), str(exc))
