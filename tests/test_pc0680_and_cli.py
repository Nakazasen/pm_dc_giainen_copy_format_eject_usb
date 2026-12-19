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

    # Busy hotplug refresh guard & status/checkstate preservation by (drive, volume_serial)
    from PyQt5.QtCore import Qt
    from gui import copy_usb_view as copy_view_mod
    from services.usb_manager import USBDriveInfo

    usb_seq = [
        [USBDriveInfo("E:", "U1", "FAT32", 1024, 512, "SER1"), USBDriveInfo("F:", "U2", "FAT32", 1024, 512, "SER2")],
        [USBDriveInfo("E:", "U1", "FAT32", 1024, 512, "SER1"), USBDriveInfo("F:", "U2", "FAT32", 1024, 512, "SER2"), USBDriveInfo("G:", "U3", "FAT32", 1024, 512, "SER3")],
        [],
        [USBDriveInfo("H:", "U_NEW", "FAT32", 1024, 512, "SER_NEW")],
    ]
    calls = {"scan": 0}

    def fake_list_usb():
        idx = min(calls["scan"], len(usb_seq) - 1)
        calls["scan"] += 1
        return usb_seq[idx]

    monkeypatch.setattr(copy_view_mod, "list_usb_drives", fake_list_usb)
    w_tech.copy_view.refresh_usb_list()
    assert w_tech.copy_view.usb_table.rowCount() == 2
    w_tech.copy_view.usb_table.item(0, 0).setCheckState(Qt.Unchecked)
    w_tech.copy_view._mark_drive_status("E:", "ĐẠT (OK)", True)
    w_tech.copy_view._mark_drive_status("F:", "KHÔNG ĐẠT (NG)", False)

    # When USB worker is busy, hotplug refresh must defer without scanning
    monkeypatch.setattr(w_tech, "is_usb_busy", lambda: True)
    prev_scans = calls["scan"]
    w_tech._refresh_active_usb_lists()
    assert calls["scan"] == prev_scans

    # When idle, refresh preserves E:/F: states and auto-checks newly plugged G:
    monkeypatch.setattr(w_tech, "is_usb_busy", lambda: False)
    w_tech._refresh_active_usb_lists()
    assert w_tech.copy_view.usb_table.rowCount() == 3
    assert w_tech.copy_view.usb_table.item(0, 0).checkState() == Qt.Unchecked
    assert w_tech.copy_view.usb_table.item(0, 4).text() == "ĐẠT (OK)"
    assert w_tech.copy_view.usb_table.item(1, 0).checkState() == Qt.Checked
    assert w_tech.copy_view.usb_table.item(1, 4).text() == "KHÔNG ĐẠT (NG)"
    assert w_tech.copy_view.usb_table.item(2, 0).checkState() == Qt.Checked

    # Post-NG empty-hub reset: unplugging all USBs resets select_all_chk,
    # and the replacement USB plugged in next is auto-checked.
    w_tech.copy_view._last_failed_drives = ["F:"]
    w_tech.copy_view.select_all_chk.setChecked(False)
    w_tech.copy_view.refresh_usb_list()
    assert w_tech.copy_view.usb_table.rowCount() == 0
    assert w_tech.copy_view.select_all_chk.isChecked() is True
    w_tech.copy_view.refresh_usb_list()
    assert w_tech.copy_view.usb_table.rowCount() == 1
    assert w_tech.copy_view.usb_table.item(0, 0).checkState() == Qt.Checked
    assert w_tech.copy_view.get_selected_drives() == ["H:"]

    # Retry must strictly respect table checkboxes (never format unchecked F:)
    from PyQt5.QtGui import QCloseEvent
    from PyQt5.QtWidgets import QMessageBox
    from gui import main_window as mw_mod

    w_tech.copy_view._last_source_root = str(tmp_path)
    w_tech.copy_view._last_software_list = ["SC4N_S000.D01.004"]
    w_tech.copy_view._last_failed_drives = ["F:"]
    usb_seq.append([
        USBDriveInfo("F:", "OLD_BAD", "FAT32", 1024, 512, "SER_BAD"),
        USBDriveInfo("H:", "NEW_OK", "FAT32", 1024, 512, "SER_NEW"),
    ])
    w_tech.copy_view.refresh_usb_list()
    w_tech.copy_view.usb_table.item(0, 0).setCheckState(Qt.Unchecked)
    w_tech.copy_view.usb_table.item(1, 0).setCheckState(Qt.Checked)
    captured_retry = {}

    def fake_start(self_worker):
        captured_retry["drives"] = self_worker.fn

    class DummyWorker:
        def __init__(self, fn):
            self.fn = fn
            self.step_changed = types.SimpleNamespace(connect=lambda *a, **k: None)
            self.progress = types.SimpleNamespace(connect=lambda *a, **k: None)
            self.finished_ok = types.SimpleNamespace(connect=lambda *a, **k: None)
            self.failed = types.SimpleNamespace(connect=lambda *a, **k: None)

        def start(self):
            captured_retry["started"] = True

    import types

    captured_pipeline_args = {}
    monkeypatch.setattr(
        copy_view_mod,
        "run_copy_verify_eject_pipeline",
        lambda **kw: captured_pipeline_args.update(kw),
    )
    monkeypatch.setattr(copy_view_mod, "TaskWorker", DummyWorker)
    w_tech.copy_view._start_pipeline(retry_only=True)
    captured_pipeline_args.clear()
    # Execute worker callable directly without spinning a real QThread
    w_tech.copy_view._worker.fn()
    assert captured_pipeline_args["usb_drives"] == ["H:"]
    w_tech.copy_view._worker = None

    # Busy closeEvent must ignore close and warn user
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(w_tech, "is_usb_busy", lambda: True)
    close_ev = QCloseEvent()
    w_tech.closeEvent(close_ev)
    assert close_ev.isAccepted() is False
    monkeypatch.setattr(w_tech, "is_usb_busy", lambda: False)

    w_tech.close()

    # Live roster sync upgrades an initially unregistered user into TECH immediately
    w_unreg = MainWindow(roster_manager=roster, history_store=hist, windows_username_override="t990009", check_updates=False)
    assert w_unreg.user.is_registered is False
    assert w_unreg.copy_view is None
    wb2 = openpyxl.load_workbook(xlsx)
    ws2 = wb2["DS KDTVN"]
    ws2.append([4, "VN990009", "D_New", "Dave", "KTCT Cơ 2", "Cơ 2.1", "", "PE", "Polaris", "1412000089", r"D\t990009", "t990009", "d@example.test", ""])
    wb2.save(xlsx)
    wb2.close()
    w_unreg._sync_roster()
    assert w_unreg.user.is_registered is True
    assert w_unreg.user.role == "TECH"
    assert w_unreg.copy_view is not None
    assert w_unreg.unregistered_banner.isVisible() is False
    assert mw_mod is not None
    w_unreg.close()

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


