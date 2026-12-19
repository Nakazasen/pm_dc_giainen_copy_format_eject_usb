import sys
import os
from PyQt5.QtWidgets import QApplication, QMessageBox
from PyQt5.QtGui import QFont

# Ensure the parent directory is in sys.path if running from another location
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from core.logger import write_log
from core.config import mei_path
from gui.main_window import ZipExtractAndFolderCopyApp

def main():
    try:
        app = QApplication(sys.argv)
        app.setStyle('Fusion')
        font = QFont("Segoe UI", 9)
        app.setFont(font)
        
        try:
            if hasattr(sys, '_MEIPASS'):
                import core.config
                core.config.mei_path = sys._MEIPASS
                write_log(f"Đường dẫn MEIPASS: {sys._MEIPASS}")
                write_log(f"Thư mục hiện tại: {os.getcwd()}")
                write_log(f"Thư mục tạm thời: {os.environ.get('TEMP')}")
                write_log(f"Thư mục AppData: {os.environ.get('APPDATA')}")
                
                image_files = ['search_bar.png', 'download_button.png', 'Box_image.png']
                for image in image_files:
                    image_path = os.path.join(sys._MEIPASS, 'images', image)
                    write_log(f"File {image} tồn tại: {os.path.exists(image_path)}")
        except Exception as e:
            write_log(f"Lỗi khi kiểm tra đường dẫn: {str(e)}", True)
        
        window = ZipExtractAndFolderCopyApp()
        window.show()
        sys.exit(app.exec_())
    except Exception as e:
        QMessageBox.critical(None, "Lỗi / Error", f"Không thể khởi động ứng dụng / Could not start application:\n{str(e)}")
        sys.exit(1)

if __name__ == "__main__":
    main()
