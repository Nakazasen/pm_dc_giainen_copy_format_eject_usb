"""Tests for PC0680 inbox sorter, vault audit, headless CLI, and offscreen PyQt5 role views."""

from __future__ import annotations

import json
import os
import re
import zipfile

import openpyxl
import pytest

import cli
from core.auth_roster import RosterManager
from core.machine_catalog import MachineCatalog
from pc0680_box_sync.inbox_sorter import (
    audit_warning_soft_vault,
    sort_inbox_into_vault,
    sort_zip_files_into_vault,
)
from services.history_store import HistoryStore


def _make_zip(zip_path, entries):
    with zipfile.ZipFile(zip_path, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)


def test_pc0680_sort_inbox_archives_old_and_audits_vault(tmp_path):
    inbox = tmp_path / "inbox"
    vault = tmp_path / "vault"
    inbox.mkdir()
    vault.mkdir()
    cat = MachineCatalog(dict_excel_path="", cache_file=str(tmp_path / "mc.json"))

    # Seed old version inside Virgo2/ZIP_GOC
    v2_zip = vault / "Virgo2" / "ZIP_GOC"
    v2_zip.mkdir(parents=True)
    _make_zip(v2_zip / "SC4N_S000.D01.003.zip", {"old.bin": b"v3"})

    # Drop new version + unknown + corrupt zip into inbox
    _make_zip(inbox / "SC4N_S000.D01.004.zip", {"new.bin": b"v4"})
    _make_zip(inbox / "ZZZ9_0001.zip", {"u.bin": b"?"})
    (inbox / "bad.zip").write_bytes(b"not a zip")

    rep = sort_inbox_into_vault(str(inbox), str(vault), catalog=cat)
    assert len(rep.sorted_items) == 1
    assert rep.sorted_items[0]["machine"] == "Virgo2"
    assert (vault / "Virgo2" / "ZIP_GOC" / "SC4N_S000.D01.004.zip").is_file()
    assert (vault / "Virgo2" / "DA_GIAI_NEN" / "SC4N_S000.D01.004" / "new.bin").read_bytes() == b"v4"
    assert (vault / "Virgo2" / "OLD" / "SC4N_S000.D01.003.zip").is_file()
    assert rep.unclassified == ["ZZZ9_0001.zip"]
    assert rep.corrupt_zips == ["bad.zip"]

    # Audit detects missing .zip referenced in shipment txt
    (vault / "Virgo2" / "shipment.txt").write_text("SC4N_S000.D01.004\nSC4N_81BR.001.001\n", encoding="utf-8")
    audit = audit_warning_soft_vault(str(vault))
    assert audit["ok"] is False
    assert audit["missing_count"] == 1
    assert audit["missing"][0]["missing"] == "SC4N_81BR.001.001"


def test_sort_zip_files_override_and_extracted_txt(tmp_path):
    downloads = tmp_path / "downloads"
    vault = tmp_path / "vault"
    downloads.mkdir()
    vault.mkdir()
    cat = MachineCatalog(dict_excel_path="", cache_file=str(tmp_path / "mc2.json"))
    src_zip = downloads / "CUSTOM_PKG_001.zip"
    _make_zip(src_zip, {"fw.bin": b"abc"})

    rep = sort_zip_files_into_vault(
        [str(src_zip)],
        str(vault),
        catalog=cat,
        target_machine_override="Polaris",
        delete_source=False,
    )
    assert len(rep.sorted_items) == 1
    assert rep.sorted_items[0]["machine"] == "Polaris"
    assert rep.sorted_items[0]["stem"] == "CUSTOM_PKG_001"
    assert src_zip.is_file()
    assert (vault / "Polaris" / "ZIP_GOC" / "CUSTOM_PKG_001.zip").is_file()
    assert (vault / "Polaris" / "DA_GIAI_NEN" / "CUSTOM_PKG_001" / "fw.bin").read_bytes() == b"abc"
    txt_content = (vault / "Polaris" / "ten_folder_soft_da_giai_nen.txt").read_text(encoding="utf-8")
    assert "CUSTOM_PKG_001" in txt_content


def test_cli_compare_folders_and_history(tmp_path, capsys):
    f1 = tmp_path / "f1"
    f2 = tmp_path / "f2"
    f1.mkdir()
    f2.mkdir()
    (f1 / "x.bin").write_bytes(b"1234")
    (f2 / "x.bin").write_bytes(b"1234")
    assert cli.main(["compare-folders", "--target", str(f1), "--reference", str(f2), "--json"]) == 0
    out_ok = json.loads(capsys.readouterr().out)
    assert out_ok["ok"] is True

    (f2 / "x.bin").write_bytes(b"1235")
    assert cli.main(["compare-folders", "--target", str(f1), "--reference", str(f2), "--json"]) == 2
    out_ng = json.loads(capsys.readouterr().out)
    assert out_ng["ok"] is False

    db = tmp_path / "h.db"
    assert cli.main(["audit-history", "--db-path", str(db), "--json"]) == 0


