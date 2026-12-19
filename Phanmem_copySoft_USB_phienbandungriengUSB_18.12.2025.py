import sys
import os
import subprocess
import zipfile
import shutil
import time
from datetime import datetime
import re
import pyautogui
import webbrowser
import pyperclip
import json
import traceback
import atexit
import tempfile
from pathlib import Path
from urllib.parse import quote_plus
import glob
import ctypes

def _load_local_config():
    """Đọc cấu hình đường dẫn nội bộ từ config.local.json (không đưa lên Git)."""
    base_dir = os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else os.path.dirname(os.path.abspath(__file__))
    candidates = [os.path.join(base_dir, "config.local.json")]
    if hasattr(sys, '_MEIPASS'):
        candidates.insert(0, os.path.join(sys._MEIPASS, "config.local.json"))
    appdata = os.getenv('APPDATA')
    if appdata:
        candidates.append(os.path.join(appdata, 'USB_Copy_Soft', 'app_config.json'))
    merged = {}
    for cfg_path in candidates:
        if os.path.isfile(cfg_path):
            try:
                with open(cfg_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    merged.update(data)
            except Exception:
                continue
    return merged

_LOCAL_CFG = _load_local_config()

# Danh sách các folder chứa bản update (nạp từ config.local.json)
UPDATE_FOLDERS = _LOCAL_CFG.get("copy_usb_update_folders", [])
UPDATE_FILE_PATTERN = "CopySoftUSB_new_ver*.exe"

def get_current_version():
    """Lấy version từ tên file exe đang chạy"""
    try:
        # Nếu đang chạy từ mã nguồn .py, trả về version hardcode hoặc dev
        if not getattr(sys, 'frozen', False):
            return "6.5" # Version Dev
            
        filename = os.path.basename(sys.executable)
        # Regex tìm chuỗi sau 'ver', ví dụ CopySoftUSB_new_ver6.3 -> 6.3
        match = re.search(r'ver(\d+(\.\d+)*)', filename, re.IGNORECASE)
        if match:
            return match.group(1)
    except Exception:
        pass
    return "UNKNOWN"

CURRENT_VERSION = get_current_version()

SELENIUM_AVAILABLE = False
SELENIUM_ERROR = None
CHROMEDRIVER_PATH = None

try:
    from selenium import webdriver
    from selenium.webdriver.common.by import By
    from selenium.webdriver.common.keys import Keys
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.webdriver.chrome.service import Service as ChromeService
    from selenium.webdriver.chrome.options import Options as ChromeOptions
    from selenium.common.exceptions import TimeoutException, WebDriverException, NoSuchElementException, ElementClickInterceptedException
    from webdriver_manager.chrome import ChromeDriverManager
    SELENIUM_AVAILABLE = True
except Exception as selenium_import_error:
    SELENIUM_AVAILABLE = False
    SELENIUM_ERROR = str(selenium_import_error)
from PyQt5.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, 
                           QLabel, QPushButton, QLineEdit, QTextEdit, QListWidget, 
                           QFileDialog, QMessageBox, QTabWidget, QFrame, QGroupBox,
                           QScrollArea, QProgressBar, QSplitter, QDialog, QComboBox)
from PyQt5.QtCore import Qt, QTimer, QThread, pyqtSignal
from PyQt5.QtGui import QFont, QColor, QPalette, QIcon

# OCR/Template Matching đã bị vô hiệu hóa hoàn toàn
TESSERACT_AVAILABLE = False
pytesseract = None

# Biến toàn cục để lưu đường dẫn MEI
mei_path = None

def cleanup_mei_folder():
    """Xóa thư mục MEI khi tắt chương trình (chỉ xóa ở chế độ --onefile chạy từ thư mục tạm TEMP)"""
    global mei_path
    if mei_path and os.path.exists(mei_path):
        try:
            temp_dir = tempfile.gettempdir()
            # Chỉ xóa nếu thư mục MEI nằm trong thư mục TEMP của hệ thống (chế độ --onefile)
            if temp_dir.lower() in os.path.abspath(mei_path).lower():
                write_log(f"Đang xóa thư mục MEI: {mei_path}")
                shutil.rmtree(mei_path, ignore_errors=True)
                write_log("Đã xóa thư mục MEI thành công")
            else:
                write_log(f"Bỏ qua việc xóa thư mục MEI vì chạy từ thư mục cài đặt (chế độ --onedir): {mei_path}")
        except Exception as e:
            write_log(f"Lỗi khi xóa thư mục MEI: {str(e)}", True)

# Đăng ký hàm cleanup_mei_folder để chạy khi tắt chương trình
atexit.register(cleanup_mei_folder)

def write_log(message, error=False):
    """Ghi log vào file"""
    try:
        log_dir = os.path.join(os.getenv('APPDATA'), 'USB_Copy_Soft', 'logs')
        os.makedirs(log_dir, exist_ok=True)
        log_file = os.path.join(log_dir, f'error_log_{datetime.now().strftime("%Y%m%d")}.txt')
        
        with open(log_file, 'a', encoding='utf-8') as f:
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            if error:
                f.write(f"[ERROR] {timestamp}: {message}\n")
                f.write(f"Traceback: {traceback.format_exc()}\n")
            else:
                f.write(f"[INFO] {timestamp}: {message}\n")
    except Exception as e:
        print(f"Lỗi khi ghi log: {str(e)}")

