# Kế hoạch Refactor & Hợp thể v2: Phần mềm Copy & Kiểm tra USB

## Mục tiêu
Gộp `CopySoftUSB v6.5` (PyQt5) và `CompareSoft v1.5` (Tkinter) thành một phần mềm Desktop gọn nhẹ trên nền PyQt5 (bỏ Tkinter, bỏ Selenium khỏi máy cá nhân) phục vụ người cắm USB trực tiếp, đồng thời tách riêng công cụ tải phần mềm từ Box và sắp xếp thư mục theo loại máy về chạy tập trung trên máy chủ `PC0680`.

## Kiến trúc 2 khối tách rời

### Khối A: Phần mềm Desktop trên máy cá nhân (`USBSoftManager.exe`)

1. Tự nhận diện người dùng và phân quyền giao diện:
   - Đọc tên tài khoản Windows đang đăng nhập (ví dụ `tvn183660` chuẩn hóa thành `VN183660`), đối chiếu với danh sách đồng bộ từ file `Nguoidung_phanquyen.xlsm` (sheet `DS KDTVN`) của `AIOS_WorkLens`.
   - Đọc trực tiếp từng dòng dữ liệu gốc chưa lọc theo đúng mã nhân viên (cắt bỏ khoảng trắng thừa ở mã như `"VN191107 "`) để lấy đúng cột Email, tránh lỗi lệch dòng nếu file Excel bị đặt bộ lọc thiếu cột G.
   - `Quản lý KTCT` (`1412000039`, 9 thành viên): mở thẳng màn hình **Kiểm tra / So sánh USB**. Toàn bộ USB ở chế độ chỉ đọc (khóa nút Format và nút Copy vào USB để tránh xóa nhầm dữ liệu đang kiểm tra). Phần mềm tự giải nén tạm từ file `.zip` gốc trong `(WARNING) SOFT` để đối chiếu đồng loạt các USB đang cắm trên Hub, ghi lịch sử và tự ngắt USB an toàn.
   - `KTCT Cơ 1` (`1412000006`), `KTCT Cơ 2` (`1412000089`), `Phát triển hệ thống chế tạo` (`1412000106`), cùng `KTCT Cơ 3` và `KTCT Điện` nếu được cấp quyền: mở thẳng màn hình **Copy soft vào USB**.
   - `Admin` (`Quyền == "Admin"`): chuyển qua lại được cả 2 màn hình, đồng bộ danh sách người dùng và chỉnh cấu hình thư mục.

2. Quy trình 4 bước nối liền ở màn hình **Copy soft vào USB**:
   - Phần mềm tự nhận các USB cắm qua Hub nhờ sự kiện thiết bị của Windows (`WM_DEVICECHANGE`), không cần bấm làm mới nhiều lần.
   - Bỏ nút Copy đứng riêng. Một nút **"Format, Copy & Kiểm tra USB"** chạy liền 4 bước, không bỏ qua bước nào:
     1. Format FAT32 toàn bộ USB đang chọn (kiểm tra cứng `GetDriveTypeW == DRIVE_REMOVABLE`, cấm tuyệt đối ổ cố định như `C:`, `D:`).
     2. Copy các file phần mềm đã chọn vào từng USB, ép ghi xuống chip nhớ (`os.fsync` / `FlushFileBuffers`).
     3. Tự kiểm tra lại từng USB ngay sau khi copy (số lượng file, tổng dung lượng, phân bố phần mở rộng, mã băm từng file; bỏ qua `System Volume Information`). Nếu 1 cổng USB trên Hub chậm hoặc rớt file, báo đỏ đúng ổ đó và cho phép copy lại riêng ổ lỗi mà không cần làm lại các ổ đã đạt.
     4. Tự ngắt kết nối an toàn toàn bộ USB đạt kết quả `OK`. Giữ dòng cảnh báo đỏ chưa được rút USB trên màn hình cho tới khi Windows xác nhận từng ổ đã ngắt xong.