def test_gui_role_routing_offscreen(tmp_path, monkeypatch):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PyQt5.QtWidgets import QApplication
    from gui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "DS KDTVN"
    ws.append([])
    ws.append([])
    ws.append([])
    ws.append(["STT", "Mã nhân viên", "Mã thành viên", "Họ và tên", "Phòng", "Phòng ban", "Công đoạn mặc định", "Bộ phận", "Dòng máy", "Mã code", "Tài khoản Windows", "Tài khoản TVN", "Mail", "Quyền"])
    ws.append([1, "VN990001", "A_QL", "Alice", "Quản lý KTCT", "Quản lý KTCT", "", "PE", "", "1412000039", r"D\t990001", "t990001", "a@example.test", ""])
    ws.append([2, "VN990002", "B_Tech", "Bob", "KTCT Cơ 2", "Cơ 2.1", "", "PE", "Virgo2", "1412000089", r"D\t990002", "t990002", "b@example.test", ""])
    ws.append([3, "VN990003", "C_Adm", "Carol", "Phát triển hệ thống chế tạo", "PTHTCT", "", "PE", "", "1412000106", r"D\t990003", "t990003", "c@example.test", "Admin"])
    xlsx = tmp_path / "r.xlsx"
    wb.save(xlsx)
    wb.close()

    roster = RosterManager(excel_paths=[str(xlsx)], cache_file=str(tmp_path / "c.json"))
    roster.sync_from_excel()
    hist = HistoryStore(local_db_path=str(tmp_path / "h.db"), shared_dir="")

    # Office view: strictly read-only, copy_view must NOT exist
    w_off = MainWindow(roster_manager=roster, history_store=hist, windows_username_override="t990001", check_updates=False)
    assert w_off.copy_view is None
    assert w_off.check_view is not None
    assert w_off.mode_copy_btn is None
    w_off.close()

    # Tech view: copy_view only
    w_tech = MainWindow(roster_manager=roster, history_store=hist, windows_username_override="t990002", check_updates=False)
    assert w_tech.copy_view is not None
    assert w_tech.check_view is None
    assert "&&" in w_tech.copy_view.run_btn.text()
    assert "&&" in w_tech.copy_view.extract_zip_btn.text()
    assert w_tech.help_btn is not None and w_tech.help_btn.toolTip()
    assert w_tech.copy_view.run_btn.toolTip()
    guide_path = w_tech.resolve_user_guide_path()
    assert guide_path is not None and guide_path.is_file()
    assert guide_path.stat().st_size < 250_000
    guide_html = guide_path.read_text(encoding="utf-8")
    for marker in (
        "lang-vi",
        "lang-zh",
        "lang-en",
        "lang-ja",
        "sim-box",
        "togglePlay",
        "mOfficeTabs",
        "BẮT ĐẦU KIỂM TRA & NGẮT USB AN TOÀN",
        'mode: "office"',
    ):
        assert marker in guide_html
    assert "\u2014" not in guide_html
    assert "\u2013" not in guide_html
    emp_ids = {m.upper() for m in re.findall(r"\bT?VN\d{6}\b", guide_html, re.IGNORECASE)}
    assert emp_ids <= {"VN990001", "VN990002", "VN990003"}
    unc_hosts = {m.lower() for m in re.findall(r"\\\\[A-Za-z0-9][A-Za-z0-9_.-]*", guide_html)}
    assert unc_hosts <= {r"\\server"}
    assert ".local" not in guide_html.lower()
    from gui.dialogs import ZipExtractDialog
    dlg = ZipExtractDialog(w_tech, warning_soft_root=str(tmp_path), machine_names=["Polaris", "Virgo2"], lang="vi")
    assert dlg.rb_vault.isChecked()
    assert dlg.chk_autofill.isChecked()
    assert dlg.machine_override_combo.count() == 3
    dlg.close()
    for lang_idx in range(4):
        w_tech._on_lang_changed(lang_idx)
    w_tech.close()

    # Admin view: both views & switcher
    w_adm = MainWindow(roster_manager=roster, history_store=hist, windows_username_override="t990003", check_updates=False)
    assert w_adm.copy_view is not None
    assert w_adm.check_view is not None
    assert w_adm.mode_copy_btn is not None
    w_adm.close()
    assert app is not None


def test_inbox_sorter_keeps_bootin_and_normal_and_unwraps_single_root(tmp_path):
    inbox = tmp_path / "inbox"
    vault = tmp_path / "vault"
    inbox.mkdir()
    vault.mkdir()
    cat = MachineCatalog(dict_excel_path="", cache_file=str(tmp_path / "mc3.json"))

    _make_zip(inbox / "SC0V_S000.005.406.zip", {"std.bin": b"STD"})
    _make_zip(inbox / "SC0V_S000.005.406_BOOTIN.zip", {"boot.bin": b"BOOT"})
    _make_zip(inbox / "SC0V_81SE.005.402.zip", {"SC0V_81SE.005.402/lang.bin": b"LANG"})

    rep = sort_zip_files_into_vault(
        [
            str(inbox / "SC0V_S000.005.406.zip"),
            str(inbox / "SC0V_S000.005.406_BOOTIN.zip"),
            str(inbox / "SC0V_81SE.005.402.zip"),
        ],
        str(vault),
        catalog=cat,
        target_machine_override="Polaris",
    )
    assert len(rep.sorted_items) == 3
    assert rep.archived_old == []
    zip_goc = vault / "Polaris" / "ZIP_GOC"
    assert (zip_goc / "SC0V_S000.005.406.zip").is_file()
    assert (zip_goc / "SC0V_S000.005.406_BOOTIN.zip").is_file()
    # Matching single top-level directory is unwrapped to prevent double nesting
    unwrapped = vault / "Polaris" / "DA_GIAI_NEN" / "SC0V_81SE.005.402" / "lang.bin"
    assert unwrapped.is_file() and unwrapped.read_bytes() == b"LANG"
