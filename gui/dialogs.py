"""Dialogs for OK/NG result badge, urgent self-check confirmation, history viewer, and ZIP extract."""

from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
)

from core.i18n import tr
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


class ZipExtractDialog(QDialog):
    """Extract .zip archives in a folder while keeping originals safely inside ZIP_GOC."""

    def __init__(self, parent=None, default_dir: str = "", lang: str = "vi") -> None:
        super().__init__(parent)
        self.lang = lang
        self.setWindowTitle(tr(lang, "extract_title"))
        self.setMinimumWidth(520)

        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.path_edit = QLineEdit(default_dir)
        browse_btn = QPushButton(tr(lang, "btn_browse"))
        browse_btn.clicked.connect(self._browse)
        row.addWidget(self.path_edit, 1)
        row.addWidget(browse_btn)
        layout.addLayout(row)

        note = QLabel("File .zip gốc sẽ được giữ nguyên trong thư mục con ZIP_GOC để nhóm Văn phòng đối chiếu độc lập.")
        note.setWordWrap(True)
        note.setStyleSheet("color: #475569; font-size: 9pt;")
        layout.addWidget(note)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        run_btn = QPushButton(tr(lang, "extract_btn"))
        run_btn.setObjectName("primaryTechBtn")
        run_btn.clicked.connect(self._run_extract)
        close_btn = QPushButton(tr(lang, "btn_close"))
        close_btn.clicked.connect(self.reject)
        btn_row.addWidget(close_btn)
        btn_row.addWidget(run_btn)
        layout.addLayout(btn_row)

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr(self.lang, "extract_title"))
        if folder:
            self.path_edit.setText(folder)

    def _run_extract(self) -> None:
        folder = self.path_edit.text().strip()
        if not folder:
            QMessageBox.warning(self, tr(self.lang, "msg_warn"), "Hãy chọn thư mục chứa file .zip.")
            return
        try:
            has_zip, txt_path, folders = extract_all_zip(folder, archive_subdir="ZIP_GOC")
            if has_zip:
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