3. Chế độ **Kiểm tra gấp** cho nhóm Kỹ thuật:
   - Khi cần phát gấp cho chuyền hoặc ngoài giờ, kỹ thuật bấm **"Kiểm tra gấp (Tự kiểm tra thay Văn phòng)"**.
   - Hộp thoại bắt buộc xác nhận và nhập lý do ngắn.
   - Phần mềm đối chiếu trực tiếp USB đang cắm với file `.zip` gốc trong `(WARNING) SOFT`, sau đó tự động:
     - Gửi email HTML qua Outlook đang mở trên máy (`win32com.client`, kế thừa mẫu từ `pm_sosanhbom`, có hàng đợi gửi bù nếu Outlook chưa bật) đến toàn bộ nhóm `Quản lý KTCT` và người tự kiểm tra.
     - Ghi lại vào file lịch sử kiểm tra (`usb_check_history.db` và xuất `.xlsx`) với đánh dấu `KY_THUAT_TU_KIEM_TRA_GAP`, kèm lý do, danh sách file, mã USB và thời điểm thực hiện.

4. Ranh giới phân quyền thư mục mạng:
   - Kho phần mềm `\3. SOFT\(WARNING) SOFT\` chỉ tài khoản máy được cấp quyền mới truy cập được. Khi gặp `PermissionError` (`WinError 5`), phần mềm hiện thông báo rõ ràng tài khoản hiện tại chưa được cấp quyền vào thư mục kho.
   - Dữ liệu dùng chung giữa Kỹ thuật và Quản lý KTCT (bảng đồng bộ người dùng, file lịch sử kiểm tra `usb_check_history.db` / `.xlsx`, gói cập nhật `.exe`) đặt tại thư mục chung `00_KDTVN Common` của PE (cùng cách tổ chức của `pm_sosanhbom`).

### Khối B: Công cụ tải Box & sắp xếp thư mục chạy trên `PC0680` (`pc0680_box_sync/`)

- Tách rời khỏi máy cá nhân để không phụ thuộc tài khoản lẻ của nhân viên và giảm dung lượng file `.exe` trên máy cá nhân (từ khoảng 125 MB xuống khoảng 25 đến 30 MB).
- Chạy bằng dòng lệnh hoặc lịch tự động (Cron) trên `PC0680` (cạnh Central Hub của `AIOS_WorkLens`):
  - Tải file `.zip` từ Box bằng phiên trình duyệt cố định trên `PC0680` (chỉ cần đăng nhập xác thực định kỳ khi hết hạn phiên).
  - Kiểm tra file nén hợp lệ (`zipfile.testzip()`).
  - Tra bảng mã máy 4 ký tự chuẩn từ `pm_sosanhbom` (`file_loaimay_nhommail.xlsx` / `loaimay_cache.json`), ví dụ `SC4N_...` ánh xạ `0C4N` vào `VIRGO2`, `SC0V_...` ánh xạ `0C0V` vào `Polaris Next`, `SC0D_...` ánh xạ `0C0D` vào `Sirius 2`.
  - Tự đưa file `.zip` gốc vào `\3. SOFT\(WARNING) SOFT\<Tên_Máy>\ZIP_GOC\` và bản giải nén vào `DA_GIAI_NEN\`. Phần mềm Desktop vẫn tìm đệ quy được các thư mục cũ chưa kịp sắp xếp lại.
- Tích hợp sẵn file `SKILL.md` mô tả lệnh CLI trả mã thoát chuẩn (`0 = OK`, `2 = NG`, `3 = Thiếu file .zip gốc`) để Cron trên `PC0680` kiểm tra định kỳ các thư mục thiếu `.zip` gốc hoặc các đợt copy chưa được kiểm tra.

## Danh sách công việc triển khai

- [ ] **Bước 1 (`core/auth_roster.py`, `core/machine_catalog.py`):** Đọc và cache danh sách nhân sự từ `Nguoidung_phanquyen.xlsm` (`DS KDTVN`) theo đúng mã `VNXXXXXX`, không phụ thuộc bộ lọc Excel; nạp bảng mã máy 4 ký tự từ `pm_sosanhbom`. **Kiểm tra:** `pytest tests/test_auth_and_catalog.py` xác nhận `VN140333`, `VN191107`, `VN183660` khớp đúng phòng và email gốc, `SC4N_S000.D01.004.zip` khớp đúng `VIRGO2`.
- [ ] **Bước 2 (`services/usb_manager.py`):** Tự phát hiện USB trên Hub qua sự kiện Windows `WM_DEVICECHANGE`; chặn cứng ổ cố định trước khi gọi format FAT32; bỏ `shell=True`; ép ghi `fsync`; polling tháo USB mỗi `0.5s`. **Kiểm tra:** `pytest tests/test_usb_manager.py` xác nhận `C:` và `D:` luôn bị từ chối format.
- [ ] **Bước 3 (`services/file_manager.py`, `services/folder_compare.py`):** Tìm đệ quy `.zip` gốc (hỗ trợ cả `ZIP_GOC\` mới và thư mục cũ), chống Zip-Slip (`commonpath`), cảnh báo trùng tên file khi giải nén phẳng, giữ xử lý `ES_SKIP.ON`; so sánh 1 lượt duy nhất theo 4 điều kiện cộng tùy chọn mã băm, bỏ qua `System Volume Information`. **Kiểm tra:** `pytest tests/test_compare_and_files.py` pass đủ ca `OK/NG`, thiếu file, sai dung lượng, Zip-Slip.
- [ ] **Bước 4 (`services/history_store.py`, `services/outlook_notifier.py`):** Lưu lịch sử kiểm tra USB vào SQLite (chế độ WAL + xuất `.xlsx`); gửi mail Outlook HTML khi Kỹ thuật chạy chế độ Kiểm tra gấp, kèm hàng đợi gửi bù khi Outlook đóng. **Kiểm tra:** `pytest tests/test_history_and_mail.py` với mock COM xác nhận đúng người nhận (`Quản lý KTCT` + người làm) và lưu đủ trường lịch sử.
- [ ] **Bước 5 (`gui/`):** Tách `gui/copy_usb_view.py` (luồng 4 bước liền mạch cho Kỹ thuật), `gui/check_usb_view.py` (chỉ đọc cho Văn phòng), hộp thoại xác nhận Kiểm tra gấp và cập nhật đủ 4 ngôn ngữ `vi/zh/en/ja` trong `core/i18n.py`. **Kiểm tra:** Chạy `python main.py` với các mã giả lập `ROLE_TECH`, `ROLE_OFFICE`, `ROLE_ADMIN` không lỗi giao diện.
- [ ] **Bước 6 (`pc0680_box_sync/`):** Tách code Selenium tải Box sang gói CLI chạy riêng trên `PC0680` dùng phiên trình duyệt cố định và tự sắp xếp vào thư mục loại máy theo `pm_sosanhbom`; thêm `SKILL.md` cho Cron. **Kiểm tra:** Chạy thử dry-run phân loại danh sách file `.zip` mẫu sang cấu trúc thư mục đích mà không chạm mạng.
- [ ] **Bước 7 (`tests/`):** Gom toàn bộ bài test tự động kiểm tra phân quyền, đọc đúng cột email gốc, chặn format ổ cứng, so sánh `OK/NG`, phân loại mã máy và so sánh số phiên bản dạng tuple `(int, ...)`. **Kiểm tra:** `pytest tests/ -q` trả mã thoát `0`.
- [ ] **Bước 8 (`USBSoftManager.spec`):** Đóng gói bản Desktop PyQt5 `--onedir` với `upx=False`, `noarchive=True`, loại bỏ `selenium`, `webdriver-manager`, `PyAutoGUI`, `tkinter` khỏi `requirements` của máy cá nhân. **Kiểm tra:** `pyinstaller USBSoftManager.spec` tạo bản chạy độc lập sạch và khởi động nhanh.

## Tiêu chí hoàn thành
- [ ] Phần mềm máy cá nhân tự mở đúng giao diện theo `Nguoidung_phanquyen.xlsm`, nhóm văn phòng không bấm nhầm vào Format hay Copy USB được.
- [ ] Kỹ thuật không thể bỏ sót bước Format, bước tự kiểm tra lại hoặc bước ngắt USB an toàn; có chế độ Kiểm tra gấp tự gửi mail và ghi lịch sử đầy đủ.
- [ ] Công cụ tải và phân loại `.zip` từ Box tách hẳn về `PC0680`, máy cá nhân không còn lưu mật khẩu hay phụ thuộc tài khoản Box riêng lẻ.
- [ ] Toàn bộ test `pytest tests/ -q` đạt và file `.exe` build sạch với `upx=False`.
