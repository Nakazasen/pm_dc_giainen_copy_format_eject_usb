# Phần mềm Copy & Kiểm tra USB (`pm_dc_giainen_copy_format_eject_usb`)

Kho mã nguồn hiện lưu 2 công cụ nội bộ đang dùng để chuẩn bị, copy, đối chiếu (`OK/NG`), format và tháo USB phần mềm điều chỉnh:

1. **CopySoftUSB v6.5 (PyQt5)**
   - Bản tách module (làm nền hợp nhất): `main.py`, `core/`, `services/`, `gui/`
   - Bản file đơn tham chiếu: `Phanmem_copySoft_USB_phienbandungriengUSB_18.12.2025.py`
2. **CompareSoft v1.5 (Tkinter)**
   - Bản mới nhất: `phanmemsosanhfiletrongfolder_ver1.5.py` (copy và giải nén phẳng từ kho `.zip`, so sánh 2 thư mục `OK/NG`, tìm file wildcard)

Kế hoạch refactor v2 (tách riêng phần mềm Desktop theo vai trò Kỹ thuật / Quản lý KTCT dựa trên `Nguoidung_phanquyen.xlsm` và tách riêng công cụ tải Box về `PC0680`) nằm tại [refactor-usb-soft-manager.md](refactor-usb-soft-manager.md).

## Cấu trúc thư mục mã nguồn

```text
.
├── main.py                                                 # Entry point CopySoftUSB v6.5 (modular)
├── core/
│   ├── config.py                                           # Đọc config.local.json + version
│   ├── i18n.py                                             # Đa ngôn ngữ vi / zh / en / ja
│   └── logger.py                                           # Ghi log (%APPDATA%\USB_Copy_Soft\logs)
├── services/
│   ├── automation.py                                       # Selenium DOM cho Box (sẽ tách về PC0680)
│   ├── file_manager.py                                     # Giải nén ZIP, tìm folder, copy nhiều USB
│   └── usb_manager.py                                      # Quét USB (Win32 API), format FAT32, eject
├── gui/
│   └── main_window.py                                      # Giao diện PyQt5
├── Phanmem_copySoft_USB_phienbandungriengUSB_18.12.2025.py # Tham chiếu monolithic v6.5
├── phanmemsosanhfiletrongfolder_ver1.5.py                  # Tham chiếu CompareSoft v1.5 (Tkinter)
├── CopySoftUSB_new_ver6.5.spec                             # PyInstaller spec (upx=False)
├── phanmemsosanhfiletrongfolder_ver1.5.spec                # PyInstaller spec (upx=False)
├── convert_icon.py                                         # Tiện ích tạo icon .ico
├── sip.py                                                  # Shim PyQt5.sip cho PyInstaller
├── icon/                                                   # Icon ứng dụng (pmusb.ico, compare_soft.*)
├── images/                                                 # Ảnh mẫu giao diện cũ
├── requirements.txt
└── refactor-usb-soft-manager.md
```

## Cấu hình cục bộ (`config.local.json`)

Thông tin đường dẫn mạng nội bộ, URL đăng nhập và tài khoản không được lưu trong kho mã nguồn này. Tạo file `config.local.json` (đã nằm trong `.gitignore`) tại thư mục gốc dự án hoặc `%APPDATA%\USB_Copy_Soft\app_config.json` theo mẫu sau:

```json
{
  "copy_usb_update_folders": [
    "\\\\server\\share\\copy_soft_usb_updates"
  ],
  "compare_soft_update_folders": [
    "\\\\server\\share\\compare_soft_updates"
  ],
  "box_sso_url": "https://your-org.okta.example/app/box/sso/saml",
  "box_main_url": "https://your-org.ent.box.example/folder/0"
}
```

## Cài đặt & chạy từ mã nguồn

```powershell
pip install -r requirements.txt

# Chạy CopySoftUSB v6.5 (bản modular)
python main.py

# Chạy CompareSoft v1.5 (Tkinter)
python phanmemsosanhfiletrongfolder_ver1.5.py
```

Repo này chỉ lưu mã nguồn và tài liệu. File đóng gói `.exe`, `.zip`, `.7z`, bản sao lưu cũ và cấu hình nội bộ được loại bỏ qua `.gitignore`.
