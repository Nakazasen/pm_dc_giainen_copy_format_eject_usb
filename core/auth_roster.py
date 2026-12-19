"""Unified member roster parsing, Windows identity detection, and role routing."""

from __future__ import annotations

import getpass
import json
import os
import re
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional, Sequence

import openpyxl

from core.config import ROSTER_CACHE_FILE, ROSTER_EXCEL_PATHS
from core.logger import write_log

OFFICE_DEPT_CODE = "1412000039"
OFFICE_SECTION_KEYWORD = "quản lý ktct"


@dataclass
class UserProfile:
    """Authenticated employee entry resolved from unified DS KDTVN Excel roster."""

    employee_code: str
    tvn_account: str
    windows_account: str
    member_code: str = ""
    full_name: str = ""
    department: str = ""
    section: str = ""
    sub_group: str = ""
    dept_code: str = ""
    email: str = ""
    assigned_machines: List[str] = field(default_factory=list)
    is_admin: bool = False
    role: str = "OFFICE"  # "ADMIN" | "OFFICE" | "TECH"
    is_registered: bool = True

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "UserProfile":
        machines = data.get("assigned_machines") or []
        if isinstance(machines, str):
            machines = [m.strip() for m in machines.split(",") if m.strip()]
        return cls(
            employee_code=str(data.get("employee_code") or "").strip().upper(),
            tvn_account=str(data.get("tvn_account") or "").strip().lower(),
            windows_account=str(data.get("windows_account") or "").strip(),
            member_code=str(data.get("member_code") or "").strip(),
            full_name=str(data.get("full_name") or "").strip(),
            department=str(data.get("department") or "").strip(),
            section=str(data.get("section") or "").strip(),
            sub_group=str(data.get("sub_group") or "").strip(),
            dept_code=str(data.get("dept_code") or "").strip(),
            email=str(data.get("email") or "").strip(),
            assigned_machines=[str(m).strip() for m in machines if str(m).strip()],
            is_admin=bool(data.get("is_admin", False)),
            role=str(data.get("role") or "OFFICE").upper(),
            is_registered=bool(data.get("is_registered", True)),
        )


def _clean_cell(val: object) -> str:
    if val is None or isinstance(val, bool):
        return ""
    if isinstance(val, (int, float)):
        if val == 0:
            return ""
        if isinstance(val, float) and val.is_integer():
            return str(int(val))
        return str(val).strip()
    text = str(val).strip()
    if text.lower() in {"0", "0.0", "false", "none", "null", "#n/a", "#ref!", "#value!", "#name?", "-"}:
        return ""
    return text


def normalize_login_to_tvn(raw_login: str) -> str:
    """Normalize 'DOMAIN\\tvn990001' or 'VN990001' into lowercase short login."""
    clean = str(raw_login or "").strip()
    if "\\" in clean:
        clean = clean.split("\\", 1)[-1]
    if "/" in clean:
        clean = clean.split("/", 1)[-1]
    if "@" in clean:
        clean = clean.split("@", 1)[0]
    clean = clean.strip().lower()
    if re.fullmatch(r"vn\d+", clean):
        return "t" + clean
    return clean


def normalize_login_to_emp_code(raw_login: str) -> str:
    """Normalize Windows login like 'tvn990001' into employee code 'VN990001'."""
    tvn = normalize_login_to_tvn(raw_login)
    if tvn.startswith("tvn") and tvn[3:].isdigit():
        return "VN" + tvn[3:]
    upper = tvn.upper()
    if upper.startswith("VN") and upper[2:].isdigit():
        return upper
    return upper


def determine_role(section: str, dept_code: str, raw_permission: str) -> tuple[bool, str]:
    """Return (is_admin, role) for a member row."""
    perm_low = str(raw_permission or "").strip().lower()
    if "admin" in perm_low or "quản trị" in perm_low:
        return True, "ADMIN"
    sec_low = str(section or "").strip().lower()
    code_clean = str(dept_code or "").strip()
    if OFFICE_SECTION_KEYWORD in sec_low or code_clean == OFFICE_DEPT_CODE:
        return False, "OFFICE"
    return False, "TECH"