# --- HỆ THỐNG ĐA NGÔN NGỮ (i18n) ---
TRANSLATIONS = {
    "vi": {
        "window_title": "Copy USB Soft điều chỉnh(phiên bản dành riêng cho USB)_Bùi Đức Vinh_PTHTCT_ver",
        "warning_text": "Đọc kỹ hướng dẫn sử dụng trước khi dùng",
        "about_btn": "Giới thiệu tính năng",
        "main_tab": "Chức năng chính",
        "auto_download_tab": "Tải phần mềm tự động",
        "zip_group": "Giải nén ZIP",
        "zip_placeholder": "Thư mục chứa file ZIP",
        "browse_btn": "Chọn thư mục",
        "extract_btn": "Giải nén",
        "copy_group": "Sao chép Thư mục",
        "root_placeholder": "Thư mục gốc chung",
        "browse_root": "Chọn thư mục gốc",
        "soft_placeholder": "Danh sách phần mềm (phân cách bằng dấu phẩy)",
        "clear_list": "Xóa danh sách",
        "load_file_btn": "Chọn từ file",
        "usb_list_label": "Danh sách USB:",
        "refresh_usb": "Làm mới danh sách USB",
        "clear_usb": "Xóa toàn bộ danh sách USB",
        "copy_btn": "Sao chép Files đến USB",
        "format_group": "Format USB",
        "format_list_label": "Danh sách USB cần format:",
        "refresh_format": "Làm mới danh sách",
        "format_btn": "Format USB",
        "eject_group": "Tháo USB",
        "eject_list_label": "Danh sách USB đang kết nối:",
        "eject_all": "Tháo tất cả USB",
        "login_group": "Thông tin đăng nhập",
        "username_label": "Username:",
        "password_label": "Password:",
        "username_placeholder": "Nhập username",
        "password_placeholder": "Nhập password",
        "update_login": "Cập nhật thông tin đăng nhập",
        "image_group": "Chọn thư mục hình ảnh mẫu",
        "image_placeholder": "Đường dẫn thư mục chứa hình ảnh mẫu",
        "file_group": "Chọn file danh sách phần mềm",
        "file_placeholder": "Đường dẫn file danh sách phần mềm",
        "instruction_group": "Hướng dẫn sử dụng",
        "start_btn": "Bắt đầu đăng nhập và tải",
        "status_done": "Đã hoàn tất!",
        "status_error": "Có lỗi xảy ra!",
        "confirm_title": "Xác nhận",
        "confirm_format": "Bạn có chắc chắn muốn format các ổ: {}? Tất cả dữ liệu sẽ bị xóa.",
        "success_title": "Thành công",
        "error_title": "Lỗi",
        "info_title": "Thông báo",
        "warning_title": "Cảnh báo",
        "lang_label": "Ngôn ngữ (Language):",
        "login_warning": "Vui lòng nhập đầy đủ username và password!",
        "login_success": "Đã cập nhật và lưu thông tin đăng nhập thành công!",
        "selenium_not_ready": "Ứng dụng yêu cầu Selenium + ChromeDriver để hoạt động.\nLý do: ",
        "no_usb_to_format": "Không có USB nào trong danh sách để format, hãy bấm vào chức năng ※Làm mới danh sách※ nhé.",
        "no_usb_to_eject": "Không có USB nào để tháo.",
        "eject_success": "Tất cả USB đã được tháo thành công.\nVui lòng đợi đèn USB tắt hoàn toàn trước khi rút USB khỏi máy tính.",
        "copy_success": "Đã hoàn tất sao chép files đến USB!",
        "extract_success": "Đã hoàn tất giải nén các file ZIP!",
        "clear_usb_success": "Đã xóa toàn bộ danh sách USB.",
        "no_usb_found": "Không tìm thấy USB nào đang kết nối.",
        "format_drive_success": "Đã format ổ {} thành công.",
        "format_process_done": "Quá trình format các ổ USB đã kết thúc.",
        "load_file_success": "Đã tải danh sách phần mềm từ file.",
        "read_file_error": "Không thể đọc file: ",
        "select_zip_warning": "Vui lòng chọn thư mục chứa file ZIP.",
        "extract_done_msg": "Đã giải nén tất cả các file ZIP trong thư mục được chọn.\nCác file ZIP đã được di chuyển vào thư mục OLD.\nDanh sách folder đã được lưu vào {}",
        "no_zip_warning": "Không tìm thấy file ZIP nào trong thư mục được chọn.",
        "refresh_usb_warning": "Vui lòng làm mới danh sách USB trước khi sao chép.",
        "no_soft_warning": "Vui lòng nhập danh sách phần mềm cần sao chép.",
        "no_match_warning": "Không tìm thấy thư mục phù hợp cho: {}",
        "no_folder_warning": "Không tìm thấy thư mục nào phù hợp để sao chép.",
        "copy_done_msg": "Đã sao chép {} file vào các USB.\nLog được lưu tại: {}",
        "copy_error": "Đã xảy ra lỗi trong quá trình sao chép: ",
        "save_login_error": "Không thể lưu thông tin đăng nhập: ",
        "startup_error": "Không thể khởi động ứng dụng:\n",
        "instruction_content": "1. Chọn file text chứa danh sách phần mềm cần tải\n2. Mở cửa sổ đăng nhập\n3. Đặt con trỏ chuột vào ô Username\n4. Nhấn nút \"Bắt đầu đăng nhập và tải\"\n5. Chờ chương trình thực hiện",
        "about_text": """
PHẦN MỀM COPY USB SOFT ĐIỀU CHỈNH (DÀNH RIÊNG CHO USB)
Phiên bản 6.5 - 18/12/2025
Tác giả: Bùi Đức Vinh 

TÍNH NĂNG NỔI BẬT:

1. Giải nén ZIP tự động:
   - Giải nén tất cả file ZIP trong thư mục chỉ định, tự động tạo thư mục con.
   - Di chuyển file ZIP đã giải nén vào thư mục OLD.
   - Xuất danh sách thư mục đã giải nén.

2. Sao chép phần mềm vào USB:
   - Chọn thư mục gốc và nhập danh sách phần mềm (hoặc chọn từ file).
   - Tự động tìm, sao chép thư mục phần mềm vào nhiều USB cùng lúc.
   - Ghi log chi tiết quá trình sao chép.

3. Format USB hàng loạt:
   - Hiển thị danh sách USB đang kết nối.
   - Format nhanh nhiều USB về định dạng FAT32, đặt nhãn tự động.
   - Đảm bảo an toàn dữ liệu, tự động đóng ứng dụng đang mở trên USB.

4. Tháo USB an toàn:
   - Tháo đồng thời tất cả USB chỉ với một thao tác.
   - Hướng dẫn xử lý khi không tháo được USB.

5. Tải phần mềm tự động:
   - Đăng nhập và tải phần mềm từ danh sách chỉ định.
   - Theo dõi tiến trình, tự động chuyển tab và đóng tab cũ.
   - Lưu thông tin đăng nhập, dễ dàng cập nhật.

LƯU Ý QUAN TRỌNG:
- Đóng mọi ứng dụng đang mở trên USB trước khi format/tháo.
- Kiểm tra kỹ danh sách phần mềm trước khi sao chép.
- Đảm bảo kết nối internet ổn định khi tải phần mềm tự động.
- Thông tin đăng nhập được lưu riêng cho từng người dùng.

Mọi thắc mắc/hỗ trợ: Bùi Đức Vinh - Hotline: 7159
"""
    },
    "en": {
        "window_title": "USB Software Copy Adjustment Tool (USB Exclusive)_Bui Duc Vinh_PTHTCT_ver",
        "warning_text": "Read the instructions carefully before use",
        "about_btn": "Feature Introduction",
        "main_tab": "Main Functions",
        "auto_download_tab": "Auto Software Download",
        "zip_group": "ZIP Extraction",
        "zip_placeholder": "Folder containing ZIP files",
        "browse_btn": "Browse",
        "extract_btn": "Extract",
        "copy_group": "Folder Copy",
        "root_placeholder": "Common Root Folder",
        "browse_root": "Select Root",
        "soft_placeholder": "Software list (comma separated)",
        "clear_list": "Clear List",
        "load_file_btn": "Select via File",
        "usb_list_label": "USB List:",
        "refresh_usb": "Refresh USB List",
        "clear_usb": "Clear All USBs",
        "copy_btn": "Copy Files to USB",
        "format_group": "Format USB",
        "format_list_label": "USB List to format:",
        "refresh_format": "Refresh List",
        "format_btn": "Format USB",
        "eject_group": "Eject USB",
        "eject_list_label": "Connected USBs:",
        "eject_all": "Eject All USBs",
        "login_group": "Login Info",
        "username_label": "Username:",
        "password_label": "Password:",
        "username_placeholder": "Enter username",
        "password_placeholder": "Enter password",
        "update_login": "Update Login Info",
        "file_group": "Select Software List File",
        "file_placeholder": "Path to list file",
        "instruction_group": "Usage Instructions",
        "start_btn": "Start Login & Download",
        "status_done": "Finished!",
        "status_error": "An error occurred!",
        "confirm_title": "Confirm",
        "confirm_format": "Are you sure you want to format: {}? All data will be deleted.",
        "success_title": "Success",
        "error_title": "Error",
        "info_title": "Info",
        "warning_title": "Warning",
        "lang_label": "Language:",
        "login_warning": "Please enter both username and password!",
        "login_success": "Login information updated and saved successfully!",
        "selenium_not_ready": "The app requires Selenium + ChromeDriver to function.\nReason: ",
        "no_usb_to_format": "No USBs in the list to format. Please use *Refresh List*.",
        "no_usb_to_eject": "No USBs to eject.",
        "eject_success": "All USBs have been ejected successfully.\nPlease wait for the USB lights to turn off before unplugging.",
        "copy_success": "File copy to USB completed!",
        "extract_success": "ZIP extraction completed!",
        "clear_usb_success": "USB list has been cleared.",
        "no_usb_found": "No connected USBs found.",
        "format_drive_success": "Formatted drive {} successfully.",
        "format_process_done": "USB formatting process finished.",
        "load_file_success": "Software list loaded from file.",
        "read_file_error": "Cannot read file: ",
        "select_zip_warning": "Please select a folder containing ZIP files.",
        "extract_done_msg": "All ZIP files in the selected folder have been extracted.\nOriginal ZIP files moved to OLD folder.\nFolder list saved to {}",
        "no_zip_warning": "No ZIP files found in the selected folder.",
        "refresh_usb_warning": "Please refresh the USB list before copying.",
        "no_soft_warning": "Please enter the software list to copy.",
        "no_match_warning": "No matching folder found for: {}",
        "no_folder_warning": "No suitable folders found to copy.",
        "copy_done_msg": "Successfully copied {} files to USBs.\nLog saved at: {}",
        "copy_error": "An error occurred during copying: ",
        "save_login_error": "Could not save login info: ",
        "startup_error": "Could not start application:\n",
        "instruction_content": "1. Select text file containing software list\n2. Open login window\n3. Focus cursor on Username field\n4. Click 'Start Login & Download' button\n5. Wait for the process to complete",
        "about_text": """
USB SOFTWARE COPY ADJUSTMENT TOOL (USB EXCLUSIVE)
Version 6.5 - 2025/12/18
Author: Bui Duc Vinh

KEY FEATURES:

1. Automatic ZIP Extraction:
   - Extract all ZIP files in the specified folder, auto-creating subfolders.
   - Move extracted ZIP files to an OLD folder.
   - Export list of extracted folders.

2. Software Copy to USB:
   - Select root folder and enter software list (or load from file).
   - Auto-find and copy software folders to multiple USBs simultaneously.
   - Detailed logging of the copy process.

3. Batch USB Formatting:
   - Display a list of currently connected USB drives.
   - Fast format multiple USBs to FAT32, with automatic labeling.
   - Ensure data safety by auto-closing applications open on USB.

4. Safe USB Ejection:
   - Eject all USB drives at once with a single click.
   - Guidance for handling ejection issues.

5. Automatic Software Download:
   - Login and download software from a specified list.
   - Track progress, auto-switch tabs, and close old tabs.
   - Save and easily update login information.

IMPORTANT NOTES:
- Close all apps running from the USB before formatting/ejecting.
- Double-check the software list before starting the copy.
- Ensure a stable internet connection for automatic downloads.
- Login info is stored separately for each user.

Support/Inquiries: Bui Duc Vinh - Hotline: 7159
"""
    },
    "ja": {
        "window_title": "USBソフトウェアコピー調整ツール（USB専用）_裴徳荣_PTHTCT_ver",
        "warning_text": "ご使用前に取扱説明書をよくお読みください",
        "about_btn": "機能紹介",
        "main_tab": "主な機能",
        "auto_download_tab": "自動ダウンロード",
        "zip_group": "ZIP解凍",
        "zip_placeholder": "ZIPファイルを含むフォルダ",
        "browse_btn": "参照",
        "extract_btn": "解凍",
        "copy_group": "フォルダコピー",
        "root_placeholder": "ルートフォルダ",
        "browse_root": "ルートを選択",
        "soft_placeholder": "ソフトウェア名（カンマ区切り）",
        "clear_list": "リスト消去",
        "load_file_btn": "ファイルから選択",
        "usb_list_label": "USBリスト:",
        "refresh_usb": "リスト更新",
        "clear_usb": "全USB解除",
        "copy_btn": "USBへコピー",
        "format_group": "USBフォーマット",
        "format_list_label": "フォーマット対象USB:",
        "refresh_format": "リスト更新",
        "format_btn": "フォーマット",
        "eject_group": "USB取り出し",
        "eject_list_label": "接続中のUSB:",
        "eject_all": "全USB取り出し",
        "login_group": "ログイン情報",
        "username_label": "ユーザー名:",
        "password_label": "パスワード:",
        "username_placeholder": "ユーザー名を入力",
        "password_placeholder": "パスワードを入力",
        "update_login": "ログイン情報を更新",
        "file_group": "ソフト一覧ファイル選択",
        "file_placeholder": "ファイルへのパス",
        "instruction_group": "使用方法",
        "start_btn": "ログイン・DL開始",
        "status_done": "完了しました!",
        "status_error": "エラーが発生しました!",
        "confirm_title": "確認",
        "confirm_format": "ドライブ {} をフォーマットしてもよろしいですか? 全データが削除されます。",
        "success_title": "成功",
        "error_title": "エラー",
        "info_title": "通知",
        "warning_title": "警告",
        "lang_label": "言語:",
        "login_warning": "ユーザー名とパスワードを両方入力してください！",
        "login_success": "ログイン情報が正常に更新および保存されました！",
        "selenium_not_ready": "アプリの動作には Selenium + ChromeDriver が必要です。\n理由: ",
        "no_usb_to_format": "フォーマットするUSBがリストにありません。「リスト更新」をクリックしてください。",
        "no_usb_to_eject": "取り出すUSBがありません。",
        "eject_success": "すべてのUSBが正常に取り出されました。\nコンピュータから引き抜く前に、USBのライトが消えるのを待ってください。",
        "copy_success": "USBへのファイルコピーが完了しました！",
        "extract_success": "ZIP解凍が完了しました！",
        "clear_usb_success": "USBリストがクリアされました。",
        "no_usb_found": "接続されているUSBが見つかりません。",
        "format_drive_success": "ドライブ {} のフォーマットに成功しました。",
        "format_process_done": "USBフォーマットプロセスが完了しました。",
        "load_file_success": "ファイルからソフトウェア一覧を読み込みました。",
        "read_file_error": "ファイルを読み込めません: ",
        "select_zip_warning": "ZIPファイルを含むフォルダを選択してください。",
        "extract_done_msg": "選択したフォルダ内のすべてのZIPファイルが解凍されました。\n元のZIPファイルはOLDフォルダに移動されました。\nフォルダリストは {} に保存されました。",
        "no_zip_warning": "選択したフォルダ内にZIPファイルが見つかりません。",
        "refresh_usb_warning": "コピーの前にUSBリストを更新してください。",
        "no_soft_warning": "コピーするソフトウェア名を入力してください。",
        "no_match_warning": "{} に一致するフォルダが見つかりません。",
        "no_folder_warning": "コピーに適したフォルダが見つかりません。",
        "copy_done_msg": "{} 個のファイルをUSBへコピーしました。\nログは {} に保存されました。",
        "copy_error": "コピー中にエラーが発生しました: ",
        "save_login_error": "ログイン情報を保存できませんでした: ",
        "startup_error": "アプリケーションを起動できませんでした:\n",
        "instruction_content": "1. ソフトウェア一覧のテキストファイルを選択します\n2. ログイン画面を開きます\n3. ユーザー名入力欄にカーソルを合わせます\n4. 「ログイン・DL開始」ボタンをクリックします\n5. 処理が完了するまでお待ちください",
        "about_text": """
USBソフトウェアコピー調整ツール（USB専用）
バージョン 6.5 - 2025年12月18日
作成者：裴徳荣 (Bui Duc Vinh)

主な機能：

1. ZIPファイルの自動解凍：
   - 指定フォルダ内の全ZIPファイルを解凍し、サブフォルダを自動作成。
   - 解凍済みのZIPファイルを「OLD」フォルダへ移動。
   - 解凍したフォルダの一覧を出力。

2. USBへのソフトウェアコピー：
   - ルートフォルダの選択とソフトウェア名の入力（ファイル読み込み可）。
   - ソフトウェアフォルダを自動検索し、複数のUSBへ同時にコピー。
   - コピープロセスの詳細なログを記録。

3. USBの一括フォーマット：
   - 接続中のUSBドライブ一覧を表示。
   - 複数のUSBをFAT32形式で高速フォーマットし、ラベルを自動設定。
   - USB上の開いているアプリを自動終了し、データ安全を確保。

4. USBの安全な取り出し：
   - ワンクリックですべてのUSBドライブを同時に取り出し。
   - 取り出しに失敗した場合の対処法を案内。

5. ソフトウェアの自動ダウンロード：
   - ログイン後、指定したリストからソフトウェアを自動ダウンロード。
   - 進捗状況の追跡、タブの自動切り替え、古いタブの削除。
   - ログイン情報の保存と容易な更新。

重要な注意事項：
- フォーマットや取り出しの前に、USB上の全アプリを閉じてください。
- コピー開始前にソフトウェア名リストを再確認してください。
- 自動ダウンロード中は安定したインターネット接続を確保してください。
- ログイン情報はユーザーごとに個別に保存されます。

お問い合わせ/サポート：裴徳荣 (Bui Duc Vinh) - ホットライン：7159
"""
    },
    "zh": {
        "window_title": "USB 软件复制调整工具（USB 专用版）_裴德荣_PTHTCT_ver",
        "warning_text": "使用前请仔细阅读使用说明",
        "about_btn": "功能介绍",
        "main_tab": "主要功能",
        "auto_download_tab": "自动下载软件",
        "zip_group": "解压 ZIP",
        "zip_placeholder": "包含 ZIP 文件的文件夹",
        "browse_btn": "选择文件夹",
        "extract_btn": "解压",
        "copy_group": "文件夹复制",
        "root_placeholder": "公共根目录",
        "browse_root": "选择根目录",
        "soft_placeholder": "软件列表（用逗号分隔）",
        "clear_list": "清除列表",
        "load_file_btn": "从文件选择",
        "usb_list_label": "USB 列表：",
        "refresh_usb": "刷新 USB 列表",
        "clear_usb": "清除所有 USB 列表",
        "copy_btn": "复制文件到 USB",
        "format_group": "格式化 USB",
        "format_list_label": "待格式化 USB 列表：",
        "refresh_format": "刷新列表",
        "format_btn": "格式化 USB",
        "eject_group": "推出 USB",
        "eject_list_label": "当前连接的 USB 列表：",
        "eject_all": "推出所有 USB",
        "login_group": "登录信息",
        "username_label": "用户名：",
        "password_label": "密码：",
        "username_placeholder": "输入用户名",
        "password_placeholder": "输入密码",
        "update_login": "更新登录信息",
        "file_group": "选择软件列表文件",
        "file_placeholder": "软件列表文件路径",
        "instruction_group": "使用说明",
        "start_btn": "开始登录并下载",
        "status_done": "已完成！",
        "status_error": "发生了错误！",
        "confirm_title": "确认",
        "confirm_format": "您确定要格式化盘符 {} 吗？所有数据将被删除。",
        "success_title": "成功",
        "error_title": "错误",
        "info_title": "通知",
        "warning_title": "警告",
        "lang_label": "语言 (Language):",
        "login_warning": "请输入用户名和密码！",
        "login_success": "登录信息已成功更新并保存！",
        "selenium_not_ready": "应用程序需要 Selenium + ChromeDriver 才能运行。\n原因：",
        "no_usb_to_format": "列表中没有要格式化的 USB。请点击“刷新列表”。",
        "no_usb_to_eject": "没有可推出的 USB。",
        "eject_success": "所有 USB 已成功推出。\n在从计算机拔出之前，请等待 USB 指示灯完全熄灭。",
        "copy_success": "文件复制到 USB 已完成！",
        "extract_success": "ZIP 解压已完成！",
        "clear_usb_success": "USB 列表已清除。",
        "no_usb_found": "未找到连接的 USB。",
        "format_drive_success": "驱动器 {} 格式化成功。",
        "format_process_done": "USB 格式化过程已结束。",
        "load_file_success": "软件列表已从文件加载。",
        "read_file_error": "无法读取文件：",
        "select_zip_warning": "请选择包含 ZIP 文件的文件夹。",
        "extract_done_msg": "已解压所选文件夹中的所有 ZIP 文件。\n原始 ZIP 文件已移至 OLD 文件夹。\n文件夹列表已保存至 {}",
        "no_zip_warning": "在所选文件夹中未找到 ZIP 文件。",
        "refresh_usb_warning": "复制前请刷新 USB 列表。",
        "no_soft_warning": "请输入要复制的软件列表。",
        "no_match_warning": "未找到匹配项：{}",
        "no_folder_warning": "未找到适合复制的文件夹。",
        "copy_done_msg": "已成功将 {} 个文件复制到 USB。\n日志保存在：{}",
        "copy_error": "复制过程中发生错误：",
        "save_login_error": "无法保存登录信息：",
        "startup_error": "无法启动应用程序：\n",
        "instruction_content": "1. 选择包含要下载的软件列表的文本文件\n2. 打开登录窗口\n3. 将鼠标光标置于用户名输入框中\n4. 点击“开始登录并下载”按钮\n5. 等待程序执行",
        "about_text": """
USB 软件复制调整工具（USB 专用版）
版本 6.5 - 2025年12月18日
作者：裴德荣 (Bui Duc Vinh)

核心功能：

1. 自动 ZIP 解压：
   - 解压指定文件夹中的所有 ZIP 文件，自动创建子文件夹。
   - 将解压后的 ZIP 文件移动到 OLD 文件夹。
   - 导出已解压文件夹列表。

2. 软件复制到 USB：
   - 选择根目录并输入软件列表（或从文件加载）。
   - 自动查找并同时向多个 USB 复制软件文件夹。
   - 详细记录复制过程日志。

3. 批量格式化 USB：
   - 显示当前连接的 USB 驱动器列表。
   - 快速将多个 USB 格式化为 FAT32 格式，自动设置卷标。
   - 通过自动关闭 USB 上打开的应用程序确保数据安全。

4. 安全推出 USB：
   - 一键同时推出所有 USB 驱动器。
   - 处理推出失败时的操作向导。

5. 自动下载软件：
   - 自动登录并从指定列表下载软件。
   - 进度跟踪，自动切换标签页并关闭旧标签页。
   - 保存并轻松更新登录信息。

重要提示：
- 格式化/推出前请关闭 USB 上运行的所有应用程序。
- 开始复制前请仔细检查软件列表。
- 自动下载时请确保网络连接稳定。
- 登录信息为每个用户独立存储。

问题咨询/支持：裴德荣 (Bui Duc Vinh) - 热线：7159
"""
    }
}


