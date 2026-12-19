"""SQLite audit history store (shared PE folder + local mirror) with Excel export."""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill

from core.config import LOCAL_HISTORY_DB, SHARED_APP_DATA_DIR
from core.logger import write_log


@dataclass
class HistoryEntry:
    """Single copy or USB double-check audit event."""

    action_type: str  # "COPY_USB" | "OFFICE_DOUBLE_CHECK" | "KY_THUAT_TU_KIEM_TRA_GAP"
    employee_code: str
    full_name: str
    section: str
    machine_name: str
    software_list: str
    usb_drives: str
    result: str  # "OK" | "NG"
    reason: str = ""
    details: str = ""
    timestamp: str = ""
    id: int | None = None


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS usb_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    action_type TEXT NOT NULL,
    employee_code TEXT NOT NULL,
    full_name TEXT NOT NULL,
    section TEXT NOT NULL,
    machine_name TEXT NOT NULL,
    software_list TEXT NOT NULL,
    usb_drives TEXT NOT NULL,
    result TEXT NOT NULL,
    reason TEXT DEFAULT '',
    details TEXT DEFAULT ''
);
"""


class HistoryStore:
    """Persist USB copy & check records locally and mirror to shared PE NAS directory."""

    def __init__(
        self,
        local_db_path: Optional[str] = None,
        shared_dir: Optional[str] = None,
    ) -> None:
        self.local_db_path = local_db_path or LOCAL_HISTORY_DB
        self.shared_dir = shared_dir if shared_dir is not None else SHARED_APP_DATA_DIR
        self._ensure_db(self.local_db_path)

    def _get_shared_db_path(self) -> Optional[str]:
        if not self.shared_dir:
            return None
        try:
            os.makedirs(self.shared_dir, exist_ok=True)
            path = os.path.join(self.shared_dir, "usb_check_history.db")
            self._ensure_db(path)
            return path
        except OSError:
            return None

    @staticmethod
    def _ensure_db(db_path: str) -> None:
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        with closing(sqlite3.connect(db_path, timeout=5.0)) as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute(_SCHEMA_SQL)
            conn.commit()

    def record(self, entry: HistoryEntry) -> str:
        """Write entry to local DB and best-effort shared NAS DB."""
        ts = entry.timestamp or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        params = (
            ts,
            entry.action_type,
            entry.employee_code,
            entry.full_name,
            entry.section,
            entry.machine_name,
            entry.software_list,
            entry.usb_drives,
            entry.result,
            entry.reason,
            entry.details,
        )
        insert_sql = (
            "INSERT INTO usb_history "
            "(timestamp, action_type, employee_code, full_name, section, machine_name, "
            "software_list, usb_drives, result, reason, details) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);"
        )
        with closing(sqlite3.connect(self.local_db_path, timeout=5.0)) as conn:
            conn.execute(insert_sql, params)
            conn.commit()

        shared_db = self._get_shared_db_path()
        if shared_db and os.path.abspath(shared_db) != os.path.abspath(self.local_db_path):
            try:
                with closing(sqlite3.connect(shared_db, timeout=5.0)) as conn:
                    conn.execute(insert_sql, params)
                    conn.commit()
                return shared_db
            except Exception as exc:
                write_log(f"Shared history write failed, kept local copy: {exc}", error=True)
        return self.local_db_path

    def list_recent(self, limit: int = 200) -> List[HistoryEntry]:
        """Return newest history records preferring shared DB if accessible."""
        target_db = self.local_db_path
        shared_db = self._get_shared_db_path()
        if shared_db and os.path.isfile(shared_db):
            target_db = shared_db
        with closing(sqlite3.connect(target_db, timeout=5.0)) as conn:
            rows = conn.execute(
                "SELECT id, timestamp, action_type, employee_code, full_name, section, "
                "machine_name, software_list, usb_drives, result, reason, details "
                "FROM usb_history ORDER BY id DESC LIMIT ?;",
                (int(limit),),
            ).fetchall()
        return [
            HistoryEntry(
                id=r[0],
                timestamp=r[1],
                action_type=r[2],
                employee_code=r[3],
                full_name=r[4],
                section=r[5],
                machine_name=r[6],
                software_list=r[7],
                usb_drives=r[8],
                result=r[9],
                reason=r[10] or "",
                details=r[11] or "",
            )
            for r in rows
        ]

    def export_excel(self, output_path: str, limit: int = 1000) -> int:
        """Export history rows to a formatted .xlsx file and return row count."""
        rows = self.list_recent(limit=limit)
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Lịch sử USB"
        headers = [
            "Thời gian",
            "Loại thao tác",
            "Mã NV",
            "Họ và tên",
            "Phòng",
            "Loại máy",
            "Danh sách phần mềm",
            "Ổ USB",
            "Kết quả",
            "Lý do kiểm tra gấp",
            "Chi tiết",
        ]
        fill = PatternFill("solid", fgColor="1E3A5F")
        font_h = Font(name="Segoe UI", size=10, bold=True, color="FFFFFF")
        for c_idx, h in enumerate(headers, start=1):
            cell = ws.cell(1, c_idx, h)
            cell.fill = fill
            cell.font = font_h
            cell.alignment = Alignment(horizontal="center", vertical="center")
        for r_idx, e in enumerate(rows, start=2):
            vals = [
                e.timestamp,
                e.action_type,
                e.employee_code,
                e.full_name,
                e.section,
                e.machine_name,
                e.software_list,
                e.usb_drives,
                e.result,
                e.reason,
                e.details,
            ]
            for c_idx, v in enumerate(vals, start=1):
                ws.cell(r_idx, c_idx, v)
        ws.auto_filter.ref = f"A1:K{max(2, len(rows) + 1)}"
        widths = [20, 26, 12, 22, 22, 16, 36, 14, 10, 28, 45]
        for idx, w in enumerate(widths, start=1):
            ws.column_dimensions[openpyxl.utils.get_column_letter(idx)].width = w
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        wb.save(output_path)
        wb.close()
        return len(rows)