def test_inbox_sorter_protects_higher_and_txt_referenced_versions(tmp_path):
    inbox = tmp_path / "inbox"
    vault = tmp_path / "vault"
    iris_zip_goc = vault / "Iris" / "ZIP_GOC"
    inbox.mkdir()
    iris_zip_goc.mkdir(parents=True)
    cat = MachineCatalog(dict_excel_path="", cache_file=str(tmp_path / "mc4.json"))

    # Case 1: Existing higher version (.706) must NOT be archived when importing older (.613)
    _make_zip(iris_zip_goc / "S2XC_81XM.004.706.zip", {"v706.bin": b"706"})
    _make_zip(inbox / "S2XC_81XM.004.613.zip", {"v613.bin": b"613"})
    rep1 = sort_zip_files_into_vault(
        [str(inbox / "S2XC_81XM.004.613.zip")],
        str(vault),
        catalog=cat,
        target_machine_override="Iris",
    )
    assert rep1.archived_old == []
    assert (iris_zip_goc / "S2XC_81XM.004.706.zip").is_file()
    assert (iris_zip_goc / "S2XC_81XM.004.613.zip").is_file()

    # Case 2: Existing older version (.613) referenced by an active .txt must NOT be archived when newer (.800) arrives
    (vault / "Iris" / "shipment_ecn1.txt").write_text("S2XC_81XM.004.613\n", encoding="utf-8")
    _make_zip(inbox / "S2XC_81XM.004.800.zip", {"v800.bin": b"800"})
    rep2 = sort_zip_files_into_vault(
        [str(inbox / "S2XC_81XM.004.800.zip")],
        str(vault),
        catalog=cat,
        target_machine_override="Iris",
    )
    assert "Iris/S2XC_81XM.004.613.zip" in rep2.kept_referenced
    assert "Iris/S2XC_81XM.004.706.zip" in rep2.archived_old
    assert (iris_zip_goc / "S2XC_81XM.004.613.zip").is_file()
    assert (iris_zip_goc / "S2XC_81XM.004.800.zip").is_file()
    assert (vault / "Iris" / "OLD" / "S2XC_81XM.004.706.zip").is_file()


