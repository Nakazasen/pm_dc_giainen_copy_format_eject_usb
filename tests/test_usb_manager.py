"""Unit tests for removable drive safety guards, FAT32 formatting, and fast polling eject."""

from __future__ import annotations

import subprocess

import pytest

from services import usb_manager


def test_validate_rejects_system_and_fixed_drives(monkeypatch):
    monkeypatch.setattr(usb_manager, "get_drive_type", lambda d: 3)  # DRIVE_FIXED
    with pytest.raises(PermissionError):
        usb_manager.validate_removable_drive("C:")
    with pytest.raises(PermissionError):
        usb_manager.validate_removable_drive("D:\\data")
    with pytest.raises(PermissionError):
        usb_manager.validate_removable_drive("E:")


def test_format_usb_drive_sanitizes_label_and_uses_no_shell(monkeypatch):
    monkeypatch.setattr(usb_manager, "get_drive_type", lambda d: usb_manager.DRIVE_REMOVABLE)
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        return subprocess.CompletedProcess(cmd, 0, stdout="OK", stderr="")

    usb_manager.format_usb_drive("g:", label="My Soft-Label 2026!", runner=fake_run)
    assert captured["cmd"][0] == "cmd.exe"
    assert "/FS:FAT32" in captured["cmd"][2]
    assert "G:" in captured["cmd"][2]
    assert "/V:MYSOFTLABEL" in captured["cmd"][2]
    assert captured["kwargs"].get("shell") is not True


def test_format_usb_drive_default_blank_label_matches_v65(monkeypatch):
    monkeypatch.setattr(usb_manager, "get_drive_type", lambda d: usb_manager.DRIVE_REMOVABLE)
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        return subprocess.CompletedProcess(cmd, 0, stdout="OK", stderr="")

    usb_manager.format_usb_drive("g:", runner=fake_run)
    assert captured["cmd"] == ["cmd.exe", "/c", "format G: /FS:FAT32 /Q /X /Y"]
    assert "/V:" not in captured["cmd"][2]
    assert captured["kwargs"]["errors"] == "replace"
    assert captured["kwargs"]["timeout"] == 120

    def fail_big(cmd, **kwargs):
        raise subprocess.CalledProcessError(1, cmd, output="The volume is too big for FAT32.", stderr="")

    with pytest.raises(RuntimeError, match="32 GB"):
        usb_manager.format_usb_drive("g:", runner=fail_big)

    def fail_wp(cmd, **kwargs):
        raise subprocess.CalledProcessError(4, cmd, output="The media is write protected.", stderr="")

    with pytest.raises(RuntimeError, match="khóa chống ghi"):
        usb_manager.format_usb_drive("g:", runner=fail_wp)

    def fail_in_use(cmd, **kwargs):
        raise subprocess.CalledProcessError(
            4, cmd, output="Cannot lock the drive. The volume is still in use.", stderr=""
        )

    with pytest.raises(RuntimeError, match="đang được mở"):
        usb_manager.format_usb_drive("g:", runner=fail_in_use)


def test_eject_usb_drive_polls_until_disconnected(monkeypatch):
    monkeypatch.setattr(usb_manager, "get_drive_type", lambda d: usb_manager.DRIVE_REMOVABLE)
    calls = {"check": 0, "sleep": 0}

    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    def fake_connected(drive):
        calls["check"] += 1
        return calls["check"] < 4  # disconnects on 3rd poll

    def fake_sleep(sec):
        calls["sleep"] += 1
        assert sec == 0.5

    ok = usb_manager.eject_usb_drive(
        "H:",
        runner=fake_run,
        connected_fn=fake_connected,
        sleep_fn=fake_sleep,
    )
    assert ok is True
    # 1 initial connected check + 3 poll cycles (disconnects on 3rd poll)
    assert calls["sleep"] == 3
