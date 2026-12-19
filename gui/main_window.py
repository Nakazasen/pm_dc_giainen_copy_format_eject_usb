import os
import sys
import json
import shutil
import glob
import re
import subprocess
from datetime import datetime

from PyQt5.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, 
                           QLabel, QPushButton, QLineEdit, QTextEdit, QListWidget, 
                           QFileDialog, QMessageBox, QTabWidget, QFrame, QGroupBox,
                           QScrollArea, QProgressBar, QDialog, QComboBox)
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QFont, QIcon

from core.config import CURRENT_VERSION, PROJECT_ROOT, UPDATE_FOLDERS, UPDATE_FILE_PATTERN
from core.logger import write_log, get_resource_path
from core.i18n import TRANSLATIONS
from services.automation import SELENIUM_AVAILABLE, SELENIUM_ERROR, CHROMEDRIVER_PATH, BoxDomAutomation, ensure_chromedriver
from services.file_manager import extract_all_zip, find_matching_folders, copy_folders_to_usbs
from services.usb_manager import get_usb_drives, format_usb_drive, eject_usb_drive


class CustomMessageBox(QMessageBox):
    def __init__(self, parent, title, message, type="info"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setText(message)
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)
        
        if type == "info":
            self.setIcon(QMessageBox.Information)
        else:
            self.setIcon(QMessageBox.Critical)


class LoadingDialog(QDialog):
    """Dialog hiển thị khi đang chờ load"""
    def __init__(self, parent=None, message="Đang xử lý..."):
        super().__init__(parent)
        self.setWindowTitle("Đang tải...")
        self.setWindowFlags(Qt.Dialog | Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint)
        self.setModal(True)
        
        self.setFixedSize(300, 120)
        self.setStyleSheet("""
            QDialog {
                background-color: white;
                border: 2px solid #0070C0;
                border-radius: 10px;
            }
        """)
        
        layout = QVBoxLayout(self)
        layout.setSpacing(15)
        layout.setContentsMargins(20, 20, 20, 20)
        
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
        
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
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
        
        self.timer = QTimer()
        self.timer.timeout.connect(self.update_message)
        self.dots = 0
        self.base_message = message
        
    def update_message(self):
        self.dots = (self.dots + 1) % 4
        dots_text = "." * self.dots
        self.message_label.setText(f"{self.base_message}{dots_text}")
    
    def set_message(self, message):
        self.base_message = message
        self.message_label.setText(f"{message}.")
        self.dots = 0
    
    def showEvent(self, event):
        super().showEvent(event)
        self.timer.start(500)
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
        self.timer.stop()
        super().closeEvent(event)