def test_normalize_family_preserves_new_vault_folders_and_df_order():
    from core.machine_catalog import _normalize_family_to_folder

    existing = ["Iris", "IrisExp", "Polaris", "Polaris2", "Virgo", "Virgo2", "DF", "IrisGSA"]
    assert _normalize_family_to_folder("IrisExp", existing) == "IrisExp"
    assert _normalize_family_to_folder("Iris Exp", existing) == "IrisExp"
    assert _normalize_family_to_folder("Polaris2", existing) == "Polaris2"
    assert _normalize_family_to_folder("IrisGSA", existing) == "IrisGSA"
    assert _normalize_family_to_folder("VIRGO2", existing) == "Virgo2"
    assert _normalize_family_to_folder("Iris 2024", existing) == "Iris"
    assert _normalize_family_to_folder("Polaris Next", existing) == "Polaris"
    assert _normalize_family_to_folder("DF IRIS", existing) == "DF"
    assert _normalize_family_to_folder("DPIris", existing) == "Iris"


def test_machine_catalog_dynamic_excel_sync_and_5char_s_prefix(tmp_path):
    from pc0680_box_sync.inbox_sorter import _package_family_key

    vault = tmp_path / "vault"
    (vault / "Iris").mkdir(parents=True)
    (vault / "DF").mkdir(parents=True)
    (vault / "IrisExp").mkdir(parents=True)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Master"
    ws.append(["Tên máy", "Cột B", "Cột C", "Mã máy"])
    ws.append(["DF IRIS", "", "", "03V8;03RV"])
    ws.append(["Iris 2024", "", "", "0C2G"])
    ws.append(["IrisGSA", "", "", "C2KA; C2SA"])
    ws.append(["IrisExp", "", "", "C9EX; 0C9F"])
    dict_xlsx = tmp_path / "file_loaimay_nhommail.xlsx"
    wb.save(dict_xlsx)
    wb.close()

    cache_fp = str(tmp_path / "mc_dyn.json")
    cat = MachineCatalog(dict_excel_path=str(dict_xlsx), cache_file=cache_fp, warning_soft_root=str(vault))
    assert cat.ensure_loaded() is True
    assert cat.classify_firmware_filename("SC2KA_S000.001.001.zip") == "Iris"
    assert cat.classify_firmware_filename("C2KA_81VN.001.001.zip") == "Iris"
    assert cat.classify_firmware_filename("SC9EX_S000.001.001.zip") == "IrisExp"
    assert cat.classify_firmware_filename("S3V8_9200.006.001.zip") == "DF"
    assert cat.classify_firmware_filename("D3V8_9200.006.001.zip") == "DF"
    assert _package_family_key("SC2KA_S000.001.001.zip") == _package_family_key("C2KA_S000.001.002.zip")

    # Adding IrisGSA folder dynamically without touching Excel triggers re-sync on ensure_loaded()
    (vault / "IrisGSA").mkdir()
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    _make_zip(inbox / "SC2KA_S000.001.001.zip", {"gsa.bin": b"GSA"})
    cat2 = MachineCatalog(dict_excel_path=str(dict_xlsx), cache_file=cache_fp, warning_soft_root=str(vault))
    rep = sort_zip_files_into_vault([str(inbox / "SC2KA_S000.001.001.zip")], str(vault), catalog=cat2)
    assert len(rep.sorted_items) == 1
    assert rep.sorted_items[0]["machine"] == "IrisGSA"
    assert (vault / "IrisGSA" / "ZIP_GOC" / "SC2KA_S000.001.001.zip").is_file()


