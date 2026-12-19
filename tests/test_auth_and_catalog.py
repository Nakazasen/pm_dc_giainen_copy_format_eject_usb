"""Unit tests for unified 21-column roster parsing, role routing, and machine classification."""

from __future__ import annotations

import openpyxl

from core.auth_roster import (
    RosterManager,
    normalize_login_to_emp_code,
    normalize_login_to_tvn,
    parse_roster_excel,
)
from core.config import compare_versions
from core.machine_catalog import MachineCatalog, discover_shipment_txt_files


def _build_synthetic_roster(path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "DS KDTVN"
    headers = [
        "STT",
        "Mã \nnhân viên\n社員番号",
        "Mã thành viên",
        "Họ và tên\n氏名",
        "Phòng",
        "Phòng ban\n課",
        "Công đoạn mặc định",
        "Bộ phận\n部門",
        "Dòng máy phụ trách(Tên máy)",
        "Mã code",
        "Tài khoản Windows",
        "Tài khoản TVN",
        "Mail",
        "Nghiệp vụ",
        "Giới tính",
        "Ngày sinh",
        "Tháng sinh",
        "Ngày vào công ty",
        "SĐT",
        "Quyền",
        "Chuyên gia miền",
    ]
    ws.append(["Title"])
    ws.append(["Subtitle"])
    ws.append([])
    ws.append(headers)
    ws.append([1, "VN990001", "Alice_QLKTCT", "Nguyen Alice", "Quản lý KTCT", "Quản lý KTCT", "", "Bộ phận kỹ thuật chế tạo", "", "1412000039", r"DOMAIN\t990001", "t990001", "alice@example.test", "Văn phòng", "Nữ", "", 1, "", "", "", ""])
    ws.append([2, "VN990002 ", "Bob_mecha2.1", "Tran Bob", "KTCT Cơ 2", "Cơ 2.1", "", "Bộ phận kỹ thuật chế tạo", "Virgo2, Spica", "1412000089", r"DOMAIN\tvn990002", "tvn990002", "bob@example.test", "Công đoạn", "Nam", "", 2, "", "", "", ""])
    ws.append([3, "VN990003", "Carol_PTHTCT", "Le Carol", "Phát triển hệ thống chế tạo", "PTHTCT", "", "Bộ phận kỹ thuật chế tạo", "", "1412000106", r"DOMAIN\tvn990003", "tvn990003", "carol@example.test", "Công đoạn", "Nữ", "", 3, "", "", "Admin", "mom"])
    ws.append([4, "VN990004", "Ken_Dien", "Sato Ken", "KTCT Điện", "KTCT Điện", "", "Bộ phận kỹ thuật chế tạo", "", "1412000040", r"DOMAIN\t980000001", "t980000001", "ken@example.test", "Công đoạn", "Nam", "", 4, "", "", "", ""])
    wb.save(path)
    wb.close()


def test_roster_parsing_and_role_routing(tmp_path):
    xlsx = tmp_path / "roster.xlsx"
    cache = tmp_path / "roster_cache.json"
    _build_synthetic_roster(xlsx)

    profiles = parse_roster_excel(str(xlsx))
    assert len(profiles) == 4

    mgr = RosterManager(excel_paths=[str(xlsx)], cache_file=str(cache))
    ok, _ = mgr.sync_from_excel()
    assert ok is True

    office = mgr.resolve_current_user("t990001")
    assert office.role == "OFFICE"
    assert office.employee_code == "VN990001"
    assert office.is_registered is True

    tech = mgr.resolve_current_user("VN990002")
    assert tech.role == "TECH"
    assert tech.assigned_machines == ["Virgo2", "Spica"]

    admin = mgr.resolve_current_user(r"DOMAIN\tvn990003")
    assert admin.role == "ADMIN"
    assert admin.is_admin is True

    jp_staff = mgr.resolve_current_user("t980000001")
    assert jp_staff.role == "TECH"
    assert jp_staff.employee_code == "VN990004"

    unknown = mgr.resolve_current_user("stranger_pc")
    assert unknown.is_registered is False
    assert unknown.role == "OFFICE"  # safe read-only fallback

    assert mgr.get_office_emails() == ["alice@example.test"]


def test_login_normalizers_and_version_tuple():
    assert normalize_login_to_tvn(r"DOMAIN\TVN990002") == "tvn990002"
    assert normalize_login_to_tvn("VN990002") == "tvn990002"
    assert normalize_login_to_emp_code("tvn990002") == "VN990002"
    assert compare_versions("1.10", "1.9") is True
    assert compare_versions("7.0.1", "7.0.0") is True
    assert compare_versions("7.0.0", "7.0.0") is False


def test_machine_catalog_classification(tmp_path):
    cat = MachineCatalog(dict_excel_path="", cache_file=str(tmp_path / "mc.json"))
    assert cat.classify_firmware_filename("SC4N_S000.D01.004_BOOTIN.zip") == "Virgo2"
    assert cat.classify_firmware_filename("SC0V_81BR.005.402.zip") == "Polaris"
    assert cat.classify_firmware_filename("SC0D_S000.005.651.zip") == "Sirius2"
    assert cat.classify_firmware_filename("SC1T_81VN.001.001.zip") == "Spica"
    assert cat.classify_firmware_filename("2Z3_81BR.001.001.zip") == "Virgo"
    assert cat.classify_firmware_filename("UNKNOWN_999.zip") is None


def test_discover_shipment_txt_skips_old_and_extracted_list(tmp_path):
    (tmp_path / "OLD").mkdir()
    (tmp_path / "OLD" / "old_list.txt").write_text("X", encoding="utf-8")
    (tmp_path / "1.old").mkdir()
    (tmp_path / "1.old" / "legacy.txt").write_text("X", encoding="utf-8")
    (tmp_path / "factoryRelease" / "dataFile").mkdir(parents=True)
    (tmp_path / "factoryRelease" / "dataFile" / "noise.txt").write_text("X", encoding="utf-8")
    (tmp_path / "STRESS TEST" / "rebootchk").mkdir(parents=True)
    (tmp_path / "STRESS TEST" / "rebootchk" / "blacklist.txt").write_text("X", encoding="utf-8")
    (tmp_path / "CommTalk").mkdir()
    (tmp_path / "CommTalk" / "Errors.txt").write_text("X", encoding="utf-8")
    (tmp_path / "source").mkdir()
    (tmp_path / "source" / "低速駆動方法.txt").write_text("X", encoding="utf-8")
    (tmp_path / "ReadMe_J.txt").write_text("X", encoding="utf-8")
    (tmp_path / "hướng dẫn copy.txt").write_text("X", encoding="utf-8")
    (tmp_path / "Trình tự thực hiện.txt").write_text("X", encoding="utf-8")
    (tmp_path / "SC4N_81BR.001.001").mkdir()
    (tmp_path / "SC4N_81BR.001.001" / "notes.txt").write_text("X", encoding="utf-8")
    (tmp_path / "ten_folder_soft_da_giai_nen.txt").write_text("Y", encoding="utf-8")
    (tmp_path / "C42_2US0.txt").write_text("SC4N_S000.D01.004", encoding="utf-8")
    sub = tmp_path / "HUONG_XUAT"
    sub.mkdir()
    (sub / "C4N_3NL0.txt").write_text("SC4N_S000.D01.004", encoding="utf-8")

    found = discover_shipment_txt_files(str(tmp_path))
    names = sorted(p.replace("\\", "/").split("/")[-1] for p in found)
    assert names == ["C42_2US0.txt", "C4N_3NL0.txt"]