def ensure_chromedriver(logger=print):
    """Đảm bảo có chromedriver, trả về đường dẫn hoặc None"""
    global CHROMEDRIVER_PATH
    if not SELENIUM_AVAILABLE:
        return None
    # Nếu đã có path rồi thì trả về luôn (cache)
    # Tuy nhiên, nếu muốn chắc chắn update mới nhất mỗi lần, có thể bỏ check cache này.
    # Nhưng ChromeDriverManager().install() cũng có cache của nó.
    
    try:
        # Sử dụng webdriver_manager để tự động tải/update driver phù hợp version Chrome
        CHROMEDRIVER_PATH = ChromeDriverManager().install()
        logger(f"✅ Tải/Kiểm tra chromedriver bằng webdriver_manager: {CHROMEDRIVER_PATH}")
        return CHROMEDRIVER_PATH
    except Exception as e:
        logger(f"⚠️ Không thể tải chromedriver tự động: {e}")
        if SELENIUM_ERROR:
            logger(f"⚠️ Selenium lỗi: {SELENIUM_ERROR}")
    return None


# Khởi tạo đường dẫn ChromeDriver nếu có thể
ensure_chromedriver(logger=write_log)


class BoxDomAutomation:
    """Tự động hóa Box bằng Selenium (DOM)"""
    BOX_SSO_URL = _LOCAL_CFG.get("box_sso_url", "")
    BOX_MAIN_URL = _LOCAL_CFG.get("box_main_url", "")

    def __init__(self, username, password, download_dir=None, headless=False, logger=write_log):
        if not SELENIUM_AVAILABLE:
            raise RuntimeError("Selenium chưa khả dụng, không thể dùng DOM automation.")
        self.username = username
        self.password = password
        default_download = download_dir or os.path.join(os.path.expanduser("~"), "Downloads")
        try:
            os.makedirs(default_download, exist_ok=True)
        except Exception as e:
            self.logger(f"⚠️ Không thể tạo thư mục tải xuống '{default_download}': {e}")
            default_download = download_dir  # giữ nguyên nếu không tạo được
        self.download_dir = default_download
        self.headless = headless
        self.logger = logger or (lambda msg: None)
        self.driver = None
        self.wait = None
        self.driver_path = ensure_chromedriver(logger=self.logger)

    def start(self):
        if not self.driver_path:
            raise RuntimeError("Không tìm thấy chromedriver. Vui lòng cài đặt hoặc chỉ định đường dẫn.")
        options = ChromeOptions()
        options.add_argument("--disable-blink-features=AutomationControlled")
        options.add_argument("--disable-infobars")
        options.add_argument("--start-maximized")
        options.add_argument("--no-sandbox")
        options.add_argument("--disable-dev-shm-usage")
        if self.headless:
            options.add_argument("--headless=new")

        if self.download_dir:
            prefs = {
                "download.default_directory": self.download_dir,
                "download.prompt_for_download": False,
                "download.directory_upgrade": True,
                "safebrowsing.enabled": True,
            }
            options.add_experimental_option("prefs", prefs)

        try:
            service = ChromeService(executable_path=self.driver_path)
            self.driver = webdriver.Chrome(service=service, options=options)
            self.wait = WebDriverWait(self.driver, 40)
            self.logger("✅ Đã khởi tạo ChromeDriver cho DOM automation")
        except WebDriverException as e:
            raise RuntimeError(f"Không thể khởi tạo ChromeDriver: {e}")

    def stop(self):
        if self.driver:
            try:
                self.driver.quit()
            except Exception:
                pass
            finally:
                self.driver = None
                self.wait = None
                self.logger("✅ Đã đóng ChromeDriver")

    def _wait_for_any(self, locators, description, timeout=40, condition=EC.presence_of_element_located):
        if not self.driver:
            raise RuntimeError("ChromeDriver chưa được khởi tạo")

        wait = WebDriverWait(self.driver, timeout)
        conditions = []
        for by, value in locators:
            try:
                conditions.append(condition((by, value)))
            except Exception as e:
                self.logger(f"⚠️ DOM automation: Không thể tạo condition cho selector {by}={value}: {e}")

        if not conditions:
            raise TimeoutException(f"Không có selector hợp lệ cho {description}")

        try:
            wait.until(EC.any_of(*conditions))
        except Exception as e:
            raise TimeoutException(f"Không tìm thấy {description} bằng các selector đã cho: {e}")

        for by, value in locators:
            try:
                element = self.driver.find_element(by, value)
                if element:
                    return element
            except Exception:
                continue

        raise TimeoutException(f"Không tìm thấy {description} mặc dù điều kiện đã thỏa.")

    def login(self):
        if not self.BOX_SSO_URL:
            raise RuntimeError("Chưa cấu hình box_sso_url trong config.local.json.")
        if not self.driver:
            self.start()
        self.logger("🔐 Đang mở trang đăng nhập Okta/Box...")
        self.driver.get(self.BOX_SSO_URL)

        username_input = self._wait_for_any(
            [
                (By.ID, "okta-signin-username"),
                (By.NAME, "username"),
                (By.CSS_SELECTOR, "input[type='email']"),
                # Các selector bổ sung cho giao diện Okta mới (OIE)
                (By.ID, "idp-discovery-username"),
                (By.NAME, "identifier"),
                (By.CSS_SELECTOR, "input[name='identifier']"),
                (By.CSS_SELECTOR, "input[autocomplete='username']"),
            ],
            "ô Username",
            timeout=45,
            condition=EC.element_to_be_clickable
        )
        username_input.clear()
        username_input.send_keys(self.username)

        # Kiểm tra nếu là form 2 bước (nhập user -> Next -> nhập pass)
        # Thử click nút Next nếu có
        try:
            next_button = self.driver.find_element(By.ID, "idp-discovery-submit")
            if next_button.is_displayed() and next_button.is_enabled():
                self.logger("ℹ️ Phát hiện form login 2 bước, nhấn Next...")
                next_button.click()
                time.sleep(2) # Chờ chuyển form
        except Exception:
            pass

        password_input = self._wait_for_any(
            [
                (By.ID, "okta-signin-password"),
                (By.NAME, "password"),
                (By.CSS_SELECTOR, "input[type='password']"),
                (By.NAME, "credentials.passcode"),
            ],
            "ô Password",
            timeout=45,
            condition=EC.element_to_be_clickable
        )
        password_input.clear()
        password_input.send_keys(self.password)

        self.logger("🔐 Đang gửi thông tin đăng nhập...")
        password_input.send_keys(Keys.ENTER)

        # Một số layout cần click nút Sign In riêng
        try:
            sign_in_button = self._wait_for_any(
                [
                    (By.ID, "okta-signin-submit"),
                    (By.CSS_SELECTOR, "input[type='submit']"),
                    (By.XPATH, "//button[contains(@data-type,'save') or contains(@id,'sign-in')][not(@disabled)]"),
                ],
                "nút Sign In",
                timeout=10,
                condition=EC.element_to_be_clickable
            )
            sign_in_button.click()
        except TimeoutException:
            pass

    def wait_for_home(self, timeout=60):
        if not self.driver:
            raise RuntimeError("ChromeDriver chưa được khởi tạo")
        self.logger("⌛ Đang chờ trang Box hiển thị logo/header...")
        try:
            # Đảm bảo trang hoàn tất trạng thái readyState
            try:
                WebDriverWait(self.driver, min(10, timeout)).until(
                    lambda d: d.execute_script("return document.readyState") == "complete"
                )
            except Exception:
                pass

            try:
                current_url = self.driver.current_url
                self.logger(f"ℹ️ DOM automation: URL hiện tại sau đăng nhập: {current_url}")
            except Exception:
                pass

            # Nếu chưa chuyển tới trang chính, điều hướng thủ công
            try:
                if not self.driver.current_url.startswith(self.BOX_MAIN_URL):
                    self.logger("ℹ️ DOM automation: chuyển hướng tới trang Box chính thủ công.")
                    self.driver.get(self.BOX_MAIN_URL)
            except Exception as nav_err:
                self.logger(f"⚠️ Không thể tự điều hướng tới Box main: {nav_err}")

            # Đảm bảo header hiện hữu
            self.wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "body")))
            self.wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "header")))

            try:
                header_logo = self._wait_for_any(
                    [
                        (By.CSS_SELECTOR, "header [aria-label='Box']"),
                        (By.CSS_SELECTOR, "[data-resin-target='logo']"),
                        (By.CSS_SELECTOR, "div.logo-wrapper"),
                        (By.CSS_SELECTOR, "div.logo-wrapper img"),
                        (By.CSS_SELECTOR, "div.logo-wrapper svg"),
                        (By.XPATH, "//span[contains(@class,'logo') and contains(translate(text(),'BOX','box'),'box')]"),
                    ],
                    "logo Box",
                    timeout=20,
                    condition=EC.visibility_of_element_located
                )
                if header_logo:
                    self.logger("✅ DOM automation: Đã nhận diện logo Box.")
            except TimeoutException:
                self.logger("⚠️ DOM automation: không thấy logo Box, thử dựa vào ô search.")

            search_input = self.ensure_search_input(timeout=timeout)
            if search_input:
                self.logger("✅ DOM automation: Đã nhận diện ô tìm kiếm.")
                return True
            return False
        except TimeoutException as e:
            raise TimeoutException(f"Không tìm thấy logo Box bằng DOM trong {timeout}s: {e}")

    def ensure_search_input(self, timeout=40):
        selectors = [
            (By.CSS_SELECTOR, "input[placeholder='Search files and folders']"),
            (By.CSS_SELECTOR, "input[placeholder*='Search'][type='search']"),
            (By.CSS_SELECTOR, "input[aria-label='Search files and folders']"),
            (By.CSS_SELECTOR, "input[aria-label*='Search'][type='search']"),
            (By.CSS_SELECTOR, "input[data-resin-target='search-bar-input']"),
            (By.CSS_SELECTOR, "div[data-testid='search-bar'] input"),
            (By.CSS_SELECTOR, "div[data-resin-component='search-bar'] input"),
            (By.CSS_SELECTOR, "input.bp_search_module_searchInput"),
            (By.CSS_SELECTOR, "input[class*='bp_search_module_searchInput']"),
            (By.CSS_SELECTOR, "input[name='search']"),
            (By.CSS_SELECTOR, "form[role='search'] input"),
            (By.XPATH, "//form[@role='search']//input"),
            (By.XPATH, "//input[@role='combobox' and @name='search']"),
            (By.XPATH, "//input[@role='combobox' and contains(@class,'search')]"),
        ]
        return self._wait_for_any(selectors, "ô tìm kiếm Box", timeout=timeout, condition=EC.element_to_be_clickable)

    def _build_search_result_locators(self, keyword):
        safe_keyword = keyword.strip()
        escaped = safe_keyword.replace('"', '\\"')
        lower_keyword = safe_keyword.lower()
        lower_escaped = lower_keyword.replace('"', '\\"')
        return [
            (By.CSS_SELECTOR, f'a[data-resin-target*="item-name"][title="{escaped}"]'),
            (By.CSS_SELECTOR, f'a[data-resin-target*="item-name"][title*="{escaped}"]'),
            (By.CSS_SELECTOR, f'a[data-resin-target*="item-name"] span[title="{escaped}"]'),
            (By.CSS_SELECTOR, f'a[data-resin-target*="item-name"] span[title*="{escaped}"]'),
            (By.XPATH, f'//div[@role="row"]//span[@title="{escaped}"]'),
            (By.XPATH, f'//div[@role="row"]//span[contains(@title,"{escaped}")]'),
            (By.XPATH, f'//span[contains(@class,"item-name") and normalize-space()="{escaped}"]'),
            (By.XPATH, f'//span[contains(@class,"item-name") and contains(normalize-space(),"{escaped}")]'),
            (By.XPATH, f'//span[contains(@class,"item-name") and contains(translate(normalize-space(),"ABCDEFGHIJKLMNOPQRSTUVWXYZ","abcdefghijklmnopqrstuvwxyz"),"{lower_escaped}")]'),
            (By.XPATH, f'//span[contains(@data-resin-target,"item-name") and contains(translate(., "ABCDEFGHIJKLMNOPQRSTUVWXYZ","abcdefghijklmnopqrstuvwxyz"),"{lower_escaped}")]'),
            (By.XPATH, f'//div[@role="option" or @role="row"]//span[contains(translate(., "ABCDEFGHIJKLMNOPQRSTUVWXYZ","abcdefghijklmnopqrstuvwxyz"),"{lower_escaped}")]'),
        ]

    def search(self, keyword):
        keyword = keyword.strip()
        encoded_keyword = quote_plus(keyword)
        search_url = f"{self.BOX_MAIN_URL}/search?query={encoded_keyword}"

        # Ưu tiên điều hướng trực tiếp tới trang search để tiết kiệm thời gian
        try:
            self.logger(f"🔍 Điều hướng trực tiếp tới trang tìm kiếm: {search_url}")
            self.driver.get(search_url)
            WebDriverWait(self.driver, 3).until(
                lambda d: keyword.lower() in d.title.lower() or d.find_elements(By.CSS_SELECTOR, "div[role='row']")
            )
            return
        except Exception as nav_err:
            self.logger(f"⚠️ Không thể điều hướng trực tiếp: {nav_err}. Thử nhập thủ công.")

        # Fallback: gõ thủ công vào ô tìm kiếm
        search_input = self.ensure_search_input(timeout=3)
        if not search_input:
            raise TimeoutException("Không tìm thấy ô tìm kiếm trên trang Box bằng DOM.")
        try:
            parent_container = search_input.find_element(By.XPATH, "./ancestor::form")
        except Exception:
            parent_container = None

        if parent_container:
            try:
                parent_container.click()
            except Exception:
                pass
        else:
            try:
                search_input.click()
            except Exception:
                self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", search_input)
                search_input.click()

        search_input.send_keys(Keys.CONTROL, 'a')
        search_input.send_keys(Keys.DELETE)
        search_input.send_keys(keyword)
        search_input.send_keys(Keys.ENTER)
        self.logger(f"🔍 Đang tìm '{keyword}' bằng DOM (fallback).")

    def open_item_from_results(self, keyword, timeout=10):
        locator_candidates = self._build_search_result_locators(keyword)

        result_description = f"kết quả tìm kiếm '{keyword}'"
        target = self._wait_for_any(
            locator_candidates,
            result_description,
            timeout=max(5, timeout // 2),
            condition=EC.presence_of_element_located
        )
        try:
            WebDriverWait(self.driver, 3).until(lambda d: target.is_displayed() and target.is_enabled())
        except TimeoutException:
            pass

        try:
            selected_text = target.text.strip()
            if selected_text and selected_text.lower() != keyword.lower():
                self.logger(f"ℹ️ DOM automation: chọn kết quả gần nhất '{selected_text}'.")
        except Exception:
            selected_text = keyword

        try:
            target.click()
        except ElementClickInterceptedException:
            self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", target)
            self.driver.execute_script("arguments[0].click();", target)

        self.logger(f"✅ Đã mở kết quả '{keyword}'")
        # Chờ trang chi tiết tải xong
        try:
            WebDriverWait(self.driver, 15).until(EC.url_contains("/file/"))
        except TimeoutException:
            self.logger("⚠️ DOM automation: URL chi tiết file hiển thị chậm.")

    def trigger_download(self, timeout=10):
        button = self._wait_for_any(
            [
                (By.XPATH, "//button[.//span[contains(translate(text(),'DOWNLOAD','download'),'download')]]"),
                (By.CSS_SELECTOR, "button[data-resin-target='download']"),
            ],
            "nút Download",
            timeout=timeout,
            condition=EC.element_to_be_clickable
        )
        button.click()
        self.logger("⬇️ Đã bấm nút Download")

        # Với một số giao diện, nút Download mở menu - chọn mục đầu
        try:
            menu_item = self._wait_for_any(
                [
                    (By.XPATH, "//button[@role='menuitem' and .//span[contains(text(),'Download')]]"),
                    (By.XPATH, "//span[contains(text(),'Download')]/ancestor::button[@role='menuitem']"),
                ],
                "menu Download",
                timeout=10,
                condition=EC.element_to_be_clickable
            )
            menu_item.click()
            self.logger("⬇️ Đã chọn menu Download")
        except TimeoutException:
            pass

    def wait_for_download_complete(self, timeout=120, poll_interval=1.0, min_wait=2.0):
        if not self.download_dir:
            self.logger("⏳ Tải xuống: không có thư mục download cố định, chờ tĩnh 5 giây.")
            time.sleep(min(timeout, 5))
            return

        download_path = Path(self.download_dir)
        if not download_path.exists():
            self.logger(f"⚠️ Thư mục tải xuống {download_path} không tồn tại, chờ tĩnh 5 giây.")
            time.sleep(min(timeout, 5))
            return

        start_time = time.time()
        existing_files = {item.name: item.stat().st_mtime for item in download_path.glob("*") if item.is_file()}
        self.logger(f"⏳ Đang theo dõi file tải xuống trong {download_path} ...")

        time.sleep(min(min_wait, timeout / 4))

        while time.time() - start_time < timeout:
            crdownloads = list(download_path.glob("*.crdownload")) + list(download_path.glob("*.tmp"))
            if not crdownloads:
                current_files = {item.name: item.stat().st_mtime for item in download_path.glob("*") if item.is_file()}
                new_files = [
                    name for name, mtime in current_files.items()
                    if name not in existing_files or mtime > existing_files.get(name, 0)
                ]
                if new_files:
                    self.logger(f"✅ Hoàn tất tải xuống: {', '.join(new_files)}")
                else:
                    self.logger("✅ Hoàn tất tải xuống (không xác định được tên file mới).")
                return
            time.sleep(poll_interval)

        self.logger("⚠️ Hết thời gian chờ tải xuống, tiếp tục bước kế tiếp.")

    def dismiss_any_popups(self):
        """Thử đóng các pop-up onboarding/coach mark nếu có"""
        if not self.driver:
            return
        dismiss_selectors = [
            (By.CSS_SELECTOR, "button[aria-label='Dismiss']"),
            (By.CSS_SELECTOR, "button[data-resin-target='guide-close']"),
            (By.XPATH, "//button[span[contains(translate(text(),'GOT IT','got it'),'got it')]]"),
        ]
        for by, value in dismiss_selectors:
            try:
                btn = self.driver.find_element(by, value)
                if btn.is_displayed():
                    btn.click()
                    self.logger("ℹ️ Đã đóng pop-up hướng dẫn Box.")
                    time.sleep(1)
            except Exception:
                continue

    def go_home(self, timeout=20):
        if not self.driver:
            return
        try:
            if not self.driver.current_url.startswith(self.BOX_MAIN_URL):
                self.driver.get(self.BOX_MAIN_URL)
            self.ensure_search_input(timeout=timeout)
            self.logger("↪️ Đã trở về trang chính Box.")
        except Exception as e:
            self.logger(f"⚠️ Không thể trở về trang chính Box: {e}")


def get_resource_path(relative_path):
    """Lấy đường dẫn tuyệt đối của file resource"""
    try:
        # Lấy đường dẫn MEIPASS khi chạy file .exe
        if hasattr(sys, '_MEIPASS'):
            base_path = sys._MEIPASS
            write_log(f"Đường dẫn MEIPASS: {base_path}")
        else:
            # Lấy thư mục chứa file Python (hoặc .exe) khi chạy file .py
            base_path = os.path.dirname(os.path.abspath(sys.argv[0]))
            write_log(f"Đường dẫn thư mục chứa file: {base_path}")

        # Kiểm tra ở thư mục gốc (nếu được add thẳng vào root của bundle)
        full_path_root = os.path.join(base_path, relative_path)
        write_log(f"Kiểm tra đường dẫn root: {full_path_root}")
        if os.path.exists(full_path_root):
             write_log(f"File tồn tại ở root: True")
             return full_path_root

        write_log(f"File không tồn tại: {relative_path}", True)
        return None

    except Exception as e:
        write_log(f"Lỗi khi lấy đường dẫn resource: {str(e)}", True)
        return None

class CustomMessageBox(QMessageBox):
    def __init__(self, parent, title, message, type="info"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setText(message)
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)
        
        if type == "info":
            self.setIcon(QMessageBox.Information)
        else:  # error
            self.setIcon(QMessageBox.Critical)

class LoadingDialog(QDialog):
    """Dialog hiển thị khi đang chờ load"""
    def __init__(self, parent=None, message="Đang xử lý..."):
        super().__init__(parent)
        self.setWindowTitle("Đang tải...")
        self.setWindowFlags(Qt.Dialog | Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint)
        self.setModal(True)
        
        # Thiết lập kích thước và vị trí
        self.setFixedSize(300, 120)
        self.setStyleSheet("""
            QDialog {
                background-color: white;
                border: 2px solid #0070C0;
                border-radius: 10px;
            }
        """)
        
        # Layout chính
        layout = QVBoxLayout(self)
        layout.setSpacing(15)
        layout.setContentsMargins(20, 20, 20, 20)
        
        # Label thông báo
        self.message_label = QLabel(message)
        self.message_label.setAlignment(Qt.AlignCenter)
        self.message_label.setStyleSheet("""
            QLabel {
                font-size: 12px;
                font-weight: bold;
                color: #333333;
            }
        """)
        layout.addWidget(self.message_label)
        
        # Progress bar
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)  # Indeterminate progress
        self.progress_bar.setStyleSheet("""
            QProgressBar {
                border: 1px solid #CCCCCC;
                border-radius: 5px;
                text-align: center;
                background-color: #F0F0F0;
                height: 20px;
            }
            QProgressBar::chunk {
                background-color: #0070C0;
                border-radius: 4px;
            }
        """)
        layout.addWidget(self.progress_bar)
        
        # Timer để cập nhật thông báo
        self.timer = QTimer()
        self.timer.timeout.connect(self.update_message)
        self.dots = 0
        self.base_message = message
        
    def update_message(self):
        """Cập nhật thông báo với dấu chấm động"""
        self.dots = (self.dots + 1) % 4
        dots_text = "." * self.dots
        self.message_label.setText(f"{self.base_message}{dots_text}")
    
    def set_message(self, message):
        """Thay đổi thông báo"""
        self.base_message = message
        self.message_label.setText(f"{message}.")
        self.dots = 0
    
    def showEvent(self, event):
        """Bắt đầu timer khi hiển thị"""
        super().showEvent(event)
        self.timer.start(500)  # Cập nhật mỗi 0.5 giây
        margin_x = 40
        margin_y = 80
        if self.parent():
            parent_geometry = self.parent().geometry()
            x = parent_geometry.x() + parent_geometry.width() - self.width() - margin_x
            y = parent_geometry.y() + parent_geometry.height() - self.height() - margin_y
            x = max(parent_geometry.x(), x)
            y = max(parent_geometry.y(), y)
            self.move(x, y)
        else:
            screen = QApplication.primaryScreen().geometry()
            x = screen.width() - self.width() - margin_x
            y = screen.height() - self.height() - margin_y
            self.move(max(0, x), max(0, y))
    
    def closeEvent(self, event):
        """Dừng timer khi đóng"""
        self.timer.stop()
        super().closeEvent(event)

