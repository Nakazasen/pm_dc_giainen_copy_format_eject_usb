import os
import traceback
from datetime import datetime
import shutil
import tempfile
import atexit
import sys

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

def cleanup_mei_folder():
    """Xóa thư mục MEI khi tắt chương trình (chỉ xóa ở chế độ --onefile)"""
    from core.config import mei_path
    if mei_path and os.path.exists(mei_path):
        try:
            temp_dir = tempfile.gettempdir()
            if temp_dir.lower() in os.path.abspath(mei_path).lower():
                write_log(f"Đang xóa thư mục MEI: {mei_path}")
                shutil.rmtree(mei_path, ignore_errors=True)
                write_log("Đã xóa thư mục MEI thành công")
            else:
                write_log(f"Bỏ qua việc xóa thư mục MEI vì chạy từ thư mục cài đặt: {mei_path}")
        except Exception as e:
            write_log(f"Lỗi khi xóa thư mục MEI: {str(e)}", True)

atexit.register(cleanup_mei_folder)

def get_resource_path(relative_path):
    """Lấy đường dẫn tuyệt đối của file resource"""
    try:
        if hasattr(sys, '_MEIPASS'):
            base_path = sys._MEIPASS
        else:
            base_path = os.path.dirname(os.path.abspath(sys.argv[0]))

        full_path_root = os.path.join(base_path, relative_path)
        if os.path.exists(full_path_root):
             return full_path_root

        return None
    except Exception as e:
        write_log(f"Lỗi khi lấy đường dẫn resource: {str(e)}", True)
        return None
