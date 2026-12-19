# Kế hoạch Refactor & Hợp thể: USB & Software Manager v7.0

## Goal
Hợp nhất `CopySoftUSB v6.5` (PyQt5 — đã tách bước đầu sang `core/`, `services/`, `gui/`) và `phanmemsosanhfiletrongfolder v1.5` (Tkinter) thành một ứng dụng thống nhất **USB & Software Manager v7.0** trên nền **PyQt5** (loại bỏ hoàn toàn Tkinter), kiến trúc 3 lớp rõ ràng, xử lý nền bằng `QThread`, bảo mật mật khẩu qua Windows DPAPI và khép kín chu trình: **Tải Box -> Giải nén / Chuẩn bị Master -> Format USB -> Sao chép đồng loạt -> Đối chiếu tự động OK/NG -> Tháo USB an toàn**.

## Bảng ánh xạ tính năng hợp nhất (Zero Regression)

| Tab mới | Nguồn kế thừa | Chức năng giữ nguyên & nâng cấp |
|---|---|---|
| **Tab 1: Chuẩn bị & Sao chép USB** *(Shop-floor Multi-USB)* | `CopySoftUSB v6.5` (Tab 1) | Giải nén `.zip` + chuyển vào `OLD/` + xuất `ten_folder_soft_da_giai_nen.txt`; sao chép đồng loạt từ thư mục gốc đã giải nén ra nhiều USB (giữ quy tắc khớp mã phần mềm, `SKIP`/`ES_SKIP.ON`, ghi log `D:\Log_USB` có fallback `%APPDATA%`); thêm nút **"Đối chiếu ngay tất cả USB sau khi Copy (Auto-Verify OK/NG)"**; Format FAT32 có chốt chặn `GetDriveTypeW == DRIVE_REMOVABLE` (cấm tuyệt đối ổ cố định); Tháo đồng loạt USB polling `0.5s` thay vì ngủ cứng `10s`. |
| **Tab 2: Copy & Giải nén phẳng từ kho `.zip`** *(Office / NVP Master)* | `CompareSoft v1.5` (Tab 1) | Giữ nguyên nghiệp vụ `find_and_copy_software`: tìm đệ quy `.zip` theo wildcard `*` / danh sách dấu phẩy, giải nén phẳng file lõi vào thư mục đích (tạo Master đối chứng), xóa `.zip` tạm, hỗ trợ `ES_SKIP.ON`, bổ sung chống Zip-Slip và cảnh báo trùng tên file khi làm phẳng. |
| **Tab 3: Đối chiếu Thư mục / USB (OK/NG)** | `CompareSoft v1.5` (Tab 2) | Chuyển sang PyQt5, sửa lỗi quét lặp 2 lần bằng **single-pass scan**; kiểm tra 4 tiêu chí (số lượng file, tổng dung lượng, phân bố phần mở rộng, tập đường dẫn tương đối; bỏ qua `System Volume Information`); thêm chế độ **1 Master vs Nhiều USB** kèm thẻ kết quả xanh `OK` / đỏ `NG` và tùy chọn đối chiếu mã băm `SHA-256`. |
| **Tab 4: Tìm kiếm File nhanh** | `CompareSoft v1.5` (Tab 3) | Chuyển sang bảng kết quả PyQt5 (`QTableWidget`), tìm wildcard không chặn UI, thêm nút mở nhanh vị trí file (`explorer /select,...`) và copy đường dẫn. |
| **Tab 5: Tải phần mềm tự động từ Box** | `CopySoftUSB v6.5` (Tab 2) | Lazy-load `ChromeDriverManager` **chỉ khi bấm chạy** (mở app `< 0.5s` trên máy offline); chạy Selenium DOM trên `QThread` có nút Hủy an toàn; mã hóa thông tin đăng nhập trong `%APPDATA%` bằng Windows DPAPI (`CryptProtectData`). |

