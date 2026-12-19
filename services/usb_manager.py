import ctypes
import subprocess
import time
import os
from core.logger import write_log

def get_usb_drives():
    """Lấy danh sách các ổ đĩa USB (DriveType = 2) sử dụng Windows API, fallback về WMIC nếu lỗi"""
    usb_drives = []
    try:
        bitmask = ctypes.windll.kernel32.GetLogicalDrives()
        for i in range(26):
            if bitmask & (1 << i):
                drive_letter = chr(65 + i)
                drive_path = f"{drive_letter}:"
                # GetDriveTypeW: DRIVE_REMOVABLE = 2
                if ctypes.windll.kernel32.GetDriveTypeW(drive_path + "\\") == 2:
                    usb_drives.append(drive_path)
        write_log(f"Quét USB bằng ctypes thành công: {usb_drives}")
        return usb_drives
    except Exception as ctypes_err:
        write_log(f"Lỗi quét bằng ctypes, chuyển sang wmic: {str(ctypes_err)}", True)
        try:
            result = subprocess.run(
                ["wmic", "logicaldisk", "where", "DriveType=2", "get", "DeviceID"],
                capture_output=True,
                text=True,
                check=True
            )
            usb_drives = [line.strip() for line in result.stdout.splitlines() if line.strip() and "DeviceID" not in line]
            write_log(f"Quét USB bằng wmic (fallback) thành công: {usb_drives}")
            return usb_drives
        except Exception as wmic_err:
            write_log(f"Lỗi quét bằng wmic (fallback): {str(wmic_err)}", True)
            raise wmic_err


def format_usb_drive(drive):
    """Format nhanh 1 ổ USB sang FAT32"""
    drive_letter = drive.replace(":", "").strip()
    cmd = f"format {drive_letter}: /FS:FAT32 /Q /Y"
    
    result = subprocess.run(
        cmd,
        shell=True,
        capture_output=True,
        text=True,
        check=True
    )
    return result


def is_usb_connected(usb):
    try:
        os.stat(f"{usb}\\")
        return True
    except OSError:
        return False


def eject_usb_drive(usb):
    """
    Tháo USB sử dụng PowerShell Shell.Application
    Trả về True nếu thành công, False nếu thất bại
    """
    max_attempts = 5
    for attempt in range(max_attempts):
        try:
            result = subprocess.run(
                ["powershell", "-Command", f"(New-Object -ComObject Shell.Application).Namespace(17).ParseName('{usb}\\').InvokeVerb('Eject')"],
                capture_output=True,
                text=True,
                check=True 
            )
            time.sleep(10) # Đợi 10 giây để hệ thống xử lý
            
            if not is_usb_connected(usb):
                return True
        except Exception as e:
            print(f"Lỗi khi tháo {usb} lần {attempt + 1}: {str(e)}")
        
        time.sleep(1)
    
    return False