def match_roster_headers(header_row: Sequence[object]) -> Optional[Dict[str, int]]:
    """Map unified DS KDTVN Excel headers (compatible with both old and unified schemas)."""
    col_map: Dict[str, int] = {}
    for idx, raw in enumerate(header_row):
        norm = re.sub(r"\s+", " ", _clean_cell(raw).lower())
        if not norm:
            continue
        if any(k in norm for k in ("mã nhân viên", "社員番号", "employee_code")):
            col_map.setdefault("employee_code", idx)
        elif "mã thành viên" in norm or "member_code" in norm:
            col_map.setdefault("member_code", idx)
        elif any(k in norm for k in ("họ và tên", "氏名", "full_name")):
            col_map.setdefault("full_name", idx)
        elif any(k in norm for k in ("bộ phận", "部門", "department")):
            col_map.setdefault("department", idx)
        elif "dòng máy" in norm or "assigned_machines" in norm:
            col_map.setdefault("assigned_machines", idx)
        elif "mã code" in norm or "dept_code" in norm:
            col_map.setdefault("dept_code", idx)
        elif "tài khoản windows" in norm or "windows account" in norm:
            col_map.setdefault("windows_account", idx)
        elif "tài khoản tvn" in norm or "tvn_account" in norm:
            col_map.setdefault("tvn_account", idx)
        elif "mail" in norm:
            col_map.setdefault("email", idx)
        elif any(k in norm for k in ("quyền", "permission", "role")):
            col_map.setdefault("permission", idx)
        elif norm == "phòng" or norm == "section":
            col_map.setdefault("section", idx)
        elif norm.startswith("phòng ban") or "課" in norm:
            col_map.setdefault("sub_group", idx)
    if "section" not in col_map and "sub_group" in col_map:
        col_map["section"] = col_map["sub_group"]
    if "employee_code" in col_map and ("full_name" in col_map or "email" in col_map):
        return col_map
    return None


def parse_roster_excel(excel_path: str) -> List[UserProfile]:
    """Read unified DS KDTVN Excel workbook into normalized UserProfile records."""
    wb = openpyxl.load_workbook(excel_path, read_only=True, data_only=True)
    try:
        sheet_name = "DS KDTVN" if "DS KDTVN" in wb.sheetnames else wb.sheetnames[0]
        ws = wb[sheet_name]
        header_map: Optional[Dict[str, int]] = None
        profiles: List[UserProfile] = []
        seen_emp: set[str] = set()

        for row_idx, row_vals in enumerate(ws.iter_rows(values_only=True), start=1):
            if header_map is None:
                if row_idx > 20:
                    break
                matched = match_roster_headers(row_vals)
                if matched:
                    header_map = matched
                continue

            def get(key: str) -> str:
                c_idx = header_map.get(key)
                if c_idx is None or c_idx >= len(row_vals):
                    return ""
                return _clean_cell(row_vals[c_idx])

            emp_code = get("employee_code").upper()
            if not emp_code or emp_code in seen_emp:
                continue
            seen_emp.add(emp_code)

            section = get("section")
            sub_group = get("sub_group") or section
            dept_code = get("dept_code")
            raw_win = get("windows_account")
            raw_tvn = get("tvn_account")
            tvn_acc = normalize_login_to_tvn(raw_tvn or raw_win or emp_code)
            win_acc = raw_win if "\\" in raw_win else f"KDTVN\\{tvn_acc}"
            raw_machines = get("assigned_machines")
            machines = [m.strip() for m in raw_machines.split(",") if m.strip()]
            is_admin, role = determine_role(section, dept_code, get("permission"))

            profiles.append(
                UserProfile(
                    employee_code=emp_code,
                    tvn_account=tvn_acc,
                    windows_account=win_acc,
                    member_code=get("member_code"),
                    full_name=get("full_name"),
                    department=get("department"),
                    section=section,
                    sub_group=sub_group,
                    dept_code=dept_code,
                    email=get("email"),
                    assigned_machines=machines,
                    is_admin=is_admin,
                    role=role,
                    is_registered=True,
                )
            )
        return profiles
    finally:
        wb.close()