def test_list_machine_folders_prioritize_exact_normalized_family(tmp_path):
    from core.machine_catalog import list_machine_folders

    for name in ("6th", "6th A3", "Alpha", "Iris", "IrisExp", "Polaris", "Polaris2", "Virgo", "Virgo2"):
        (tmp_path / name).mkdir()

    names_iris24 = [n for n, _ in list_machine_folders(str(tmp_path), prioritize_names=["Iris 2024"])]
    assert names_iris24[0] == "Iris"
    assert names_iris24.index("IrisExp") > names_iris24.index("Alpha")

    names_irisexp = [n for n, _ in list_machine_folders(str(tmp_path), prioritize_names=["IrisExp"])]
    assert names_irisexp[0] == "IrisExp"
    assert names_irisexp.index("Iris") > names_irisexp.index("Alpha")

    names_virgo2 = [n for n, _ in list_machine_folders(str(tmp_path), prioritize_names=["VIRGO2"])]
    assert names_virgo2[0] == "Virgo2"
    assert names_virgo2.index("Virgo") > names_virgo2.index("Alpha")

    names_polaris = [n for n, _ in list_machine_folders(str(tmp_path), prioritize_names=["6th A4 Next"])]
    assert names_polaris == ["Polaris", "6th", "6th A3", "Alpha", "Iris", "IrisExp", "Polaris2", "Virgo", "Virgo2"]


def test_main_window_sync_roster_syncs_machine_catalog(tmp_path, monkeypatch):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PyQt5.QtWidgets import QApplication, QMessageBox
    from gui.main_window import MainWindow

    _ = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)

    vault = tmp_path / "vault"
    (vault / "Polaris").mkdir(parents=True)

    wb_r = openpyxl.Workbook()
    ws_r = wb_r.active
    ws_r.title = "DS KDTVN"
    ws_r.append([])
    ws_r.append([])
    ws_r.append([])
    ws_r.append(["STT", "Mã nhân viên", "Mã thành viên", "Họ và tên", "Phòng", "Phòng ban", "Công đoạn mặc định", "Bộ phận", "Dòng máy", "Mã code", "Tài khoản Windows", "Tài khoản TVN", "Mail", "Quyền"])
    ws_r.append([1, "VN990002", "B_Tech", "Bob", "KTCT Cơ 2", "Cơ 2.1", "", "PE", "Polaris", "1412000089", r"D\t990002", "t990002", "b@example.test", ""])
    roster_xlsx = tmp_path / "roster.xlsx"
    wb_r.save(roster_xlsx)
    wb_r.close()

    wb_m = openpyxl.Workbook()
    ws_m = wb_m.active
    ws_m.title = "Master"
    ws_m.append(["Tên máy", "Cột B", "Cột C", "Mã máy"])
    ws_m.append(["Polaris Next", "", "", "0C0V"])
    dict_xlsx = tmp_path / "dict.xlsx"
    wb_m.save(dict_xlsx)
    wb_m.close()

    roster = RosterManager(excel_paths=[str(roster_xlsx)], cache_file=str(tmp_path / "rc.json"))
    roster.sync_from_excel()
    cat = MachineCatalog(dict_excel_path=str(dict_xlsx), cache_file=str(tmp_path / "mc_ui.json"), warning_soft_root=str(vault))
    hist = HistoryStore(local_db_path=str(tmp_path / "h_ui.db"), shared_dir="")

    win = MainWindow(
        roster_manager=roster,
        machine_catalog=cat,
        history_store=hist,
        windows_username_override="t990002",
        check_updates=False,
    )
    assert win.machine_catalog.classify_firmware_filename("SC8P2_S000.001.001.zip") is None

    (vault / "Polaris2").mkdir()
    wb_m2 = openpyxl.load_workbook(dict_xlsx)
    wb_m2["Master"].append(["Polaris2", "", "", "C8P2"])
    wb_m2.save(dict_xlsx)
    wb_m2.close()

    win._sync_roster()
    assert win.machine_catalog.classify_firmware_filename("SC8P2_S000.001.001.zip") == "Polaris2"
    win.close()


def test_extract_canonical_code_and_validate_machine_name():
    from core.machine_catalog import extract_canonical_model_code, validate_machine_name

    assert extract_canonical_model_code("SC9X_S000.001.001_BOOTIN.zip") == "0C9X"
    assert extract_canonical_model_code("SC9X") == "0C9X"
    assert extract_canonical_model_code("C9X") == "0C9X"
    assert extract_canonical_model_code("0C9X") == "0C9X"
    assert extract_canonical_model_code("SC2KA_81XM.001.001.zip") == "C2KA"
    assert extract_canonical_model_code("D3V8_9200.006.001.zip") == "03V8"
    assert extract_canonical_model_code("BAD!!") == ""

    assert validate_machine_name(" IrisExp ") == "IrisExp"
    for bad in ("", "   ", "../bad", "a/b", r"a\b", "C:x", "CON", "con.txt", "OLD", "ZIP_GOC", "DA_GIAI_NEN", "Iris*", "Iris."):
        with pytest.raises(ValueError):
            validate_machine_name(bad)


