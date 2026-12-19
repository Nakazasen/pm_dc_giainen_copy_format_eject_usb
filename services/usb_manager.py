"""Windows USB removable drive detection, safe FAT32 formatting, and fast polling eject."""

from __future__ import annotations

import ctypes
import os
import re
import subprocess
import time
from dataclasses import dataclass
from typing import Callable, List, Optional

from core.logger import write_log

DRIVE_REMOVABLE = 2
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


@dataclass
class USBDriveInfo:
    """Metadata of a connected removable USB volume."""

    drive: str  # e.g. "E:"
    label: str = ""
    filesystem: str = ""
    total_bytes: int = 0
    free_bytes: int = 0
    volume_serial: str = ""

    @property
    def size_display(self) -> str:
        if self.total_bytes <= 0:
            return "-"
        gb = self.total_bytes / (1024 ** 3)
        if gb >= 1.0:
            return f"{gb:.1f} GB"
        mb = self.total_bytes / (1024 ** 2)
        return f"{mb:.0f} MB"


def normalize_drive_letter(drive_or_path: str) -> str:
    """Return normalized drive like 'E:' from inputs such as 'e', 'E:\\folder', or 'E:'."""
    raw = str(drive_or_path or "").strip()
    if not raw:
        return ""
    drive_part = os.path.splitdrive(raw)[0]
    if not drive_part and len(raw) == 1 and raw.isalpha():
        drive_part = raw + ":"
    if not re.fullmatch(r"[A-Za-z]:", drive_part):
        return ""
    return drive_part.upper()


def get_drive_type(drive_or_path: str) -> int:
    """Return Win32 GetDriveTypeW result (2 == DRIVE_REMOVABLE)."""
    drive = normalize_drive_letter(drive_or_path)
    if not drive:
        return 0
    try:
        return int(ctypes.windll.kernel32.GetDriveTypeW(drive + "\\"))
    except Exception:
        return 0


def is_removable_drive(drive_or_path: str) -> bool:
    """Return True strictly when Windows reports DRIVE_REMOVABLE (2)."""
    drive = normalize_drive_letter(drive_or_path)
    if not drive or drive in {"A:", "B:"}:
        return False
    return get_drive_type(drive) == DRIVE_REMOVABLE


def validate_removable_drive(drive_or_path: str) -> str:
    """Fail-closed safety guard refusing fixed/system drives before any format/write operation."""
    drive = normalize_drive_letter(drive_or_path)
    if not drive:
        raise ValueError(f"Ký tự ổ đĩa không hợp lệ: {drive_or_path!r}")
    if drive in {"C:", "D:"}:
        raise PermissionError(f"Từ chối thao tác trên ổ hệ thống cố định: {drive}")
    dtype = get_drive_type(drive)
    if dtype != DRIVE_REMOVABLE:
        raise PermissionError(
            f"Từ chối format/ghi: {drive} không phải USB rút rời (DriveType={dtype})."
        )
    return drive


def _read_volume_info(root_path: str) -> tuple[str, str, str]:
    label_buf = ctypes.create_unicode_buffer(261)
    fs_buf = ctypes.create_unicode_buffer(261)
    serial = ctypes.c_uint32(0)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(
        ctypes.c_wchar_p(root_path),
        label_buf,
        len(label_buf),
        ctypes.byref(serial),
        None,
        None,
        fs_buf,
        len(fs_buf),
    )
    if not ok:
        return "", "", ""
    serial_hex = f"{serial.value:08X}" if serial.value else ""
    return label_buf.value, fs_buf.value, serial_hex


def _read_drive_space(root_path: str) -> tuple[int, int]:
    free_bytes = ctypes.c_uint64(0)
    total_bytes = ctypes.c_uint64(0)
    ok = ctypes.windll.kernel32.GetDiskFreeSpaceExW(
        ctypes.c_wchar_p(root_path),
        None,
        ctypes.byref(total_bytes),
        ctypes.byref(free_bytes),
    )
    if not ok:
        return 0, 0
    return int(total_bytes.value), int(free_bytes.value)


def list_usb_drives() -> List[USBDriveInfo]:
    """Enumerate all currently mounted removable USB volumes using Win32 API."""
    drives: List[USBDriveInfo] = []
    try:
        bitmask = ctypes.windll.kernel32.GetLogicalDrives()
        for i in range(26):
            if not (bitmask & (1 << i)):
                continue
            letter = chr(65 + i)
            drive = f"{letter}:"
            if letter in {"A", "B"}:
                continue
            root = drive + "\\"
            if ctypes.windll.kernel32.GetDriveTypeW(root) == DRIVE_REMOVABLE:
                label, fs, serial = _read_volume_info(root)
                total_b, free_b = _read_drive_space(root)
                drives.append(
                    USBDriveInfo(
                        drive=drive,
                        label=label,
                        filesystem=fs,
                        total_bytes=total_b,
                        free_bytes=free_b,
                        volume_serial=serial,
                    )
                )
        write_log(f"Scanned USB drives: {[d.drive for d in drives]}")
        return drives
    except Exception as exc:
        write_log(f"USB scan failed: {exc}", error=True)
        raise