class ZipExtractAndFolderCopyApp(QMainWindow):
    def __init__(self):
        super().__init__()
        self.folder_list = []
        self.folder_log = ""
        self.usb_list = []
        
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
            write_log("✅ Selenium DOM automation sẵn sàng.")
        else:
            write_log(f"❌ Selenium DOM automation bị vô hiệu: {self.dom_disabled_reason}")

        self.current_lang = "vi"
        self.init_ui()
        
        QTimer.singleShot(1000, self.check_app_update)

    def compare_versions(self, ver1, ver2):
        try:
            parts1 = [int(x) for x in ver1.split('.')]
            parts2 = [int(x) for x in ver2.split('.')]
            return parts1 > parts2
        except:
            return False

    def check_app_update(self):
        try:
            newest_ver = None
            newest_file = None
            
            for folder in UPDATE_FOLDERS:
                if not os.path.exists(folder):
                    continue

                search_pattern = os.path.join(folder, UPDATE_FILE_PATTERN)
                files = glob.glob(search_pattern)
                
                for f_path in files:
                    filename = os.path.basename(f_path)
                    match = re.search(r'ver(\d+(\.\d+)*)', filename, re.IGNORECASE)
                    if match:
                        ver_str = match.group(1)
                        if newest_ver is None or self.compare_versions(ver_str, newest_ver):
                            newest_ver = ver_str
                            newest_file = f_path
            
            if newest_ver and self.compare_versions(newest_ver, CURRENT_VERSION):
                msg = QMessageBox(self)
                msg.setIcon(QMessageBox.Information)
                msg.setWindowTitle("Cập nhật phần mềm / Update")
                msg.setText(f"Đã có phiên bản mới: {newest_ver}\n(Phiên bản hiện tại: {CURRENT_VERSION})\n\nBạn có muốn cập nhật ngay không?")
                msg.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
                if msg.exec_() == QMessageBox.Yes:
                    self.perform_update(newest_file)
                
        except Exception as e:
            write_log(f"Lỗi kiểm tra update: {e}", True)

    def perform_update(self, new_file_path):
        try:
            current_exe = sys.executable
            if not getattr(sys, 'frozen', False):
                QMessageBox.warning(self, "Cảnh báo", "Chức năng cập nhật chỉ hoạt động trên file .exe đã đóng gói.")
                return

            new_filename = os.path.basename(new_file_path)
            target_exe = os.path.join(os.path.dirname(current_exe), new_filename)
            temp_exe = os.path.join(os.path.dirname(current_exe), "Update_Temp.exe")
            shutil.copy2(new_file_path, temp_exe)
            
            batch_file = os.path.join(os.path.dirname(current_exe), "update_script.bat")
            with open(batch_file, "w", encoding='utf-8') as f:
                f.write('@echo off\n')
                f.write('chcp 65001 > nul\n')
                f.write('timeout /t 2 /nobreak > NUL\n')
                f.write(f'del "{current_exe}"\n')
                f.write(f'move "{temp_exe}" "{target_exe}"\n')
                f.write(f'start "" "{target_exe}"\n')
                f.write('(goto) 2>nul & del "%~f0"\n')

            subprocess.Popen(batch_file, shell=True)
            sys.exit(0)
            
        except Exception as e:
            QMessageBox.critical(self, "Lỗi cập nhật", f"Không thể cập nhật: {e}")

    def init_ui(self):
        title_ver = CURRENT_VERSION if CURRENT_VERSION != "UNKNOWN" else "Unknown"
        self.setWindowTitle(f"Copy USB Soft điều chỉnh(phiên bản dành riêng cho USB)_Bùi Đức Vinh_PTHTCT_ver {title_ver}")
        
        icon_path = get_resource_path("pmusb.ico")
        if icon_path:
            self.setWindowIcon(QIcon(icon_path))
        
        screen = QApplication.primaryScreen().geometry()
        window_width = int(screen.width() * 0.8)
        window_height = int(screen.height() * 0.8)
        x = (screen.width() - window_width) // 2
        y = (screen.height() - window_height) // 2
        
        self.setGeometry(x, y, window_width, window_height)
        self.setMinimumSize(1024, 768)
        self.setWindowState(Qt.WindowMaximized)

        main_widget = QWidget()
        self.setCentralWidget(main_widget)
        main_layout = QVBoxLayout(main_widget)

        lang_layout = QHBoxLayout()
        lang_layout.addStretch()
        self.lang_label = QLabel()
        lang_layout.addWidget(self.lang_label)
        self.lang_combo = QComboBox()
        self.lang_combo.addItems(["Tiếng Việt", "简体中文", "English", "日本語"])
        self.lang_combo.currentIndexChanged.connect(self.change_language)
        lang_layout.addWidget(self.lang_combo)
        main_layout.addLayout(lang_layout)

        self.warning_label = QLabel()
        self.warning_label.setStyleSheet("color: red; font-size: 18px; font-weight: bold;")
        self.warning_label.setAlignment(Qt.AlignCenter)
        main_layout.addWidget(self.warning_label)

        self.about_button = QPushButton()
        self.about_button.clicked.connect(self.show_about)
        main_layout.addWidget(self.about_button)

        self.tab_widget = QTabWidget()
        main_layout.addWidget(self.tab_widget)

        self.main_tab = QWidget()
        self.tab_widget.addTab(self.main_tab, "")
        self.init_main_tab(self.main_tab)

        self.auto_download_tab = QWidget()
        self.tab_widget.addTab(self.auto_download_tab, "")
        self.init_auto_download_tab(self.auto_download_tab)

        self.retranslate_ui()

    def change_language(self, index):
        langs = ["vi", "zh", "en", "ja"]
        self.current_lang = langs[index] if index < len(langs) else "vi"
        self.retranslate_ui()

    def retranslate_ui(self):
        t = TRANSLATIONS[self.current_lang]
        title_ver = CURRENT_VERSION if CURRENT_VERSION != "UNKNOWN" else "Unknown"
        self.setWindowTitle(f"{t['window_title']} {title_ver}")
        
        self.warning_label.setText(t['warning_text'])
        self.about_button.setText(t['about_btn'])
        
        self.tab_widget.setTabText(0, t['main_tab'])
        self.tab_widget.setTabText(1, t['auto_download_tab'])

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
        self.refresh_eject_btn.setText(t['refresh_format'])
        self.eject_all_btn.setText(t['eject_all'])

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

        left_frame = QFrame()
        left_layout = QVBoxLayout(left_frame)

        self.zip_group = QGroupBox()
        zip_layout = QVBoxLayout()
        self.zip_path_edit = QLineEdit()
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

        self.copy_group = QGroupBox()
        copy_layout = QVBoxLayout()
        self.root_folder_edit = QLineEdit()
        copy_layout.addWidget(self.root_folder_edit)
        
        self.browse_root_btn = QPushButton()
        self.browse_root_btn.clicked.connect(self.select_root_folder)
        copy_layout.addWidget(self.browse_root_btn)
        
        self.software_text = QTextEdit()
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
        self.copy_btn.clicked.connect(self.start_copy)
        copy_layout.addWidget(self.copy_btn)
        
        self.copy_group.setLayout(copy_layout)
        left_layout.addWidget(self.copy_group)
        layout.addWidget(left_frame)

        right_frame = QFrame()
        right_layout = QVBoxLayout(right_frame)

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
        self.format_btn.clicked.connect(self.start_format)
        format_buttons.addWidget(self.refresh_format_btn)
        format_buttons.addWidget(self.format_btn)
        format_layout.addLayout(format_buttons)
        self.format_group.setLayout(format_layout)
        right_layout.addWidget(self.format_group)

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
        self.eject_all_btn.clicked.connect(self.start_eject)
        eject_buttons.addWidget(self.refresh_eject_btn)
        eject_buttons.addWidget(self.eject_all_btn)
        eject_layout.addLayout(eject_buttons)
        self.eject_group.setLayout(eject_layout)
        right_layout.addWidget(self.eject_group)

        layout.addWidget(right_frame)

    def init_auto_download_tab(self, tab):
        layout = QVBoxLayout(tab)

        self.login_group = QGroupBox()
        login_layout = QVBoxLayout()
        username_layout = QHBoxLayout()
        self.username_label_ui = QLabel()
        username_layout.addWidget(self.username_label_ui)
        self.username_edit = QLineEdit(self.username)
        username_layout.addWidget(self.username_edit)
        login_layout.addLayout(username_layout)
        
        password_layout = QHBoxLayout()
        self.password_label_ui = QLabel()
        password_layout.addWidget(self.password_label_ui)
        self.password_edit = QLineEdit(self.password)
        self.password_edit.setEchoMode(QLineEdit.Password)
        password_layout.addWidget(self.password_edit)
        login_layout.addLayout(password_layout)
        
        self.update_login_btn = QPushButton()
        self.update_login_btn.clicked.connect(self.update_login_info)
        login_layout.addWidget(self.update_login_btn)
        self.login_group.setLayout(login_layout)
        layout.addWidget(self.login_group)

        self.file_list_group = QGroupBox()
        file_layout = QHBoxLayout()
        self.file_path_edit = QLineEdit()
        file_layout.addWidget(self.file_path_edit)
        self.browse_file_btn = QPushButton()
        self.browse_file_btn.clicked.connect(self.select_file)
        file_layout.addWidget(self.browse_file_btn)
        self.file_list_group.setLayout(file_layout)
        layout.addWidget(self.file_list_group)

        self.instruction_group = QGroupBox()
        self.instruction_content_label = QLabel()
        self.instruction_content_label.setWordWrap(True)
        self.instruction_group.setLayout(QVBoxLayout())
        self.instruction_group.layout().addWidget(self.instruction_content_label)
        layout.addWidget(self.instruction_group)

        self.start_process_btn = QPushButton()
        self.start_process_btn.clicked.connect(self.start_process)
        layout.addWidget(self.start_process_btn)

        self.status_label = QLabel("")
        layout.addWidget(self.status_label)

        self.progress_bar = QProgressBar()
        layout.addWidget(self.progress_bar)

    def show_about(self):
        t = TRANSLATIONS[self.current_lang]
        msg_box = QMessageBox(self)
        msg_box.setWindowTitle(t["about_btn"])
        msg_box.setIcon(QMessageBox.Information)
        
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(600)
        scroll.setMinimumHeight(400)
        
        content = QWidget()
        layout = QVBoxLayout(content)
        label = QLabel(t["about_text"])
        label.setWordWrap(True)
        label.setTextFormat(Qt.PlainText)
        layout.addWidget(label)
        
        scroll.setWidget(content)
        
        layout = QVBoxLayout()
        layout.addWidget(scroll)
        container = QWidget()
        container.setLayout(layout)
        msg_box.layout().addWidget(container, 0, 0, 1, msg_box.layout().columnCount())
        msg_box.addButton(QMessageBox.Ok)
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
            self, t["file_group"], "", "Text files (*.txt);;All files (*.*)"
        )[0]
        if file_path:
            self.file_path_edit.setText(file_path)

    def clear_software_list(self):
        self.software_text.clear()

    def clear_usb_list(self):
        t = TRANSLATIONS[self.current_lang]
        self.usb_listbox_copy.clear()
        QMessageBox.information(self, t["info_title"], t.get("clear_usb_success", "Đã xóa toàn bộ danh sách USB."))

    def refresh_usb_list_for_copy(self):
        t = TRANSLATIONS[self.current_lang]
        try:
            self.usb_listbox_copy.clear()
            usb_drives = get_usb_drives()
            self.usb_listbox_copy.addItems(usb_drives)
            if not usb_drives:
                QMessageBox.information(self, t["info_title"], t["no_usb_found"])
        except Exception as e:
            QMessageBox.critical(self, t["error_title"], f"{t['refresh_usb']} Error: {str(e)}")

    def refresh_usb_list_format(self):
        t = TRANSLATIONS[self.current_lang]
        try:
            self.usb_listbox.clear()
            usb_drives = get_usb_drives()
            self.usb_listbox.addItems(usb_drives)
            if not usb_drives:
                QMessageBox.information(self, t["info_title"], t["no_usb_found"])
        except Exception as e:
            QMessageBox.critical(self, t["error_title"], f"{t['refresh_format']} Error: {str(e)}")

    def refresh_usb_list(self):
        t = TRANSLATIONS[self.current_lang]
        try:
            self.connected_usb_listbox.clear()
            usb_drives = get_usb_drives()
            self.connected_usb_listbox.addItems(usb_drives)
            if not usb_drives:
                QMessageBox.information(self, t["info_title"], t["no_usb_found"])
        except Exception as e:
            QMessageBox.critical(self, t["error_title"], f"{t['eject_group']} Error: {str(e)}")

    def start_format(self):
        t = TRANSLATIONS[self.current_lang]
        usb_list = [self.usb_listbox.item(i).text() for i in range(self.usb_listbox.count())]
        if not usb_list:
            QMessageBox.warning(self, t["warning_title"], t["no_usb_to_format"])
            return

        reply = QMessageBox.question(self, t["confirm_title"], t["confirm_format"].format(', '.join(usb_list)), QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reply == QMessageBox.Yes:
            for drive in usb_list:
                try:
                    format_usb_drive(drive)
                    QMessageBox.information(self, t["info_title"], t["format_drive_success"].format(drive))
                except Exception as e:
                    error_msg = str(e)
                    if hasattr(e, 'stderr') and e.stderr:
                        error_msg = e.stderr
                    QMessageBox.critical(self, t["error_title"], f"{t['error_title']} ({drive}): {error_msg}")

            self.usb_listbox.clear()
            QMessageBox.information(self, t["info_title"], t["format_process_done"])

    def start_eject(self):
        t = TRANSLATIONS[self.current_lang]
        usb_list = [self.connected_usb_listbox.item(i).text() for i in range(self.connected_usb_listbox.count())]
        if not usb_list:
            QMessageBox.information(self, t["info_title"], t["no_usb_to_eject"])
            return

        errors = []
        for usb in usb_list:
            success = eject_usb_drive(usb)
            if not success:
                errors.append(usb)

        self.connected_usb_listbox.clear()
        if errors:
            QMessageBox.warning(self, t["warning_title"], f"Error ejecting: {', '.join(errors)}")
        else:
            QMessageBox.information(self, t["info_title"], t["eject_success"])

    def load_software_from_file(self):
        t = TRANSLATIONS[self.current_lang]
        file_path = QFileDialog.getOpenFileName(self, t["file_group"], "", "Text files (*.txt);;All files (*.*)")[0]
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
            has_zip, txt_file_path = extract_all_zip(zip_folder)
            if has_zip:
                QMessageBox.information(self, t["info_title"], t["extract_done_msg"].format(txt_file_path))
            else:
                QMessageBox.warning(self, t["warning_title"], t["no_zip_warning"])
        else:
            QMessageBox.warning(self, t["warning_title"], t["select_zip_warning"])

    def start_copy(self):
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
            matching_folders = find_matching_folders(software, root_folder)
            if matching_folders:
                folder_list.extend(matching_folders)
            else:
                QMessageBox.warning(self, t["warning_title"], t["no_match_warning"].format(software))

        if not folder_list:
            QMessageBox.critical(self, t["error_title"], t["no_folder_warning"])
            return

        try:
            total_copied, log_file = copy_folders_to_usbs(root_folder, folder_list, usb_drives)
            QMessageBox.information(self, t["info_title"], t["copy_done_msg"].format(total_copied, log_file))
        except Exception as e:
            QMessageBox.critical(self, t["error_title"], f"{t['copy_error']}{str(e)}")

    def start_process(self):
        t = TRANSLATIONS[self.current_lang]
        file_path = self.file_path_edit.text().strip()
        if not file_path:
            QMessageBox.warning(self, t["warning_title"], t["file_placeholder"])
            return
            
        try:
            self.username, self.password = self.load_login_info()
            if not self.dom_enabled:
                QMessageBox.critical(self, t["error_title"], f"{t['selenium_not_ready']}{self.dom_disabled_reason}")
                return

            with open(file_path, 'r', encoding='utf-8') as f:
                software_list = [line.strip() for line in f.readlines() if line.strip()]
                
            if not software_list:
                raise ValueError("File không chứa tên phần mềm hợp lệ.")

            self.start_process_dom(software_list)
            self.status_label.setText(t["status_done"])
            
        except Exception as e:
            self.status_label.setText(t["status_error"])
            QMessageBox.critical(self, t["error_title"], f"{t['status_error']}: {str(e)}")

    def start_process_dom(self, software_list):
        if getattr(sys, 'frozen', False):
            current_dir = os.path.dirname(sys.executable)
        else:
            current_dir = PROJECT_ROOT

        automation = BoxDomAutomation(self.username, self.password, download_dir=current_dir, headless=False, logger=write_log)
        downloaded_count = 0
        failed_software = []

        try:
            self.status_label.setText("Đang khởi tạo trình duyệt...")
            QApplication.processEvents()

            automation.start()
            automation.login()

            self.status_label.setText("Đang chờ trang Box tải...")
            QApplication.processEvents()
            automation.wait_for_home(timeout=10)
            
            try:
                automation.dismiss_any_popups()
            except:
                pass

            total_software = len(software_list)
            self.progress_bar.setMaximum(total_software)
            self.progress_bar.setValue(0)

            for index, software in enumerate(software_list, start=1):
                try:
                    status = f"({index}/{total_software}) Đang xử lý: {software}"
                    self.status_label.setText(status)
                    QApplication.processEvents()

                    automation.search(software)
                    automation.open_item_from_results(software)
                    automation.trigger_download()
                    automation.wait_for_download_complete()
                    automation.go_home(timeout=10)

                    downloaded_count += 1
                    self.progress_bar.setValue(downloaded_count)
                    self.status_label.setText(f"Đã tải: {software} ({downloaded_count}/{total_software})")
                    QApplication.processEvents()
                except Exception as item_error:
                    failed_software.append((software, str(item_error)))
                    self.status_label.setText(f"Lỗi khi xử lý {software}")
                    QApplication.processEvents()

            if failed_software:
                message = "\n".join([f"- {name}: {err}" for name, err in failed_software])
                QMessageBox.warning(self, "Hoàn tất với cảnh báo", f"Đã chạy xong nhưng có lỗi:\n{message}")
            else:
                QMessageBox.information(self, "Thành công", "Đã tải xong tất cả phần mềm!")

        finally:
            automation.stop()

    def load_login_info(self):
        default_username = ""
        default_password = ""
        try:
            os.makedirs(self.config_dir, exist_ok=True)
            if os.path.exists(self.config_file):
                with open(self.config_file, 'r', encoding='utf-8') as f:
                    config = json.load(f)
                    return config.get('username', default_username), config.get('password', default_password)
        except Exception as e:
            pass
        return default_username, default_password

    def save_login_info(self):
        try:
            os.makedirs(self.config_dir, exist_ok=True)
            config = {'username': self.username, 'password': self.password}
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
        self.save_login_info()
        QMessageBox.information(self, t["info_title"], t["login_success"])