def test_register_machine_model_excel_merge_locked_fallback_and_isolation(tmp_path, monkeypatch):
    import core.machine_catalog as mc_mod

    vault = tmp_path / "vault"
    vault.mkdir()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Master"
    ws.append(["Tên máy", "Cột B", "Cột C", "Mã máy"])
    ws.append(["Polaris", "", "", "0C0V"])
    dict_xlsx = tmp_path / "dict.xlsx"
    wb.save(dict_xlsx)
    wb.close()

    shared_json = tmp_path / "custom_machine_codes.json"
    cache_fp = str(tmp_path / "mc_reg.json")
    cat = MachineCatalog(
        dict_excel_path=str(dict_xlsx),
        cache_file=cache_fp,
        warning_soft_root=str(vault),
        shared_json_path=str(shared_json),
    )

    # Confirm isolation: passing dict_excel_path/cache_file never defaults to live SHARED_APP_DATA_DIR
    cat_iso = MachineCatalog(dict_excel_path="", cache_file=str(tmp_path / "iso.json"))
    assert cat_iso.shared_json_path == ""

    # Pre-seed a file inside IrisExp to verify existing files are never deleted
    keep_file = vault / "IrisExp" / "keep.txt"
    keep_file.parent.mkdir(parents=True)
    keep_file.write_text("keep", encoding="utf-8")

    # 1. Create new model + append row in Master
    res1 = cat.register_machine_model("IrisExp", "SC9X_S000.001.001.zip; 0C9Y")
    assert res1.folder_name == "IrisExp"
    assert res1.codes_added == ["0C9X", "0C9Y"]
    assert res1.excel_updated is True
    assert res1.shared_json_updated is True
    for sub in ("ZIP_GOC", "DA_GIAI_NEN", "OLD"):
        assert (vault / "IrisExp" / sub).is_dir()
    assert keep_file.read_text(encoding="utf-8") == "keep"

    # 2. Merge new code without duplicates into existing IrisExp row
    res2 = cat.register_machine_model("IrisExp", ["0C9Y", "C9Z"])
    assert res2.excel_updated is True
    wb_chk = openpyxl.load_workbook(dict_xlsx, read_only=True, data_only=True)
    rows = [r for r in wb_chk["Master"].iter_rows(values_only=True)]
    wb_chk.close()
    irisexp_rows = [r for r in rows if r and r[0] == "IrisExp"]
    assert len(irisexp_rows) == 1
    assert irisexp_rows[0][3] == "0C9X; 0C9Y; 0C9Z"

    # 3. Simulate locked Excel (PermissionError) -> fallback to shared JSON survives sync_from_excel()
    real_load_wb = mc_mod.openpyxl.load_workbook

    def locked_load_wb(path, *args, **kwargs):
        if kwargs.get("read_only"):
            return real_load_wb(path, *args, **kwargs)
        raise PermissionError("File is locked by another user")

    monkeypatch.setattr(mc_mod.openpyxl, "load_workbook", locked_load_wb)
    res3 = cat.register_machine_model("IrisExp", "0C9W")
    assert res3.excel_updated is False
    assert res3.shared_json_updated is True

    monkeypatch.setattr(mc_mod.openpyxl, "load_workbook", real_load_wb)
    cat_fresh = MachineCatalog(
        dict_excel_path=str(dict_xlsx),
        cache_file=str(tmp_path / "mc_fresh.json"),
        warning_soft_root=str(vault),
        shared_json_path=str(shared_json),
    )
    assert cat_fresh.sync_from_excel()[0] is True
    assert cat_fresh.classify_firmware_filename("SC9W_S000.001.001.zip") == "IrisExp"


