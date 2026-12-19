"""Tests for 4-step USB pipeline, retry failed USB, HistoryStore, and OutlookNotifier."""

from __future__ import annotations

import os
import shutil
import zipfile

from services.history_store import HistoryEntry, HistoryStore
from services.outlook_notifier import OutlookNotifier
from services.pipeline_service import run_copy_verify_eject_pipeline, run_independent_usb_check


def _make_zip(zip_path, entries):
    with zipfile.ZipFile(zip_path, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)


def test_pipeline_aborts_before_format_when_package_missing(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    called_format = []

    res = run_copy_verify_eject_pipeline(
        source_root=str(vault),
        software_list=["MISSING_PKG"],
        usb_drives=["E:"],
        validate_fn=lambda d: d,
        format_fn=lambda d: called_format.append(d),
    )
    assert res.aborted_reason
    assert called_format == []


def test_pipeline_runs_4_steps_and_skips_eject_if_one_drive_ng(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    _make_zip(vault / "SC4N_S000.D01.004.zip", {"fw.bin": b"FIRMWARE_123"})

    fake_drives = {"E:": tmp_path / "usb_e", "F:": tmp_path / "usb_f"}
    for p in fake_drives.values():
        p.mkdir()

    events = []

    def fake_format(drv):
        events.append(f"format:{drv}")
        shutil.rmtree(fake_drives[drv], ignore_errors=True)
        fake_drives[drv].mkdir()

    def fake_copy(stage_dir, drv):
        events.append(f"copy:{drv}")
        if drv == "E:":
            shutil.copy2(os.path.join(stage_dir, "fw.bin"), fake_drives[drv] / "fw.bin")
        # Intentionally leave F: missing fw.bin to simulate flaky USB port
        return (1 if drv == "E:" else 0, "log.txt")

    def fake_verify(drives, ref_dir, check_hash=True):
        from services.folder_compare import compare_folders_once
        return {d: compare_folders_once(str(fake_drives[d]), ref_dir, check_hash=check_hash) for d in drives}

    res = run_copy_verify_eject_pipeline(
        source_root=str(vault),
        software_list=["SC4N_S000.D01.004"],
        usb_drives=["E:", "F:"],
        validate_fn=lambda d: d,
        format_fn=fake_format,
        copy_fn=fake_copy,
        verify_fn=fake_verify,
        eject_fn=lambda d: (events.append(f"eject:{d}") or True),
    )
    assert res.all_ok is False
    assert res.failed_drives == ["F:"]
    assert res.ejected_drives == ["E:"]
    assert "eject:E:" in events and "eject:F:" not in events

    # Retry only F: cleanly -> all OK & auto-ejected
    def good_copy(stage_dir, drv):
        shutil.copy2(os.path.join(stage_dir, "fw.bin"), fake_drives[drv] / "fw.bin")
        return 1, "log.txt"

    res2 = run_copy_verify_eject_pipeline(
        source_root=str(vault),
        software_list=["SC4N_S000.D01.004"],
        usb_drives=res.failed_drives,
        validate_fn=lambda d: d,
        format_fn=fake_format,
        copy_fn=good_copy,
        verify_fn=fake_verify,
        eject_fn=lambda d: (events.append(f"eject:{d}") or True),
    )
    assert res2.all_ok is True
    assert res2.ejected_drives == ["F:"]


def test_independent_check_requires_original_zip(tmp_path):
    vault = tmp_path / "vault"
    folder = vault / "SC4N_S000.D01.004"
    folder.mkdir(parents=True)
    (folder / "fw.bin").write_bytes(b"NO_ZIP_ONLY_FOLDER")

    usb = tmp_path / "usb_match"
    usb.mkdir()
    (usb / "fw.bin").write_bytes(b"NO_ZIP_ONLY_FOLDER")

    def fake_verify(drives, ref_dir, check_hash=True):
        from services.folder_compare import compare_folders_once
        return {d: compare_folders_once(str(usb), ref_dir, check_hash=check_hash) for d in drives}

    # Default mode falls back to unpacked folder with explicit warning for legacy models
    res_fb = run_independent_usb_check(
        source_root=str(vault),
        software_list=["SC4N_S000.D01.004"],
        usb_drives=["E:"],
        auto_eject=False,
        verify_fn=fake_verify,
    )
    assert res_fb.all_ok is True
    assert res_fb.used_folder_fallback == ["SC4N_S000.D01.004"]
    assert res_fb.fallback_warning

    # Strict require_zip=True still blocks missing original .zip
    res_strict = run_independent_usb_check(
        source_root=str(vault),
        software_list=["SC4N_S000.D01.004"],
        usb_drives=["E:"],
        require_zip=True,
    )
    assert res_strict.all_ok is False
    assert "Thiếu file .zip gốc" in res_strict.aborted_reason


def test_history_store_and_excel_export(tmp_path):
    store = HistoryStore(local_db_path=str(tmp_path / "hist.db"), shared_dir="")
    store.record(
        HistoryEntry(
            action_type="KY_THUAT_TU_KIEM_TRA_GAP",
            employee_code="VN990002",
            full_name="Tran Bob",
            section="KTCT Cơ 2",
            machine_name="Virgo2",
            software_list="SC4N_S000.D01.004",
            usb_drives="E:, F:",
            result="OK",
            reason="Phát gấp cho chuyền",
        )
    )
    rows = store.list_recent()
    assert len(rows) == 1
    assert rows[0].action_type == "KY_THUAT_TU_KIEM_TRA_GAP"

    out_xlsx = tmp_path / "export.xlsx"
    assert store.export_excel(str(out_xlsx)) == 1
    assert out_xlsx.is_file()


def test_outlook_notifier_send_and_offline_queue(tmp_path):
    sent_items = []

    class FakeMail:
        def __init__(self):
            self.To = ""
            self.CC = ""
            self.Subject = ""
            self.HTMLBody = ""

        def Send(self):
            sent_items.append((self.To, self.CC, self.Subject, self.HTMLBody))

    class FakeOutlook:
        def CreateItem(self, kind):
            return FakeMail()

    queue_file = str(tmp_path / "pending.json")
    subj, body = OutlookNotifier.build_urgent_check_html(
        employee_code="VN990002",
        full_name="Tran Bob",
        section="KTCT Cơ 2",
        machine_name="Virgo2",
        software_list=["SC4N_S000.D01.004"],
        usb_results={"E:": "OK (1/1 file)"},
        overall_ok=True,
        reason="Ngoài giờ",
    )

    # First fail -> queued
    def broken_dispatch(_):
        raise RuntimeError("Outlook closed")

    n_fail = OutlookNotifier(com_dispatch=broken_dispatch, queue_file=queue_file)
    ok, _ = n_fail.send_email(to_emails=["office@example.test"], cc_emails=["bob@example.test"], subject=subj, html_body=body)
    assert ok is False

    # Later Outlook opens -> flush succeeds
    n_ok = OutlookNotifier(com_dispatch=lambda _: FakeOutlook(), queue_file=queue_file)
    sent_cnt, rem_cnt = n_ok.flush_pending_mails()
    assert (sent_cnt, rem_cnt) == (1, 0)
    assert sent_items[0][0] == "office@example.test"
    assert sent_items[0][1] == "bob@example.test"
    assert "Virgo2" in sent_items[0][2]


def test_pipeline_aborts_before_format_when_usb_capacity_too_small(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    _make_zip(vault / "SC4N_S000.D01.004.zip", {"fw.bin": b"A" * (2 * 1024 * 1024)})
    called_format = []

    res = run_copy_verify_eject_pipeline(
        source_root=str(vault),
        software_list=["SC4N_S000.D01.004"],
        usb_drives=["E:"],
        validate_fn=lambda d: d,
        capacity_fn=lambda d: 1 * 1024 * 1024,
        format_fn=lambda d: called_format.append(d),
    )
    assert res.aborted_reason
    assert "Dung lượng USB không đủ" in res.aborted_reason
    assert called_format == []


def test_outlook_notifier_initializes_com_in_secondary_thread(tmp_path, monkeypatch):
    import sys
    import threading
    import types

    events = []

    class FakeMail:
        To = ""
        CC = ""
        Subject = ""
        HTMLBody = ""

        def Send(self):
            events.append("send")

    class FakeOutlook:
        def CreateItem(self, kind):
            return FakeMail()

    fake_pythoncom = types.SimpleNamespace(
        CoInitialize=lambda: events.append("co_init"),
        CoUninitialize=lambda: events.append("co_uninit"),
    )
    fake_win32_client = types.SimpleNamespace(Dispatch=lambda prog_id: FakeOutlook())
    fake_win32com = types.SimpleNamespace(client=fake_win32_client)

    monkeypatch.setitem(sys.modules, "pythoncom", fake_pythoncom)
    monkeypatch.setitem(sys.modules, "win32com", fake_win32com)
    monkeypatch.setitem(sys.modules, "win32com.client", fake_win32_client)

    notifier = OutlookNotifier(queue_file=str(tmp_path / "q.json"))
    outcome = {}

    def _run():
        outcome["res"] = notifier.send_email(
            to_emails=["office@example.test"],
            subject="Test",
            html_body="<p>hi</p>",
        )

    t = threading.Thread(target=_run)
    t.start()
    t.join(timeout=5)
    assert outcome["res"][0] is True
    assert events == ["co_init", "send", "co_uninit"]
