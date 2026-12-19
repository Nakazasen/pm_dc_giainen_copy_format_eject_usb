# Phần mềm Copy & Kiểm tra Soft USB (v7.1.0)

Ứng dụng Desktop gọn nhẹ (PyQt5) hợp nhất `CopySoftUSB v6.5` và `CompareSoft v1.5`, tự động mở đúng màn hình theo vai trò từ danh sách nhân sự chung `DS KDTVN`, đồng thời tách riêng công cụ tải phần mềm từ Box về chạy trên máy chủ `PC0680`.

## Kiến trúc 2 khối

1. **Phần mềm Desktop trên máy cá nhân (`main.py`, `USBSoftManager.spec`)**
   - Không còn Tkinter và không còn Selenium/ChromeDriver trong bản cài máy cá nhân (`upx=False`, `noarchive=True`).
   - Tự nhận diện tài khoản Windows đối chiếu danh sách nhân sự chung (`DS KDTVN`):
     - Nhóm **Quản lý KTCT (`1412000039`)**: mở thẳng màn hình **Kiểm tra / So sánh USB** (chỉ đọc USB, không có nút Format hay ghi đè), ưu tiên file `.zip` gốc trong `ZIP_GOC\`. Với các dòng máy cũ không còn `.zip` gốc (`Libra`, `Libra2`, `6th`, `6th A3`), phần mềm tự lấy thư mục giải nén sẵn kèm dòng lưu ý rõ trong kết quả và lịch sử kiểm tra.
     - Nhóm **Kỹ thuật**: mở thẳng màn hình **Copy soft vào USB** với nút duy nhất chạy liền 4 bước: Format FAT32 để trống nhãn giống `v6.5` (chặn cứng ổ cố định `C:`, `D:`, báo rõ nếu USB lớn hơn 32 GB), Copy ép ghi (`fsync`), tự đọc ngược kiểm tra từng USB (không phân biệt chữ hoa/thường tên file, kèm kiểm tra nội dung từng file), và tự ngắt kết nối an toàn ngay cho từng ổ đạt `OK` kể cả khi trên Hub có ổ lỗi (`NG`). Có nút **+ Thêm máy mới** để tạo thư mục máy mới (`ZIP_GOC`, `DA_GIAI_NEN`, `OLD`) và lưu mã 4 ký tự trực tiếp (lưu song song vào từ điển Excel và file mã chung nội bộ nếu Excel đang bị mở). Hỗ trợ nút **Nhập & Giải nén ZIP mới** (tự hỏi gán mã mới khi gặp file `.zip` lạ, tách riêng bản thường và bản `_BOOTIN`, bỏ lồng 2 lớp thư mục khi giải nén), nút **Chép lại riêng USB lỗi** (tự tích chọn lại ổ mới cắm kể cả khi vừa rút trống Hub) và chế độ **Kiểm tra gấp** (tự gửi email Outlook cho nhóm Quản lý KTCT kèm ghi lịch sử).
     - **Admin**: chuyển qua lại được cả 2 chế độ và đồng bộ danh sách nhân sự.
   - Quét thư mục máy trên NAS đúng 1 lượt bằng `os.scandir`, lọc bỏ thư mục `old` / `*.old` và file `.txt` công cụ test nội bộ khi tìm danh sách hướng xuất.
   - Tự nhận USB cắm/rút qua Hub bằng sự kiện Windows `WM_DEVICECHANGE` (tạm hoãn khi đang Format/Copy/Ngắt kết nối và giữ nguyên trạng thái `OK`/`NG` của các ổ còn cắm).
   - Kèm sổ tay hướng dẫn tương tác offline 4 ngôn ngữ VI / ZH / EN / JA tại `docs/HUONG_DAN_SU_DUNG.html` (mở bằng nút **Hướng dẫn (F1)** hoặc phím `F1`).

2. **Công cụ tải Box và sắp xếp kho chạy riêng trên `PC0680` (`pc0680_box_sync/`)**
   - Tải `.zip` bằng phiên Chrome cố định trên `PC0680`.
   - Kiểm tra CRC file nén, tra mã máy 4 ký tự chuẩn từ `pm_sosanhbom`, tự cất bản cũ vào `OLD\`, giữ file `.zip` gốc ở `ZIP_GOC\` và bản giải nén ở `DA_GIAI_NEN\`.
   - Tích hợp `pc0680_box_sync/SKILL.md` và `cli.py` trả JSON với mã thoát `0 = OK`, `2 = NG`, `3 = Lỗi` để chạy định kỳ trên Cron.

## Cấu trúc thư mục

```text
.
├── main.py                      # Điểm chạy giao diện PyQt5
├── cli.py                       # CLI không giao diện (JSON) cho Cron / kiểm tra nhanh
├── core/                        # Cấu hình, log, đồng bộ nhân sự, từ điển loại máy, i18n, QThread
├── services/                    # Quản lý USB, file/ZIP, đối chiếu 1 lượt, lịch sử SQLite, Outlook, updater
├── gui/                         # Giao diện Kỹ thuật, Văn phòng chỉ đọc, hộp thoại OK/NG, Kiểm tra gấp
├── pc0680_box_sync/             # Công cụ tải Box và sắp xếp thư mục chạy trên PC0680 + SKILL.md
├── tests/                       # Bộ kiểm thử tự động pytest
├── USBSoftManager.spec          # Cấu hình đóng gói PyInstaller (upx=False, noarchive=True)
├── requirements.txt             # Thư viện máy cá nhân
└── requirements-pc0680.txt      # Thư viện riêng cho máy PC0680 (Selenium)
```

## Cấu hình cục bộ (`config.local.json`)

Đường dẫn mạng nội bộ và URL không lưu trên GitHub. Tạo file `config.local.json` (được `.gitignore` bỏ qua) tại thư mục gốc hoặc `%APPDATA%\USB_Soft_Manager\app_config.json`:

```json
{
  "roster_excel_paths": [
    "\\\\server\\share\\Danhsachthanhvien.xlsx"
  ],
  "machine_dict_excel_path": "\\\\server\\share\\file_loaimay_nhommail.xlsx",
  "warning_soft_root": "\\\\server\\share\\(WARNING) SOFT",
  "shared_app_data_dir": "\\\\server\\share\\USB_Soft_Manager",
  "update_folders": [
    "\\\\server\\share\\USB_Soft_Manager\\releases"
  ],
  "box_sso_url": "https://your-org.okta.example/app/box/sso/saml",
  "box_main_url": "https://your-org.ent.box.example/folder/0"
}
```

## Chạy thử và kiểm thử

```powershell
pip install -r requirements.txt
pytest tests/ -q
python main.py
```

Đóng gói bản cài đặt, trình khởi chạy và gói cập nhật vi phân (Delta Update `.mpdelta` / `.mpupdate`):

```powershell
python scripts/package_app.py --version 7.0.0 --build-update
```

Lệnh trên tạo:
- `USBSoftManager_Launcher.exe` (trình khởi chạy gọn nhẹ, kiểm tra mã băm SHA-256 và áp dụng bản vá khi mở máy)
- `apps/<version>/` kèm `manifest.json` và `current.json`
- `release_update/USBSoftManager-<version>.mpupdate`, các bản vá `.mpdelta` so với bản cũ trong `apps/`, và `release_update/latest.json`
- `release_artifacts/USBSoftManager_Setup_<version>.exe` (bộ cài Inno Setup 6)

Kiểm tra trước và phát hành lên thư mục mạng nội bộ (đọc `shared_app_data_dir` từ `config.local.json` hoặc truyền `--nas-root`):

```powershell
python scripts/publish_release_to_nas.py --version 7.0.0 --dry-run
python scripts/publish_release_to_nas.py --version 7.0.0
```

Sau khi phát hành và kiểm tra lại SHA-256 trên NAS thành công, script tự giữ gọn cả hai nơi:
- Trên NAS: chỉ giữ 1 bộ cài `Setup` hiện tại, 1 gói `.mpupdate` liền trước trong `release_update/`, và tối đa 1 bản cũ trong `old/`.
- Trên máy đóng gói: tự xóa bản cũ trong `release_update/`, `release_artifacts/`, thư mục `dist/` dư và chỉ giữ 2 bản `apps/<ver>/` gần nhất để tạo bản vá `.mpdelta` (có thể chỉnh bằng `--local-apps-retain` hoặc tắt bằng `--no-prune-local-old`).