def test_role_gating_add_machine_btn_and_zip_extract_self_learn(tmp_path, monkeypatch):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PyQt5.QtWidgets import QApplication, QDialog, QMessageBox
    from gui import dialogs as dlg_mod
    from gui.main_window import MainWindow

    _ = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)

    vault = tmp_path / "vault"
    inbox = tmp_path / "inbox"
    vault.mkdir()
    inbox.mkdir()
    _make_zip(inbox / "SC9X_S000.001.001.zip", {"fw.bin": b"NEWFW"})

    wb_r = openpyxl.Workbook()
    ws_r = wb_r.active
    ws_r.title = "DS KDTVN"
    ws_r.append([])
    ws_r.append([])
    ws_r.append([])
    ws_r.append(["STT", "Mã nhân viên", "Mã thành viên", "Họ và tên", "Phòng", "Phòng ban", "Công đoạn mặc định", "Bộ phận", "Dòng máy", "Mã code", "Tài khoản Windows", "Tài khoản TVN", "Mail", "Quyền"])
    ws_r.append([1, "VN990001", "A_QL", "Alice", "Quản lý KTCT", "Quản lý KTCT", "", "PE", "", "1412000039", r"D\t990001", "t990001", "a@example.test", ""])
    ws_r.append([2, "VN990002", "B_Tech", "Bob", "KTCT Cơ 2", "Cơ 2.1", "", "PE", "Polaris", "1412000089", r"D\t990002", "t990002", "b@example.test", ""])
    roster_xlsx = tmp_path / "roster_rg.xlsx"
    wb_r.save(roster_xlsx)
    wb_r.close()

    wb_m = openpyxl.Workbook()
    ws_m = wb_m.active
    ws_m.title = "Master"
    ws_m.append(["Tên máy", "Cột B", "Cột C", "Mã máy"])
    ws_m.append(["Polaris", "", "", "0C0V"])
    dict_xlsx = tmp_path / "dict_rg.xlsx"
    wb_m.save(dict_xlsx)
    wb_m.close()

    roster = RosterManager(excel_paths=[str(roster_xlsx)], cache_file=str(tmp_path / "rc_rg.json"))
    roster.sync_from_excel()
    cat = MachineCatalog(
        dict_excel_path=str(dict_xlsx),
        cache_file=str(tmp_path / "mc_rg.json"),
        warning_soft_root=str(vault),
        shared_json_path=str(tmp_path / "shared_rg.json"),
    )
    hist = HistoryStore(local_db_path=str(tmp_path / "h_rg.db"), shared_dir="")

    # OFFICE view must NEVER expose add_machine_btn
    w_off = MainWindow(roster_manager=roster, machine_catalog=cat, history_store=hist, windows_username_override="t990001", check_updates=False)
    assert w_off.copy_view is None
    assert w_off.check_view is not None
    assert not hasattr(w_off.check_view, "add_machine_btn")
    w_off.close()

    # TECH view exposes add_machine_btn and ZipExtractDialog self-learns SC9X -> IrisExp in 1 pass
    w_tech = MainWindow(roster_manager=roster, machine_catalog=cat, history_store=hist, windows_username_override="t990002", check_updates=False)
    assert w_tech.copy_view is not None
    assert hasattr(w_tech.copy_view, "add_machine_btn")

    seen_prefill = {}

    def fake_add_exec(self_dlg):
        seen_prefill["codes"] = self_dlg.codes_edit.text()
        self_dlg.name_edit.setText("IrisExp")
        self_dlg._on_save()
        return QDialog.Accepted

    monkeypatch.setattr(dlg_mod.AddMachineDialog, "exec_", fake_add_exec)
    z_dlg = dlg_mod.ZipExtractDialog(
        w_tech,
        warning_soft_root=str(vault),
        machine_names=[],
        catalog=cat,
        lang="vi",
    )
    z_dlg.src_edit.setText(str(inbox))
    z_dlg._run_vault_intake()

    assert seen_prefill["codes"] == "0C9X"
    for sub in ("ZIP_GOC", "DA_GIAI_NEN", "OLD"):
        assert (vault / "IrisExp" / sub).is_dir()
    assert (vault / "IrisExp" / "ZIP_GOC" / "SC9X_S000.001.001.zip").is_file()
    assert (vault / "IrisExp" / "DA_GIAI_NEN" / "SC9X_S000.001.001" / "fw.bin").read_bytes() == b"NEWFW"
    assert cat.classify_firmware_filename("SC9X_S000.001.002.zip") == "IrisExp"
    assert z_dlg.target_machine == "IrisExp"
    z_dlg.close()
    w_tech.close()