class ZipExtractAndFolderCopyApp(QMainWindow):
    def __init__(self):
        super().__init__()
        self.folder_list = []
        self.folder_log = ""
        self.usb_list = []
        
        # Thay đổi vị trí lưu file cấu hình
        self.config_dir = os.path.join(os.getenv('APPDATA'), 'USB_Copy_Soft')
        self.config_file = os.path.join(self.config_dir, 'login_config.json')
        self.username, self.password = self.load_login_info()
        self.chromedriver_path = CHROMEDRIVER_PATH
        self.dom_enabled = False
        self.dom_disabled_reason = None

        if SELENIUM_AVAILABLE:
            detected_driver = ensure_chromedriver(logger=write_log)
            if detected_driver:
                self.dom_enabled = True
                self.chromedriver_path = detected_driver
            else:
                self.dom_disabled_reason = "Không tìm thấy chromedriver.exe phù hợp."
        else:
            self.dom_disabled_reason = f"Selenium chưa khả dụng: {SELENIUM_ERROR}"

        if self.dom_enabled:
            write_log("✅ Selenium DOM automation sẵn sàng (Selenium + ChromeDriver).")
        else:
            write_log(f"❌ Selenium DOM automation bị vô hiệu: {self.dom_disabled_reason}. Ứng dụng yêu cầu Selenium để hoạt động.")

        self.current_lang = "vi"
        self.init_ui()
        
        # Kiểm tra update sau 1 giây khởi động để không chặn UI
        QTimer.singleShot(1000, self.check_app_update)

    def compare_versions(self, ver1, ver2):
        """So sánh 2 version string a.b.c..., return True nếu ver1 > ver2"""
        try:
            parts1 = [int(x) for x in ver1.split('.')]
            parts2 = [int(x) for x in ver2.split('.')]
            return parts1 > parts2
        except:
            return False

    def check_app_update(self):
        """Kiểm tra phiên bản mới từ các folder share"""
        try:
            newest_ver = None
            newest_file = None
            
            for folder in UPDATE_FOLDERS:
                write_log(f"Đang kiểm tra update từ: {folder}")
                if not os.path.exists(folder):
                    write_log(f"⚠️ Không truy cập được folder: {folder}")
                    continue

                search_pattern = os.path.join(folder, UPDATE_FILE_PATTERN)
                files = glob.glob(search_pattern)
                
                for f_path in files:
                    filename = os.path.basename(f_path)
                    # Regex bắt version sau chữ 'ver': CopySoftUSB_new_ver6.2.exe -> 6.2
                    match = re.search(r'ver(\d+(\.\d+)*)', filename, re.IGNORECASE)
                    if match:
                        ver_str = match.group(1)
                        if newest_ver is None or self.compare_versions(ver_str, newest_ver):
                            newest_ver = ver_str
                            newest_file = f_path
            
            if newest_ver and self.compare_versions(newest_ver, CURRENT_VERSION):
                write_log(f"Phát hiện phiên bản mới: {newest_ver} (Hiện tại: {CURRENT_VERSION})")
                msg = QMessageBox(self)
                msg.setIcon(QMessageBox.Information)
                msg.setWindowTitle("Cập nhật phần mềm / Update")
                msg.setText(f"Đã có phiên bản mới: {newest_ver}\n(Phiên bản hiện tại: {CURRENT_VERSION})\n\nBạn có muốn cập nhật ngay không?\nDo you want to update now?")
                msg.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
                if msg.exec_() == QMessageBox.Yes:
                    self.perform_update(newest_file)
            else:
                write_log("Phần mềm đang ở phiên bản mới nhất.")
                
        except Exception as e:
            write_log(f"Lỗi kiểm tra update: {e}", True)

    def perform_update(self, new_file_path):
        """Thực hiện cập nhật tự động"""
        try:
            current_exe = sys.executable
            # Nếu đang chạy file .py thì không self-update được kiểu này, chỉ hỗ trợ .exe đóng gói
            if not getattr(sys, 'frozen', False):
                QMessageBox.warning(self, "Cảnh báo", "Chức năng cập nhật chỉ hoạt động trên file .exe đã đóng gói.\nVui lòng cập nhật thủ công source code.")
                return

            # Lấy tên file gốc của bản update (ví dụ: CopySoftUSB_new_ver7.1.exe)
            new_filename = os.path.basename(new_file_path)
            # Đường dẫn đích mới cho file exe sau khi update (cùng thư mục với file đang chạy)
            target_exe = os.path.join(os.path.dirname(current_exe), new_filename)
            
            # Copy file mới về dưới dạng tạm
            temp_exe = os.path.join(os.path.dirname(current_exe), "Update_Temp.exe")
            shutil.copy2(new_file_path, temp_exe)
            
            # Tạo file batch để xử lý việc đổi tên và xóa file cũ
            # Logic:
            # 1. Chờ app tắt
            # 2. Xóa file exe cũ đang chạy
            # 3. Đổi tên file Temp -> Target exe mới (Ví dụ: ...ver7.1.exe)
            # 4. Chạy file exe mới
            
            batch_file = os.path.join(os.path.dirname(current_exe), "update_script.bat")
            with open(batch_file, "w", encoding='utf-8') as f:
                f.write('@echo off\n')
                f.write('chcp 65001 > nul\n')
                f.write('timeout /t 2 /nobreak > NUL\n') # Chờ app tắt
                f.write(f'del "{current_exe}"\n') # Xóa bản cũ (ver 6.2)
                f.write(f'move "{temp_exe}" "{target_exe}"\n') # Đổi tên temp thành Ver 7.1
                f.write(f'start "" "{target_exe}"\n') # Chạy Ver 7.1
                f.write('(goto) 2>nul & del "%~f0"\n') # Xóa file bat

            # Chạy file batch và tắt app
            subprocess.Popen(batch_file, shell=True)
            sys.exit(0)
            
        except Exception as e:
            QMessageBox.critical(self, "Lỗi cập nhật", f"Không thể cập nhật: {e}")
            write_log(f"Lỗi update: {e}", True)

    def init_ui(self):
        title_ver = CURRENT_VERSION if CURRENT_VERSION != "UNKNOWN" else "Unknown"
        self.setWindowTitle(f"Copy USB Soft điều chỉnh(phiên bản dành riêng cho USB)_Bùi Đức Vinh_PTHTCT_ver {title_ver}")
        
        # Set icon cho cửa sổ
        icon_path = get_resource_path("pmusb.ico")
        if icon_path:
            self.setWindowIcon(QIcon(icon_path))
        
        # Lấy kích thước màn hình
        screen = QApplication.primaryScreen().geometry()
        screen_width = screen.width()
        screen_height = screen.height()
        
        # Tính toán kích thước cửa sổ (80% kích thước màn hình)
        window_width = int(screen_width * 0.8)
        window_height = int(screen_height * 0.8)
        
        # Tính toán vị trí để cửa sổ hiển thị ở giữa màn hình
        x = (screen_width - window_width) // 2
        y = (screen_height - window_height) // 2
        
        # Set kích thước và vị trí cửa sổ
        self.setGeometry(x, y, window_width, window_height)
        
        # Cho phép thay đổi kích thước cửa sổ
        self.setMinimumSize(1024, 768)  # Kích thước tối thiểu
        self.setWindowState(Qt.WindowMaximized)  # Mở cửa sổ ở chế độ toàn màn hình

        # Tạo widget chính
        main_widget = QWidget()
        self.setCentralWidget(main_widget)
        main_layout = QVBoxLayout(main_widget)

        # Thanh chọn ngôn ngữ
        lang_layout = QHBoxLayout()
        lang_layout.addStretch()
        self.lang_label = QLabel()
        lang_layout.addWidget(self.lang_label)
        self.lang_combo = QComboBox()
        self.lang_combo.addItems(["Tiếng Việt", "简体中文", "English", "日本語"])
        self.lang_combo.currentIndexChanged.connect(self.change_language)
        lang_layout.addWidget(self.lang_combo)
        main_layout.addLayout(lang_layout)

        # Cảnh báo
        self.warning_label = QLabel()
        self.warning_label.setStyleSheet("color: red; font-size: 18px; font-weight: bold;")
        self.warning_label.setAlignment(Qt.AlignCenter)
        main_layout.addWidget(self.warning_label)

        # Nút giới thiệu tính năng
        self.about_button = QPushButton()
        self.about_button.clicked.connect(self.show_about)
        main_layout.addWidget(self.about_button)

        # Tạo tab widget
        self.tab_widget = QTabWidget()
        main_layout.addWidget(self.tab_widget)

        # Tab chức năng chính
        self.main_tab = QWidget()
        self.tab_widget.addTab(self.main_tab, "")
        self.init_main_tab(self.main_tab)

        # Tab tải phần mềm tự động
        self.auto_download_tab = QWidget()
        self.tab_widget.addTab(self.auto_download_tab, "")
        self.init_auto_download_tab(self.auto_download_tab)

        # Cập nhật ngôn ngữ ban đầu
        self.retranslate_ui()

    def change_language(self, index):
        """Thay đổi ngôn ngữ ứng dụng"""
        langs = ["vi", "zh", "en", "ja"]
        self.current_lang = langs[index] if index < len(langs) else "vi"
        self.retranslate_ui()

    def get_text(self, key):
        """Lấy chuỗi dịch theo key"""
        return TRANSLATIONS[self.current_lang].get(key, key)

    def retranslate_ui(self):
        """Cập nhật toàn bộ text trên UI theo ngôn ngữ hiện tại"""
        t = TRANSLATIONS[self.current_lang]
        title_ver = CURRENT_VERSION if CURRENT_VERSION != "UNKNOWN" else "Unknown"
        self.setWindowTitle(f"{t['window_title']} {title_ver}")
        
        self.warning_label.setText(t['warning_text'])
        self.about_button.setText(t['about_btn'])
        
        # Tabs
        self.tab_widget.setTabText(0, t['main_tab'])
        self.tab_widget.setTabText(1, t['auto_download_tab'])

        # Main Tab elements
        self.zip_group.setTitle(t['zip_group'])
        self.zip_path_edit.setPlaceholderText(t['zip_placeholder'])
        self.browse_zip_btn.setText(t['browse_btn'])
        self.extract_btn.setText(t['extract_btn'])
        
        self.copy_group.setTitle(t['copy_group'])
        self.root_folder_edit.setPlaceholderText(t['root_placeholder'])
        self.browse_root_btn.setText(t['browse_root'])
        self.software_text.setPlaceholderText(t['soft_placeholder'])
        self.clear_list_btn.setText(t['clear_list'])
        self.load_file_btn.setText(t['load_file_btn'])
        self.usb_list_label_copy.setText(t['usb_list_label'])
        self.refresh_usb_btn_copy.setText(t['refresh_usb'])
        self.clear_usb_btn.setText(t['clear_usb'])
        self.copy_btn.setText(t['copy_btn'])
        
        self.format_group.setTitle(t['format_group'])
        self.format_list_label.setText(t['format_list_label'])
        self.refresh_format_btn.setText(t['refresh_format'])
        self.format_btn.setText(t['format_btn'])
        
        self.eject_group.setTitle(t['eject_group'])
        self.eject_list_label.setText(t['eject_list_label'])
        self.refresh_eject_btn.setText(t['refresh_format']) # Reuse literal
        self.eject_all_btn.setText(t['eject_all'])

        # Auto Download Tab elements
        self.login_group.setTitle(t['login_group'])
        self.username_label_ui.setText(t['username_label'])
        self.username_edit.setPlaceholderText(t['username_placeholder'])
        self.password_label_ui.setText(t['password_label'])
        self.password_edit.setPlaceholderText(t['password_placeholder'])
        self.update_login_btn.setText(t['update_login'])
        
        self.file_list_group.setTitle(t['file_group'])
        self.file_path_edit.setPlaceholderText(t['file_placeholder'])
        self.browse_file_btn.setText(t['browse_btn'])
        
        self.instruction_group.setTitle(t['instruction_group'])
        self.instruction_content_label.setText(t['instruction_content'])
        self.lang_label.setText(t['lang_label'])
        self.start_process_btn.setText(t['start_btn'])

    def init_main_tab(self, tab):
        layout = QHBoxLayout(tab)

        # Cột trái
        left_frame = QFrame()
        left_layout = QVBoxLayout(left_frame)

        # Phần giải nén ZIP
        self.zip_group = QGroupBox()
        zip_layout = QVBoxLayout()
        
        self.zip_path_edit = QLineEdit()
        self.zip_path_edit.setPlaceholderText("Thư mục chứa file ZIP")
        zip_layout.addWidget(self.zip_path_edit)
        
        zip_buttons = QHBoxLayout()
        self.browse_zip_btn = QPushButton()
        self.browse_zip_btn.clicked.connect(self.select_zip_folder)
        self.extract_btn = QPushButton()
        self.extract_btn.clicked.connect(self.start_extract)
        zip_buttons.addWidget(self.browse_zip_btn)
        zip_buttons.addWidget(self.extract_btn)
        zip_layout.addLayout(zip_buttons)
        
        self.zip_group.setLayout(zip_layout)
        left_layout.addWidget(self.zip_group)

        # Phần sao chép thư mục
        self.copy_group = QGroupBox()
        copy_layout = QVBoxLayout()
        
        self.root_folder_edit = QLineEdit()
        self.root_folder_edit.setPlaceholderText("Thư mục gốc chung")
        copy_layout.addWidget(self.root_folder_edit)
        
        self.browse_root_btn = QPushButton()
        self.browse_root_btn.clicked.connect(self.select_root_folder)
        copy_layout.addWidget(self.browse_root_btn)
        
        self.software_text = QTextEdit()
        self.software_text.setPlaceholderText("Danh sách phần mềm (phân cách bằng dấu phẩy)")
        copy_layout.addWidget(self.software_text)
        
        software_buttons = QHBoxLayout()
        self.clear_list_btn = QPushButton()
        self.clear_list_btn.clicked.connect(self.clear_software_list)
        self.load_file_btn = QPushButton()
        self.load_file_btn.clicked.connect(self.load_software_from_file)
        software_buttons.addWidget(self.clear_list_btn)
        software_buttons.addWidget(self.load_file_btn)
        copy_layout.addLayout(software_buttons)
        
        self.usb_listbox_copy = QListWidget()
        self.usb_list_label_copy = QLabel()
        copy_layout.addWidget(self.usb_list_label_copy)
        copy_layout.addWidget(self.usb_listbox_copy)
        
        usb_buttons = QHBoxLayout()
        self.refresh_usb_btn_copy = QPushButton()
        self.refresh_usb_btn_copy.clicked.connect(self.refresh_usb_list_for_copy)
        self.clear_usb_btn = QPushButton()
        self.clear_usb_btn.clicked.connect(self.clear_usb_list)
        usb_buttons.addWidget(self.refresh_usb_btn_copy)
        usb_buttons.addWidget(self.clear_usb_btn)
        copy_layout.addLayout(usb_buttons)
        
        self.copy_btn = QPushButton()
        self.copy_btn.clicked.connect(self.copy_files_to_usb)
        copy_layout.addWidget(self.copy_btn)
        
        self.copy_group.setLayout(copy_layout)
        left_layout.addWidget(self.copy_group)
        
        layout.addWidget(left_frame)

        # Cột phải
        right_frame = QFrame()
        right_layout = QVBoxLayout(right_frame)

        # Phần Format USB
        self.format_group = QGroupBox()
        format_layout = QVBoxLayout()
        
        self.usb_listbox = QListWidget()
        self.format_list_label = QLabel()
        format_layout.addWidget(self.format_list_label)
        format_layout.addWidget(self.usb_listbox)
        
        format_buttons = QHBoxLayout()
        self.refresh_format_btn = QPushButton()
        self.refresh_format_btn.clicked.connect(self.refresh_usb_list_format)
        self.format_btn = QPushButton()
        self.format_btn.clicked.connect(self.format_usb)
        format_buttons.addWidget(self.refresh_format_btn)
        format_buttons.addWidget(self.format_btn)
        format_layout.addLayout(format_buttons)
        
        self.format_group.setLayout(format_layout)
        right_layout.addWidget(self.format_group)

        # Phần Tháo USB
        self.eject_group = QGroupBox()
        eject_layout = QVBoxLayout()
        
        self.connected_usb_listbox = QListWidget()
        self.eject_list_label = QLabel()
        eject_layout.addWidget(self.eject_list_label)
        eject_layout.addWidget(self.connected_usb_listbox)
        
        eject_buttons = QHBoxLayout()
        self.refresh_eject_btn = QPushButton()
        self.refresh_eject_btn.clicked.connect(self.refresh_usb_list)
        self.eject_all_btn = QPushButton()
        self.eject_all_btn.clicked.connect(self.eject_all_usb)
        eject_buttons.addWidget(self.refresh_eject_btn)
        eject_buttons.addWidget(self.eject_all_btn)
        eject_layout.addLayout(eject_buttons)
        
        self.eject_group.setLayout(eject_layout)
        right_layout.addWidget(self.eject_group)
        
        layout.addWidget(right_frame)

    def init_auto_download_tab(self, tab):
        layout = QVBoxLayout(tab)

        # Thông tin đăng nhập
        self.login_group = QGroupBox()
        login_layout = QVBoxLayout()
        
        # Username
        username_layout = QHBoxLayout()
        self.username_label_ui = QLabel()
        username_layout.addWidget(self.username_label_ui)
        self.username_edit = QLineEdit(self.username)
        self.username_edit.setPlaceholderText("Nhập username")
        username_layout.addWidget(self.username_edit)
        login_layout.addLayout(username_layout)
        
        # Password
        password_layout = QHBoxLayout()
        self.password_label_ui = QLabel()
        password_layout.addWidget(self.password_label_ui)
        self.password_edit = QLineEdit(self.password)
        self.password_edit.setPlaceholderText("Nhập password")
        self.password_edit.setEchoMode(QLineEdit.Password)
        password_layout.addWidget(self.password_edit)
        login_layout.addLayout(password_layout)
        
        # Nút cập nhật
        self.update_login_btn = QPushButton()
        self.update_login_btn.clicked.connect(self.update_login_info)
        login_layout.addWidget(self.update_login_btn)
        
        self.login_group.setLayout(login_layout)
        layout.addWidget(self.login_group)

        # Chọn file
        self.file_list_group = QGroupBox()
        file_layout = QHBoxLayout()
        
        self.file_path_edit = QLineEdit()
        self.file_path_edit.setPlaceholderText("Đường dẫn file danh sách phần mềm")
        file_layout.addWidget(self.file_path_edit)
        
        self.browse_file_btn = QPushButton()
        self.browse_file_btn.clicked.connect(self.select_file)
        file_layout.addWidget(self.browse_file_btn)
        
        self.file_list_group.setLayout(file_layout)
        layout.addWidget(self.file_list_group)

        # Hướng dẫn
        self.instruction_group = QGroupBox()
        self.instruction_content_label = QLabel()
        self.instruction_content_label.setWordWrap(True)
        self.instruction_group.setLayout(QVBoxLayout())
        self.instruction_group.layout().addWidget(self.instruction_content_label)
        layout.addWidget(self.instruction_group)

        # Nút bắt đầu
        self.start_process_btn = QPushButton()
        self.start_process_btn.clicked.connect(self.start_process)
        layout.addWidget(self.start_process_btn)

        # Thông báo trạng thái
        self.status_label = QLabel("")
        layout.addWidget(self.status_label)

        # Thanh tiến trình
        self.progress_bar = QProgressBar()
        layout.addWidget(self.progress_bar)





    def show_about(self):
        t = TRANSLATIONS[self.current_lang]
        about_text = t["about_text"]
        # Tạo cửa sổ thông báo tùy chỉnh
        msg_box = QMessageBox(self)
        msg_box.setWindowTitle(t["about_btn"])
        msg_box.setIcon(QMessageBox.Information)
        
        # Tạo widget chứa nội dung có thể cuộn
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(600)  # Đặt chiều rộng tối thiểu
        scroll.setMinimumHeight(400)  # Đặt chiều cao tối thiểu
        
        # Tạo widget chứa text
        content = QWidget()
        layout = QVBoxLayout(content)
        
        # Tạo label chứa text
        label = QLabel(about_text)
        label.setWordWrap(True)  # Cho phép text tự động xuống dòng
        label.setTextFormat(Qt.PlainText)  # Hiển thị text dạng plain text
        layout.addWidget(label)
        
        # Thêm widget vào scroll area
        scroll.setWidget(content)
        
        # Thêm scroll area vào layout của message box
        layout = QVBoxLayout()
        layout.addWidget(scroll)
        
        # Tạo widget chứa layout
        container = QWidget()
        container.setLayout(layout)
        
        # Thêm container vào message box
        msg_box.layout().addWidget(container, 0, 0, 1, msg_box.layout().columnCount())
        
        # Thêm nút OK
        msg_box.addButton(QMessageBox.Ok)
        
        # Hiển thị message box
        msg_box.exec_()

    def select_zip_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục chứa file ZIP")
        if folder:
            self.zip_path_edit.setText(folder)

    def select_root_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục gốc")
        if folder:
            self.root_folder_edit.setText(folder)

    def select_file(self):
        t = TRANSLATIONS[self.current_lang]
        file_path = QFileDialog.getOpenFileName(
            self,
            t["file_group"],
            "",
            "Text files (*.txt);;All files (*.*)"
        )[0]
        if file_path:
            self.file_path_edit.setText(file_path)

    def clear_software_list(self):
        self.software_text.clear()

    def clear_usb_list(self):
        t = TRANSLATIONS[self.current_lang]
        self.usb_listbox_copy.clear()
        QMessageBox.information(self, t["info_title"], t["clear_usb_success"] if "clear_usb_success" in t else "Đã xóa toàn bộ danh sách USB.")

    def get_usb_drives(self):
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

    def refresh_usb_list_for_copy(self):
        t = TRANSLATIONS[self.current_lang]
        try:
            self.usb_listbox_copy.clear()
            usb_drives = self.get_usb_drives()
            self.usb_listbox_copy.addItems(usb_drives)
            if not usb_drives:
                QMessageBox.information(self, t["info_title"], t["no_usb_found"])
        except Exception as e:
            QMessageBox.critical(self, t["error_title"], f"{t['refresh_usb']} Error: {str(e)}")

    def refresh_usb_list_format(self):
        t = TRANSLATIONS[self.current_lang]
        try:
            self.usb_listbox.clear()
            usb_drives = self.get_usb_drives()
            self.usb_listbox.addItems(usb_drives)
            if not usb_drives:
                QMessageBox.information(self, t["info_title"], t["no_usb_found"])
        except Exception as e:
            QMessageBox.critical(self, t["error_title"], f"{t['refresh_format']} Error: {str(e)}")

    def refresh_usb_list(self):
        t = TRANSLATIONS[self.current_lang]
        try:
            self.connected_usb_listbox.clear()
            usb_drives = self.get_usb_drives()
            self.connected_usb_listbox.addItems(usb_drives)
            if not usb_drives:
                QMessageBox.information(self, t["info_title"], t["no_usb_found"])
        except Exception as e:
            QMessageBox.critical(self, t["error_title"], f"{t['eject_group']} Error: {str(e)}")

    def format_usb(self):
        t = TRANSLATIONS[self.current_lang]
        usb_list = [self.usb_listbox.item(i).text() for i in range(self.usb_listbox.count())]
        if not usb_list:
            QMessageBox.warning(self, t["warning_title"], "Không có USB nào trong danh sách để format, hãy bấm vào chức năng ※Làm mới danh sách※ nhé.")
            return

        reply = QMessageBox.question(
            self,
            t["confirm_title"],
            t["confirm_format"].format(', '.join(usb_list)),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )

        if reply == QMessageBox.Yes:
            for drive in usb_list:
                try:
                    # Lấy ký tự ổ đĩa (ví dụ: 'H' từ 'H:')
                    drive_letter = drive.replace(":", "").strip()
                    
                    # Sử dụng lệnh format tiêu chuẩn nhưng chạy qua Shell của Windows
                    # Điều này giúp tránh lỗi DLL Initialization và tương thích mọi phiên bản Windows
                    cmd = f"format {drive_letter}: /FS:FAT32 /Q /Y"
                    
                    result = subprocess.run(
                        cmd,
                        shell=True,
                        capture_output=True,
                        text=True,
                        check=True
                    )
                    
                    QMessageBox.information(self, t["info_title"], t["format_drive_success"].format(drive))
                except Exception as e:
                    error_msg = str(e)
                    if hasattr(e, 'stderr') and e.stderr:
                        error_msg = e.stderr
                    QMessageBox.critical(self, t["error_title"], f"{t['error_title']} ({drive}): {error_msg}")

            self.usb_listbox.clear()
            QMessageBox.information(self, t["info_title"], t["format_process_done"])

    def eject_all_usb(self):
        t = TRANSLATIONS[self.current_lang]
        usb_list = [self.connected_usb_listbox.item(i).text() for i in range(self.connected_usb_listbox.count())]
        if not usb_list:
            QMessageBox.information(self, t["info_title"], t["no_usb_to_eject"])
            return

        errors = []
        successfully_ejected = []
        max_attempts = 5 # Số lần thử tối đa

        for usb in usb_list:
            success = False
            for attempt in range(max_attempts):
                try:
                    # Phương pháp chính và an toàn nhất: Sử dụng PowerShell Shell.Application
                    result = subprocess.run(
                        ["powershell", "-Command", f"(New-Object -ComObject Shell.Application).Namespace(17).ParseName('{usb}\\').InvokeVerb('Eject')"],
                        capture_output=True,
                        text=True,
                        check=True 
                    )
                    time.sleep(10) # Đợi 10 giây để hệ thống xử lý
                    
                    if not self.is_usb_connected(usb):
                        successfully_ejected.append(usb)
                        success = True
                        break 
                except Exception as e:
                    print(f"Lỗi khi tháo {usb} lần {attempt + 1}: {str(e)}")
                
                time.sleep(1) 

            if not success:
                errors.append(usb)

        self.connected_usb_listbox.clear()

        if errors:
            QMessageBox.warning(self, t["warning_title"], f"Error ejecting: {', '.join(errors)}")
        else:
            QMessageBox.information(self, t["info_title"], t["eject_success"])

    def should_use_dom_automation(self):
        return self.dom_enabled and SELENIUM_AVAILABLE and self.chromedriver_path

    def start_process_dom(self, software_list):
        """Thực hiện đăng nhập và tải bằng Selenium (DOM)"""
        # Xác định thư mục download cùng cấp với file thực thi
        if getattr(sys, 'frozen', False):
            current_dir = os.path.dirname(sys.executable)
        else:
            current_dir = os.path.dirname(os.path.abspath(__file__))

        automation = BoxDomAutomation(
            self.username,
            self.password,
            download_dir=current_dir,
            headless=False,
            logger=write_log
        )
        downloaded_count = 0
        failed_software = []

        try:
            self.status_label.setText("Đang khởi tạo trình duyệt tự động (DOM)...")
            QApplication.processEvents()

            automation.start()
            automation.login()

            self.status_label.setText("Đang chờ trang Box tải (DOM)...")
            QApplication.processEvents()
            automation.wait_for_home(timeout=10)
            write_log("✅ DOM automation: Trang Box đã tải xong (logo/search input sẵn sàng)")
            # Thử đóng pop-up nếu xuất hiện
            try:
                automation.dismiss_any_popups()
            except Exception:
                pass

            total_software = len(software_list)
            write_log(f"ℹ️ DOM automation: danh sách phần mềm gồm {total_software} mục")
            self.progress_bar.setMaximum(total_software)
            self.progress_bar.setValue(0)

            for index, software in enumerate(software_list, start=1):
                try:
                    status = f"[DOM] ({index}/{total_software}) Đang xử lý: {software}"
                    self.status_label.setText(status)
                    QApplication.processEvents()
                    write_log(status)

                    automation.search(software)
                    automation.open_item_from_results(software)
                    automation.trigger_download()
                    automation.wait_for_download_complete()
                    automation.go_home(timeout=10)

                    downloaded_count += 1
                    self.progress_bar.setValue(downloaded_count)
                    self.status_label.setText(f"[DOM] Đã tải: {software} ({downloaded_count}/{total_software})")
                    QApplication.processEvents()
                except Exception as item_error:
                    failed_software.append((software, str(item_error)))
                    write_log(f"⚠️ DOM automation lỗi với {software}: {item_error}", True)
                    self.status_label.setText(f"[DOM] Lỗi khi xử lý {software}, xem log để biết chi tiết.")
                    QApplication.processEvents()

            if failed_software:
                message = "\n".join([f"- {name}: {err}" for name, err in failed_software])
                write_log(f"⚠️ DOM automation hoàn tất với lỗi: \n{message}", True)
                QMessageBox.warning(
                    self,
                    "Hoàn tất với cảnh báo",
                    f"DOM automation đã chạy xong nhưng có {len(failed_software)} phần mềm lỗi:\n{message}"
                )
            else:
                write_log("✅ DOM automation hoàn tất tất cả phần mềm")
                QMessageBox.information(self, "Thành công", "DOM automation đã tải xong tất cả phần mềm!")

        finally:
            automation.stop()

    def is_usb_connected(self, usb):
        try:
            # Cố gắng truy cập thông tin của ổ đĩa. Nếu thành công, USB vẫn đang kết nối.
            os.stat(f"{usb}\\")
            return True
        except OSError:
            # Nếu có lỗi khi truy cập (ví dụ: ổ đĩa không tồn tại hoặc không thể truy cập),
            # thì USB đã được ngắt kết nối.
            return False

    def load_software_from_file(self):
        t = TRANSLATIONS[self.current_lang]
        file_path = QFileDialog.getOpenFileName(
            self,
            t["file_group"],
            "",
            "Text files (*.txt);;All files (*.*)"
        )[0]
        if file_path:
            try:
                with open(file_path, 'r', encoding='utf-8') as file:
                    software_list = [line.strip() for line in file.readlines() if line.strip()]
                    content = ', '.join(software_list)
                    self.software_text.clear()
                    self.software_text.setText(content)
                QMessageBox.information(self, t["info_title"], t["load_file_success"])
            except Exception as e:
                QMessageBox.critical(self, t["error_title"], f"{t['read_file_error']}{str(e)}")

    def start_extract(self):
        t = TRANSLATIONS[self.current_lang]
        zip_folder = self.zip_path_edit.text()
        if zip_folder:
            self.extract_all_zip(zip_folder)
        else:
            QMessageBox.warning(self, t["warning_title"], t["select_zip_warning"])

    def extract_all_zip(self, zip_folder):
        t = TRANSLATIONS[self.current_lang]
        has_zip = False
        extracted_folders = []
        zip_files = []

        for filename in os.listdir(zip_folder):
            if filename.endswith('.zip'):
                has_zip = True
                zip_path = os.path.join(zip_folder, filename)
                folder_name = os.path.splitext(filename)[0]
                target_folder = os.path.join(zip_folder, folder_name)
                
                with zipfile.ZipFile(zip_path, 'r') as zip_ref:
                    has_root_folder = any('/' in file for file in zip_ref.namelist())
                    
                    if has_root_folder:
                        zip_ref.extractall(zip_folder)
                        root_folder = zip_ref.namelist()[0].split('/')[0]
                        extracted_folders.append(root_folder)
                    else:
                        os.makedirs(target_folder, exist_ok=True)
                        zip_ref.extractall(target_folder)
                        extracted_folders.append(folder_name)
                
                zip_files.append(zip_path)
                print(f'Done: {filename}')
        
        if has_zip:
            old_folder = os.path.join(zip_folder, "OLD")
            os.makedirs(old_folder, exist_ok=True)
            
            for zip_file in zip_files:
                shutil.move(zip_file, old_folder)
            
            txt_file_path = os.path.join(zip_folder, 'ten_folder_soft_da_giai_nen.txt')
            with open(txt_file_path, 'w', encoding='utf-8') as txt_file:
                for folder in extracted_folders:
                    txt_file.write(f"{folder}\n")
            
            QMessageBox.information(
                self,
                t["info_title"],
                t["extract_done_msg"].format(txt_file_path)
            )
        else:
            QMessageBox.warning(self, t["warning_title"], t["no_zip_warning"])

    def copy_files_to_usb(self):
        t = TRANSLATIONS[self.current_lang]
        root_folder = self.root_folder_edit.text()
        if not root_folder:
            QMessageBox.critical(self, t["error_title"], t["root_placeholder"])
            return

        software_list = [s.strip() for s in self.software_text.toPlainText().split(',') if s.strip()]
        usb_drives = [self.usb_listbox_copy.item(i).text() for i in range(self.usb_listbox_copy.count())]
        
        if not usb_drives:
            QMessageBox.critical(self, t["error_title"], t["refresh_usb_warning"])
            return

        if not software_list:
            QMessageBox.critical(self, t["error_title"], t["no_soft_warning"])
            return

        folder_list = []
        for software in software_list:
            matching_folders = self.find_matching_folders(software, root_folder)
            if matching_folders:
                folder_list.extend(matching_folders)
            else:
                QMessageBox.warning(self, t["warning_title"], t["no_match_warning"].format(software))

        if not folder_list:
            QMessageBox.critical(self, t["error_title"], t["no_folder_warning"])
            return

        log_file = None
        try:
            log_dir = r"D:\Log_USB"
            os.makedirs(log_dir, exist_ok=True)

            log_filename = f"log_{datetime.now().strftime('%Y%m%d')}.txt"
            log_file = os.path.join(log_dir, log_filename)

            total_files_to_copy = 0
            total_files_copied = 0

            with open(log_file, "a", encoding="utf-8") as log:
                log.write("### LOG START ###\n")
                log.write(f"Root: {root_folder}\n")
                log.write(f"USBs: {usb_drives}\n")
                log.write(f"Folders: {folder_list}\n")
                log.write("\n")

                for usb in usb_drives:
                    usb_files_copied = 0
                    for folder in folder_list:
                        full_folder_path = os.path.join(root_folder, folder)
                        if os.path.exists(full_folder_path):
                            folder_files = 0

                            if folder.upper() in ["SKIP", "ES_SKIP.ON", "ES_SKIP"]:
                                for root, _, files in os.walk(full_folder_path):
                                    if "ES_SKIP.ON" in files:
                                        source_file = os.path.join(root, "ES_SKIP.ON")
                                        target_file = os.path.join(usb, "ES_SKIP.ON")
                                        try:
                                            shutil.copy2(source_file, target_file)
                                            usb_files_copied += 1
                                            total_files_copied += 1
                                            log.write(f"Copied ES_SKIP.ON to {usb}\n")
                                        except Exception as e:
                                            log.write(f"Error copying ES_SKIP.ON: {str(e)}\n")
                            else:
                                for root, _, files in os.walk(full_folder_path):
                                    folder_files += len(files)
                                    for file in files:
                                        try:
                                            source_file = os.path.join(root, file)
                                            target_file = os.path.join(usb, file)
                                            shutil.copy2(source_file, target_file)
                                            usb_files_copied += 1
                                            total_files_copied += 1
                                        except Exception as e:
                                            log.write(f"Error copying {source_file}: {str(e)}\n")

                                log.write(f"Copied {folder_files} files from {folder} to {usb}\n")
                    
                    log.write(f"Total files copied to {usb}: {usb_files_copied}\n\n")

                log.write(f"Total files copied: {total_files_copied}\n")
                log.write("### LOG END ###\n\n")

            QMessageBox.information(
                self,
                t["info_title"],
                t["copy_done_msg"].format(total_files_copied, log_file)
            )

        except Exception as e:
            QMessageBox.critical(self, t["error_title"], f"{t['copy_error']}{str(e)}")

    def find_matching_folders(self, search_term, root_folder):
        matching_folders = []
        found_folders = set()  # Dùng set để tránh trùng lặp
        
        if search_term.upper() in ["SKIP", "ES_SKIP.ON", "ES_SKIP"]:
            for root, dirs, files in os.walk(root_folder):
                if "ES_SKIP.ON" in files:
                    folder_name = os.path.basename(root)
                    if folder_name not in found_folders:
                        matching_folders.append(folder_name)
                        found_folders.add(folder_name)
            return matching_folders

        if len(search_term) < 12:
            return matching_folders

        search_pattern = search_term[1:]
        
        for root, dirs, _ in os.walk(root_folder):
            for dir_name in dirs:
                # Bỏ qua nếu là thư mục có đuôi .zip
                if dir_name.lower().endswith('.zip'):
                    continue
                if search_pattern.lower() in dir_name.lower():
                    if dir_name not in found_folders:
                        matching_folders.append(dir_name)
                        found_folders.add(dir_name)
        
        return matching_folders

    def start_process(self):
        """Bắt đầu quá trình tải phần mềm"""
        t = TRANSLATIONS[self.current_lang]
        # Kiểm tra trước khi thực hiện các thao tác khác
        file_path = self.file_path_edit.text().strip()
        if not file_path:
            QMessageBox.warning(self, t["warning_title"], t["file_placeholder"])
            return
        try:
            # Lấy thông tin đăng nhập
            self.username, self.password = self.load_login_info()

            if not self.should_use_dom_automation():
                reason = self.dom_disabled_reason or "Unknown"
                write_log(f"❌ Selenium DOM automation không khả dụng: {reason}", True)
                QMessageBox.critical(
                    self,
                    t["error_title"],
                    f"{t['selenium_not_ready']}{reason}"
                )
                return

            software_list = self.read_software_list()
            write_log("🔁 Bắt đầu luồng Selenium (DOM) – OCR/Template đã bị vô hiệu hóa hoàn toàn.")
            self.start_process_dom(software_list)
            self.status_label.setText(t["status_done"])
        except Exception as e:
            self.status_label.setText(t["status_error"])
            write_log(f"Lỗi trong quá trình đăng nhập: {str(e)}", True)
            QMessageBox.critical(self, t["error_title"], f"{t['status_error']}: {str(e)}")

    def read_software_list(self):
        file_path = self.file_path_edit.text().strip()
        if not file_path:
            raise Exception("Vui lòng chọn file danh sách phần mềm trước khi thực hiện thao tác!")
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                lines = f.readlines()
            if not lines:
                raise ValueError("File không được trống")
            software_list = [line.strip() for line in lines if line.strip()]
            if not software_list:
                raise ValueError("File không chứa tên phần mềm hợp lệ.")
            return software_list
        except Exception as e:
            raise Exception(f"Lỗi đọc file: {str(e)}")

    def show_error(self, message):
        """Hiển thị thông báo lỗi"""
        msg = QMessageBox()
        msg.setIcon(QMessageBox.Critical)
        msg.setText("Lỗi")
        msg.setInformativeText(message)
        msg.setWindowTitle("Thông báo")
        msg.exec_()

    def load_login_info(self):
        """Đọc thông tin đăng nhập từ file cấu hình"""
        default_username = ""
        default_password = ""
        
        try:
            # Tạo thư mục nếu chưa tồn tại
            os.makedirs(self.config_dir, exist_ok=True)
            
            if os.path.exists(self.config_file):
                with open(self.config_file, 'r', encoding='utf-8') as f:
                    config = json.load(f)
                    return config.get('username', default_username), config.get('password', default_password)
        except Exception as e:
            print(f"Lỗi khi đọc file cấu hình: {str(e)}")
        
        return default_username, default_password

    def save_login_info(self):
        """Lưu thông tin đăng nhập vào file cấu hình"""
        try:
            # Đảm bảo thư mục tồn tại
            os.makedirs(self.config_dir, exist_ok=True)
            
            config = {
                'username': self.username,
                'password': self.password
            }
            with open(self.config_file, 'w', encoding='utf-8') as f:
                json.dump(config, f, indent=4)
        except Exception as e:
            t = TRANSLATIONS[self.current_lang]
            QMessageBox.critical(self, t["error_title"], f"{t['save_login_error']}{str(e)}")

    def update_login_info(self):
        t = TRANSLATIONS[self.current_lang]
        new_username = self.username_edit.text().strip()
        new_password = self.password_edit.text().strip()
        
        if not new_username or not new_password:
            QMessageBox.warning(self, t["warning_title"], t["login_warning"])
            return
            
        self.username = new_username
        self.password = new_password
        
        # Lưu thông tin mới vào file cấu hình
        self.save_login_info()
        
        QMessageBox.information(self, t["info_title"], t["login_success"])