class RosterManager:
    """Loads, caches, and resolves employees from the unified Excel roster."""

    def __init__(
        self,
        excel_paths: Optional[Sequence[str]] = None,
        cache_file: Optional[str] = None,
    ) -> None:
        self.excel_paths = list(excel_paths) if excel_paths is not None else list(ROSTER_EXCEL_PATHS)
        self.cache_file = cache_file or ROSTER_CACHE_FILE
        self.members: List[UserProfile] = []
        self.source_path: str = ""
        self._load_cache()

    def _load_cache(self) -> None:
        if not self.cache_file or not os.path.isfile(self.cache_file):
            return
        try:
            with open(self.cache_file, "r", encoding="utf-8") as f:
                payload = json.load(f)
            self.source_path = str(payload.get("source_path") or "")
            self.members = [UserProfile.from_dict(item) for item in (payload.get("members") or [])]
        except Exception as exc:
            write_log(f"Failed loading roster cache: {exc}", error=True)

    def _save_cache(self) -> None:
        if not self.cache_file:
            return
        try:
            os.makedirs(os.path.dirname(self.cache_file), exist_ok=True)
            with open(self.cache_file, "w", encoding="utf-8") as f:
                json.dump(
                    {"source_path": self.source_path, "members": [m.to_dict() for m in self.members]},
                    f,
                    ensure_ascii=False,
                    indent=2,
                )
        except Exception as exc:
            write_log(f"Failed saving roster cache: {exc}", error=True)

    def sync_from_excel(self) -> tuple[bool, str]:
        """Try each configured Excel path in order and refresh local cache."""
        errors: List[str] = []
        for path in self.excel_paths:
            if not path:
                continue
            try:
                if not os.path.isfile(path):
                    errors.append(f"Không thấy file: {path}")
                    continue
                parsed = parse_roster_excel(path)
                if parsed:
                    self.members = parsed
                    self.source_path = path
                    self._save_cache()
                    msg = f"Đã đồng bộ {len(parsed)} nhân sự từ {os.path.basename(path)}."
                    write_log(msg)
                    return True, msg
            except Exception as exc:
                errors.append(f"{path}: {exc}")
                write_log(f"Roster sync failed for {path}: {exc}", error=True)
        return False, " | ".join(errors) if errors else "Không có đường dẫn file danh sách nhân sự."

    def ensure_loaded(self) -> List[UserProfile]:
        if not self.members:
            self.sync_from_excel()
        return self.members

    def resolve_current_user(self, windows_username: Optional[str] = None) -> UserProfile:
        """Resolve Windows login to a UserProfile; unknown accounts default safely to read-only OFFICE."""
        raw_user = windows_username or os.getenv("USERNAME") or getpass.getuser()
        tvn = normalize_login_to_tvn(raw_user)
        emp = normalize_login_to_emp_code(raw_user)

        for member in self.members:
            if member.tvn_account.lower() == tvn or member.employee_code.upper() == emp:
                return member
            if member.windows_account.lower().endswith("\\" + tvn):
                return member

        return UserProfile(
            employee_code=emp,
            tvn_account=tvn,
            windows_account=raw_user if "\\" in raw_user else f"KDTVN\\{tvn}",
            full_name=raw_user,
            section="Chưa đăng ký trong danh sách",
            role="OFFICE",
            is_admin=False,
            is_registered=False,
        )

    def get_office_emails(self) -> List[str]:
        """Return unique active email addresses for Quản lý KTCT (1412000039)."""
        emails: List[str] = []
        seen: set[str] = set()
        for m in self.members:
            if not m.email or "@" not in m.email:
                continue
            if m.dept_code == OFFICE_DEPT_CODE or OFFICE_SECTION_KEYWORD in m.section.lower():
                low = m.email.lower()
                if low not in seen:
                    seen.add(low)
                    emails.append(m.email)
        return emails

    def get_member_by_emp_code(self, emp_code: str) -> Optional[UserProfile]:
        target = str(emp_code or "").strip().upper()
        for m in self.members:
            if m.employee_code.upper() == target:
                return m
        return None