def get_usb_drives() -> List[str]:
    """Convenience wrapper returning just drive letters like ['E:', 'F:']."""
    return [d.drive for d in list_usb_drives()]


def sanitize_fat32_label(label: str = "") -> str:
    """Sanitize volume label for FAT32 (ASCII uppercase, max 11 chars; empty preserves blank label)."""
    raw = str(label or "").strip()
    if not raw:
        return ""
    clean = re.sub(r"[^A-Za-z0-9_]", "", raw.upper())
    return clean[:11]


def format_usb_drive(
    drive: str,
    label: str = "",
    runner: Optional[Callable[..., subprocess.CompletedProcess]] = None,
) -> subprocess.CompletedProcess:
    """Quick-format a verified removable USB drive to FAT32 (blank label by default for v6.5 parity)."""
    safe_drive = validate_removable_drive(drive)
    safe_label = sanitize_fat32_label(label)
    exec_fn = runner or subprocess.run
    if safe_label:
        format_cmd = f"format {safe_drive} /FS:FAT32 /Q /V:{safe_label} /Y"
    else:
        format_cmd = f"format {safe_drive} /FS:FAT32 /Q /Y"
    cmd = ["cmd.exe", "/c", format_cmd]
    write_log(f"Formatting removable USB {safe_drive} (label={safe_label or '<blank>'})")
    try:
        return exec_fn(
            cmd,
            capture_output=True,
            text=True,
            check=True,
            creationflags=CREATE_NO_WINDOW,
        )
    except subprocess.CalledProcessError as exc:
        combined = f"{exc.stdout or ''} {exc.stderr or ''}".lower()
        is_too_big = "too big" in combined or "quá lớn" in combined
        if not is_too_big:
            try:
                total_b, _ = _read_drive_space(safe_drive + "\\")
                is_too_big = total_b > 32 * (1024 ** 3)
            except Exception:
                is_too_big = False
        if is_too_big:
            raise RuntimeError(
                f"Ổ {safe_drive} lớn hơn 32 GB nên Windows không hỗ trợ format FAT32. "
                "Hãy dùng USB từ 32 GB trở xuống."
            ) from exc
        raise


def is_usb_connected(usb_drive: str) -> bool:
    """Return True if the removable drive path is still mounted and accessible."""
    drive = normalize_drive_letter(usb_drive)
    if not drive:
        return False
    try:
        os.stat(drive + "\\")
        return True
    except OSError:
        return False


def eject_usb_drive(
    usb_drive: str,
    max_attempts: int = 4,
    poll_interval: float = 0.5,
    wait_per_attempt: float = 3.5,
    runner: Optional[Callable[..., subprocess.CompletedProcess]] = None,
    connected_fn: Optional[Callable[[str], bool]] = None,
    sleep_fn: Optional[Callable[[float], None]] = None,
) -> bool:
    """Safely eject a USB drive and poll Windows quickly (0.5s interval) for unmount confirmation."""
    drive = validate_removable_drive(usb_drive)
    exec_fn = runner or subprocess.run
    check_fn = connected_fn or is_usb_connected
    sleeper = sleep_fn or time.sleep

    if not check_fn(drive):
        return True

    ps_script = (
        f"$v = (New-Object -ComObject Shell.Application).Namespace(17).ParseName('{drive}\\'); "
        "if ($v) { $v.InvokeVerb('Eject') }"
    )
    for attempt in range(1, max_attempts + 1):
        try:
            exec_fn(
                ["powershell", "-NoProfile", "-Command", ps_script],
                capture_output=True,
                text=True,
                check=False,
                creationflags=CREATE_NO_WINDOW,
            )
            elapsed = 0.0
            while elapsed < wait_per_attempt:
                sleeper(poll_interval)
                elapsed += poll_interval
                if not check_fn(drive):
                    write_log(f"Ejected {drive} cleanly on attempt {attempt}")
                    return True
        except Exception as exc:
            write_log(f"Eject attempt {attempt} failed for {drive}: {exc}", error=True)
            sleeper(poll_interval)
    return not check_fn(drive)