## Tasks
- [ ] **Task 1 — Hardening tầng `core/`:** Bổ sung `core/dpapi.py`, `core/worker.py` (`QThread` helper), hoàn thiện `core/config.py` và hợp nhất `core/i18n.py` (đủ 4 ngôn ngữ `vi/zh/en/ja` cho cả 5 tab) → **Verify:** `pytest tests/test_core.py` xác nhận DPAPI round-trip và đủ key dịch ở cả 4 ngôn ngữ.
- [ ] **Task 2 — Tách nghiệp vụ đối chiếu & tìm file (`services/folder_compare.py`, `services/file_search.py`):** Chuyển toàn bộ logic từ `phanmemsosanhfiletrongfolder_ver1.5.py` sang module thuần Python (0 import UI), hỗ trợ single-pass scan, bỏ qua `System Volume Information`, tùy chọn `SHA-256` và đối chiếu 1 Master vs nhiều USB → **Verify:** `pytest tests/test_compare_search.py` pass các ca OK/NG, lệch dung lượng, bỏ qua file hệ thống và wildcard.
- [ ] **Task 3 — Hợp nhất xử lý file (`services/file_manager.py`):** Tích hợp cả chế độ copy từ thư mục đã giải nén ra nhiều USB và chế độ tìm `.zip` giải nén phẳng vào thư mục đích; thêm chốt chặn Zip-Slip (`commonpath`) và báo cáo khi trùng tên file → **Verify:** `pytest tests/test_file_manager.py` pass giải nén có/không có folder gốc, `ES_SKIP.ON`, Zip-Slip bị từ chối và cảnh báo trùng tên.
- [ ] **Task 4 — Tăng độ an toàn quản lý USB (`services/usb_manager.py`):** Bổ sung chốt fail-closed `GetDriveTypeW == DRIVE_REMOVABLE` trước khi `format`, bỏ `shell=True` rủi ro, chuyển `eject_usb_drive` sang polling mỗi `0.5s` kèm log chi tiết → **Verify:** `pytest tests/test_usb_manager.py` xác nhận ổ cố định (`C:`, `D:`) luôn bị từ chối trước khi gọi lệnh format.
- [ ] **Task 5 — Lazy-load Automation & Background Updater (`services/automation.py`, `services/updater.py`):** Bỏ gọi `ensure_chromedriver()` ở cấp module; sửa `check_app_update` chạy nền với timeout SMB `>= 3.5s` và so sánh tuple phiên bản `(int, ...)` (thay thế so sánh chuỗi lỗi ở bản `ver1.5`) → **Verify:** Import `services.automation` không chạm mạng/driver; `pytest tests/test_updater.py` xác nhận `"1.10" > "1.9"`.
- [ ] **Task 6 — Tách giao diện PyQt5 theo Tab (`gui/`):** Xây dựng `gui/tabs/{usb_ops_tab,zip_copy_tab,compare_tab,search_tab,box_download_tab}.py`, `gui/dialogs/result_badge_dialog.py` và `gui/main_window.py` với style card sáng sủa, gắn worker thread và nút Auto-Verify sau khi copy → **Verify:** Chạy `python main.py`, kiểm tra chuyển đổi 5 tab và 4 ngôn ngữ không lỗi exception.
- [ ] **Task 7 — Kiểm thử tổng thể (`tests/`):** Viết đầy đủ unit test cho 4 nhóm nghiệp vụ cốt lõi và lưu ý không tạo file nhị phân/bí mật trong repo → **Verify:** `pytest tests/ -q` trả về exit code `0`, 100% PASS.
- [ ] **Task 8 — Đóng gói PyInstaller chuẩn EDR (`USBSoftManager.spec`):** Đặt `upx=False`, `noarchive=True`, `excludes=['tkinter', '_tkinter']`, loại bỏ `PyAutoGUI`/`pyperclip` thừa khỏi `requirements.txt` → **Verify:** `pyinstaller USBSoftManager.spec` tạo bản `--onedir` sạch và chạy thử file `.exe` khởi động `< 2s`.

## Done When
- [ ] Cả 5 tab hoạt động trên 1 file thực thi PyQt5 duy nhất, giữ nguyên 100% nghiệp vụ của `CopySoftUSB v6.5` và `CompareSoft v1.5`.
- [ ] Không còn mật khẩu/URL nội bộ hardcode trong mã nguồn; toàn bộ test `pytest tests/ -q` đạt exit code `0`.
- [ ] Bản build `--onedir` dùng `upx=False`, không phụ thuộc Tkinter.