if __name__ == "__main__":
    try:
        app = QApplication(sys.argv)
        app.setStyle('Fusion')
        font = QFont("Segoe UI", 9)
        app.setFont(font)
        
        # Thêm thông tin về đường dẫn
        try:
            if hasattr(sys, '_MEIPASS'):
                mei_path = sys._MEIPASS
                write_log(f"Đường dẫn MEIPASS: {mei_path}")
                write_log(f"Thư mục hiện tại: {os.getcwd()}")
                write_log(f"Thư mục tạm thời: {os.environ.get('TEMP')}")
                write_log(f"Thư mục AppData: {os.environ.get('APPDATA')}")
                
                # Kiểm tra các file ảnh
                image_files = ['search_bar.png', 'download_button.png', 'Box_image.png']
                for image in image_files:
                    image_path = os.path.join(mei_path, 'images', image)
                    write_log(f"Đường dẫn file {image}: {image_path}")
                    write_log(f"File {image} tồn tại: {os.path.exists(image_path)}")
        except Exception as e:
            write_log(f"Lỗi khi kiểm tra đường dẫn: {str(e)}", True)
        
        window = ZipExtractAndFolderCopyApp()
        window.show()
        sys.exit(app.exec_())
    except Exception as e:
        # Tạm thời dùng Tiếng Việt vì app chưa khởi tạo xong self.current_lang
        QMessageBox.critical(None, "Lỗi / Error", f"Không thể khởi động ứng dụng / Could not start application:\n{str(e)}")
        sys.exit(1)