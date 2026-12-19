import os
from collections import Counter
import tkinter as tk
from tkinter import filedialog, scrolledtext, messagebox
import shutil
import zipfile
import re
from tkinter import ttk
import string
import ctypes
import sys
import json
import glob
import subprocess

# --- Auto Update Config (loaded from optional gitignored config.local.json) ---
def _load_update_folders():
    base_dir = os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else os.path.dirname(os.path.abspath(__file__))
    candidates = [os.path.join(base_dir, "config.local.json")]
    if hasattr(sys, '_MEIPASS'):
        candidates.insert(0, os.path.join(sys._MEIPASS, "config.local.json"))
    for cfg_path in candidates:
        if os.path.isfile(cfg_path):
            try:
                with open(cfg_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                folders = data.get("compare_soft_update_folders", [])
                if isinstance(folders, list):
                    return folders
            except Exception:
                continue
    return []

UPDATE_FOLDERS = _load_update_folders()
UPDATE_FILE_PATTERN = "phanmemsosanhfiletrongfolder_ver*.exe"

def get_current_version():
    """Lấy version từ tên file exe đang chạy"""
    try:
        if not getattr(sys, 'frozen', False):
            return "1.5" # Version Dev
            
        filename = os.path.basename(sys.executable)
        match = re.search(r'ver(\d+(\.\d+)*)', filename, re.IGNORECASE)
        if match:
            return match.group(1)
    except Exception:
        pass
    return "UNKNOWN"

CURRENT_VERSION = get_current_version()

def check_app_update():
    """Kiểm tra phiên bản mới từ các folder share"""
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
                    if newest_ver is None or ver_str > newest_ver:
                        newest_ver = ver_str
                        newest_file = f_path
        
        if newest_ver and newest_ver > CURRENT_VERSION:
            if messagebox.askyesno("Cập nhật phần mềm", 
                f"Đã có phiên bản mới: {newest_ver}\n(Phiên bản hiện tại: {CURRENT_VERSION})\n\nBạn có muốn cập nhật ngay không?"):
                perform_update(newest_file)
    except Exception:
        pass

def perform_update(new_file_path):
    """Thực hiện cập nhật tự động"""
    try:
        current_exe = sys.executable
        if not getattr(sys, 'frozen', False):
            messagebox.showwarning("Cảnh báo", "Chức năng cập nhật chỉ hoạt động trên file .exe đã đóng gói.")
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
        messagebox.showerror("Lỗi cập nhật", f"Không thể cập nhật: {e}")

# --- Multi-language Support ---
TRANSLATIONS = {
    'vi': {
        'app_title': "Quản lý phần mềm - Bùi Đức Vinh",
        'header': "QUẢN LÝ PHẦN MỀM",
        'help_btn': "💡 Hướng dẫn",
        'tab_copy': " 📥 Copy Phần Mềm ",
        'tab_compare': " ⚖️ So Sánh Thư Mục ",
        'tab_find': " 🔎 Tìm File ",
        'src_folder': "Thư mục nguồn (Chứa phần mềm gốc):",
        'dst_folder': "Thư mục đích (Nơi lưu trữ mới):",
        'software_list': "Danh sách phần mềm (Phân cách bằng dấu phẩy):",
        'btn_browse': "Duyệt...",
        'btn_clear': "🗑 Xóa",
        'btn_file': "📂 File",
        'btn_execute_copy': "🚀 THỰC HIỆN COPY & GIẢI NÉN",
        'comp_folder1': "Thư mục thứ nhất (Thường là USB):",
        'comp_folder2': "Thư mục thứ hai (Thư mục đối chứng):",
        'btn_start_compare': "🔍 Bắt đầu so sánh",
        'btn_clear_result': "🗑 Xóa kết quả",
        'find_root': "Thư mục gốc để tìm kiếm:",
        'find_pattern': "Tên file hoặc mẫu tìm kiếm (VD: setup*, *.exe):",
        'btn_find_file': "🔍 Tìm file",
        'result_matched': "KHỚP (OK)",
        'result_mismatched': "KHÔNG KHỚP (NG)",
        'msg_success': "Thành công",
        'msg_error': "Lỗi",
        'msg_no_list': "Vui lòng nhập danh sách phần mềm.",
        'msg_invalid_folder': "Vui lòng chọn thư mục hợp lệ.",
        'msg_not_found': "Không tìm thấy",
        'msg_copy_unzip': "Đã copy và giải nén",
        'compare_header': "So sánh thư mục:",
        'file_count': "Số lượng file",
        'total_size': "Tổng dung lượng",
        'file_types': "Chủng loại file (theo phần mở rộng)",
        'same_count': "Số lượng file GIỐNG NHAU.",
        'diff_count': "Số lượng file KHÁC NHAU.",
        'same_size': "Tổng dung lượng file GIỐNG NHAU.",
        'diff_size': "Tổng dung lượng file KHÁC NHAU.",
        'same_ext': "Chủng loại file GIỐNG NHAU.",
        'diff_ext': "Chủng loại file KHÁC NHAU.",
        'only_in_1': "Các file chỉ có ở thư mục 1",
        'only_in_2': "Các file chỉ có ở thư mục 2",
        'same_names': "Tên file ở hai thư mục GIỐNG NHAU.",
        'help_title': "HƯỚNG DẪN SỬ DỤNG",
        'help_v_copy': "1. 📥 COPY PHẦN MỀM: Tự động tìm kiếm, copy và giải nén phần mềm.",
        'help_v_compare': "2. ⚖️ SO SÁNH THƯ MỤC: Kiểm tra đồng nhất giữa 2 thư mục.",
        'help_v_find': "3. 🔎 TÌM FILE: Tìm đường dẫn file nhanh chóng.",
        'btn_got_it': "Đã hiểu"
    },
    'zh': {
        'app_title': "软件管理工具 - 裴德荣",
        'header': "软件管理系统",
        'help_btn': "💡 使用说明",
        'tab_copy': " 📥 软件复制 ",
        'tab_compare': " ⚖️ 文件夹对比 ",
        'tab_find': " 🔎 文件查找 ",
        'src_folder': "源文件夹 (包含原始软件):",
        'dst_folder': "目标文件夹 (新存储位置):",
        'software_list': "软件列表 (用逗号分隔):",
        'btn_browse': "浏览...",
        'btn_clear': "🗑 清除",
        'btn_file': "📂 文件",
        'btn_execute_copy': "🚀 执行复制与解压",
        'comp_folder1': "第一个文件夹 (通常是 USB):",
        'comp_folder2': "第二个文件夹 (参考文件夹):",
        'btn_start_compare': "🔍 开始对比",
        'btn_clear_result': "🗑 清除结果",
        'find_root': "查找根目录:",
        'find_pattern': "文件名或模式 (例如: setup*, *.exe):",
        'btn_find_file': "🔍 查找文件",
        'result_matched': "匹配 (OK)",
        'result_mismatched': "不匹配 (NG)",
        'msg_success': "成功",
        'msg_error': "错误",
        'msg_no_list': "请输入软件列表。",
        'msg_invalid_folder': "请选择有效的文件夹。",
        'msg_not_found': "未找到",
        'msg_copy_unzip': "已复制并解压",
        'compare_header': "文件夹对比:",
        'file_count': "文件数量",
        'total_size': "总大小",
        'file_types': "文件类型 (按扩展名)",
        'same_count': "文件数量相同。",
        'diff_count': "文件数量不同。",
        'same_size': "总大小相同。",
        'diff_size': "总大小不同。",
        'same_ext': "文件类型相同。",
        'diff_ext': "文件类型不同。",
        'only_in_1': "仅在第一个文件夹中的文件",
        'only_in_2': "仅在第二个文件夹中的文件",
        'same_names': "两个文件夹中的文件名相同。",
        'help_title': "使用说明",
        'help_v_copy': "1. 📥 软件复制: 自动搜索、复制并解压软件。",
        'help_v_compare': "2. ⚖️ 文件夹对比: 检查两个文件夹之间的一致性。",
        'help_v_find': "3. 🔎 文件查找: 快速查找文件路径。",
        'btn_got_it': "知道了"
    },
    'en': {
        'app_title': "Software Management Tool - Bui Duc Vinh",
        'header': "SOFTWARE MANAGEMENT",
        'help_btn': "💡 User Guide",
        'tab_copy': " 📥 Copy Software ",
        'tab_compare': " ⚖️ Folder Comparison ",
        'tab_find': " 🔎 Find File ",
        'src_folder': "Source Folder (Original Software):",
        'dst_folder': "Destination Folder (New Storage):",
        'software_list': "Software List (Comma separated):",
        'btn_browse': "Browse...",
        'btn_clear': "🗑 Clear",
        'btn_file': "📂 File",
        'btn_execute_copy': "🚀 EXECUTE COPY & UNZIP",
        'comp_folder1': "First Folder (Usually USB):",
        'comp_folder2': "Second Folder (Reference Folder):",
        'btn_start_compare': "🔍 Start Comparison",
        'btn_clear_result': "🗑 Clear Result",
        'find_root': "Root Search Folder:",
        'find_pattern': "Filename or Pattern (e.g., setup*, *.exe):",
        'btn_find_file': "🔍 Find File",
        'result_matched': "MATCHED (OK)",
        'result_mismatched': "MISMATCHED (NG)",
        'msg_success': "Success",
        'msg_error': "Error",
        'msg_no_list': "Please enter the software list.",
        'msg_invalid_folder': "Please select valid folders.",
        'msg_not_found': "Not found",
        'msg_copy_unzip': "Copied and unzipped",
        'compare_header': "Folder Comparison:",
        'file_count': "File count",
        'total_size': "Total size",
        'file_types': "File types (by extension)",
        'same_count': "File counts are IDENTICAL.",
        'diff_count': "File counts are DIFFERENT.",
        'same_size': "Total sizes are IDENTICAL.",
        'diff_size': "Total sizes are DIFFERENT.",
        'same_ext': "File types are IDENTICAL.",
        'diff_ext': "File types are DIFFERENT.",
        'only_in_1': "Files only in folder 1",
        'only_in_2': "Files only in folder 2",
        'same_names': "Filenames are IDENTICAL in both folders.",
        'help_title': "User Guide",
        'help_v_copy': "1. 📥 Copy Software: Auto search, copy, and unzip software.",
        'help_v_compare': "2. ⚖️ Folder Comparison: Check consistency between 2 folders.",
        'help_v_find': "3. 🔎 Find File: Quickly find file paths.",
        'btn_got_it': "Got it"
    },
    'ja': {
        'app_title': "ソフトウェア管理ツール - Bui Duc Vinh",
        'header': "ソフトウェア管理",
        'help_btn': "💡 ガイド",
        'tab_copy': " 📥 ソフトコピー ",
        'tab_compare': " ⚖️ フォルダ比較 ",
        'tab_find': " 🔎 ファイル検索 ",
        'src_folder': "ソースフォルダ (オリジナルソフト):",
        'dst_folder': "ターゲットフォルダ (新規保存先):",
        'software_list': "ソフトウェアリスト (カンマ区切り):",
        'btn_browse': "参照...",
        'btn_clear': "🗑 クリア",
        'btn_file': "📂 ファイル",
        'btn_execute_copy': "🚀 コピー＆解凍を実行",
        'comp_folder1': "第1フォルダ (通常は USB):",
        'comp_folder2': "第2フォルダ (リファレンス):",
        'btn_start_compare': "🔍 比較開始",
        'btn_clear_result': "🗑 結果クリア",
        'find_root': "検索ルートフォルダ:",
        'find_pattern': "ファイル名またはパターン (例: setup*, *.exe):",
        'btn_find_file': "🔍 ファイル検索",
        'result_matched': "一致 (OK)",
        'result_mismatched': "不一致 (NG)",
        'msg_success': "成功",
        'msg_error': "エラー",
        'msg_no_list': "ソフトウェアリストを入力してください。",
        'msg_invalid_folder': "有効なフォルダを選択してください。",
        'msg_not_found': "見つかりません",
        'msg_copy_unzip': "コピーと解凍が完了しました",
        'compare_header': "フォルダ比較:",
        'file_count': "ファイル数",
        'total_size': "総容量",
        'file_types': "ファイル形式 (拡張子別)",
        'same_count': "ファイル数は一致しています。",
        'diff_count': "ファイル数が異なっています。",
        'same_size': "総容量は一致しています。",
        'diff_size': "総容量が異なっています。",
        'same_ext': "ファイル形式は一致しています。",
        'diff_ext': "ファイル形式が異なっています。",
        'only_in_1': "フォルダ1のみに存在するファイル",
        'only_in_2': "フォルダ2のみに存在するファイル",
        'same_names': "両方のフォルダのファイル名は一致しています。",
        'help_title': "ユーザーガイド",
        'help_v_copy': "1. 📥 ソフトコピー: 自動検索、コピー、解凍を行います。",
        'help_v_compare': "2. ⚖️ フォルダ比较: 2つのフォルダの一貫性を確認します。",
        'help_v_find': "3. 🔎 ファイル検索: ファイルパスを素早く検索します。",
        'btn_got_it': "了解"
    }
}

CURRENT_LANG = 'vi'

def _t(key):
    return TRANSLATIONS.get(CURRENT_LANG, TRANSLATIONS['vi']).get(key, key)

def is_usb_drive(path):
    """Nhận diện đường dẫn là USB (ổ rời) dựa trên ký tự ổ đĩa và loại ổ."""
    if not path:
        return False
    drive = os.path.splitdrive(os.path.abspath(path))[0]
    if not drive:
        return False
    # Kiểm tra loại ổ đĩa bằng Windows API
    try:
        drive_type = ctypes.windll.kernel32.GetDriveTypeW(drive + '\\')
        # DRIVE_REMOVABLE = 2
        return drive_type == 2
    except Exception:
        return False

def get_folder_info(folder_path, ignore_system_files=True):
    file_count = 0
    ext_counter = Counter()
    total_size = 0
    rel_files = set()
    ignore_files = {
        'System Volume Information/IndexerVolumeGuid',
        'System Volume Information/WPSettings.dat'
    }
    for root, _, files in os.walk(folder_path):
        for file in files:
            file_path = os.path.join(root, file)
            rel_path = os.path.relpath(file_path, folder_path)
            rel_path_norm = rel_path.replace('\\', '/').replace('\\', '/')
            if ignore_system_files and rel_path_norm in ignore_files:
                continue  # Bỏ qua file hệ thống
            file_count += 1
            ext = os.path.splitext(file)[1].lower()
            ext_counter[ext] += 1
            try:
                total_size += os.path.getsize(file_path)
            except Exception as e:
                pass  # Bỏ qua lỗi lấy dung lượng file
            rel_files.add(rel_path_norm)
    return file_count, ext_counter, total_size, rel_files

def compare_folders(folder1, folder2, ignore_system_files=True):
    count1, ext1, size1, files1 = get_folder_info(folder1, ignore_system_files)
    count2, ext2, size2, files2 = get_folder_info(folder2, ignore_system_files)
    result = []
    result.append(f"{_t('compare_header')}\n- {folder1}\n- {folder2}\n")
    result.append(f"{_t('file_count')}: {count1} vs {count2}")
    result.append(f"{_t('total_size')} (bytes): {size1} vs {size2}")
    result.append(f"\n{_t('file_types')}:")
    all_exts = set(ext1.keys()).union(ext2.keys())
    for ext in sorted(all_exts):
        result.append(f"  {ext or '[N/A]'}: {ext1.get(ext, 0)} vs {ext2.get(ext, 0)}")
    # Đánh giá sự khác biệt
    if count1 != count2:
        result.append(f"\n=> {_t('diff_count')}")
    else:
        result.append(f"\n=> {_t('same_count')}")
    if size1 != size2:
        result.append(f"=> {_t('diff_size')}")
    else:
        result.append(f"=> {_t('same_size')}")
    if ext1 != ext2:
        result.append(f"=> {_t('diff_ext')}")
    else:
        result.append(f"=> {_t('same_ext')}")
    # So sánh tên file
    only_in_1 = sorted(files1 - files2)
    only_in_2 = sorted(files2 - files1)
    if only_in_1:
        result.append(f"\n{_t('only_in_1')} ({len(only_in_1)}):")
        for f in only_in_1:
            result.append(f"  {f}")
    if only_in_2:
        result.append(f"\n{_t('only_in_2')} ({len(only_in_2)}):")
        for f in only_in_2:
            result.append(f"  {f}")
    if not only_in_1 and not only_in_2:
        result.append(f"\n=> {_t('same_names')}")
    return '\n'.join(result)

def select_folder(entry):
    folder = filedialog.askdirectory()
    if folder:
        entry.delete(0, tk.END)
        entry.insert(0, folder)

def show_custom_result(ok=True):
    popup = tk.Toplevel()
    popup.title("Result")
    popup.geometry("300x200")
    popup.resizable(False, False)
    popup.configure(bg="white")
    
    # Center the popup
    popup.update_idletasks()
    width = popup.winfo_width()
    height = popup.winfo_height()
    x = (popup.winfo_screenwidth() // 2) - (width // 2)
    y = (popup.winfo_screenheight() // 2) - (height // 2)
    popup.geometry(f'{width}x{height}+{x}+{y}')

    main_frame = ttk.Frame(popup, padding=20, style="Card.TFrame")
    main_frame.pack(expand=True, fill='both')

    icon_label = tk.Label(
        main_frame,
        text="✅" if ok else "❌",
        font=("Segoe UI", 48),
        bg="white",
        fg="#2ecc71" if ok else "#e74c3c"
    )
    icon_label.pack()

    text_label = tk.Label(
        main_frame,
        text=_t('result_matched') if ok else _t('result_mismatched'),
        font=("Segoe UI", 16, "bold"),
        bg="white",
        fg="#2ecc71" if ok else "#e74c3c"
    )
    text_label.pack(pady=(0, 10))

    btn = ttk.Button(main_frame, text=_t('btn_got_it'), command=popup.destroy)
    btn.pack(pady=5)


def run_compare(entry1, entry2, result_box):
    folder1 = entry1.get().strip()
    folder2 = entry2.get().strip()
    if not os.path.isdir(folder1) or not os.path.isdir(folder2):
        messagebox.showerror(_t('msg_error'), _t('msg_invalid_folder'))
        return
    # Xác định loại thiết bị
    is_usb1 = is_usb_drive(folder1)
    is_usb2 = is_usb_drive(folder2)
    ignore_system_files = not (is_usb1 and is_usb2)
    result = compare_folders(folder1, folder2, ignore_system_files)
    result_box.config(state='normal')
    result_box.delete(1.0, tk.END)
    result_box.insert(tk.END, result)
    result_box.config(state='disabled')

    # Kiểm tra 4 điều kiện
    count1, ext1, size1, files1 = get_folder_info(folder1, ignore_system_files)
    count2, ext2, size2, files2 = get_folder_info(folder2, ignore_system_files)
    all_ok = (
        count1 == count2 and
        size1 == size2 and
        ext1 == ext2 and
        files1 == files2
    )
    if all_ok:
        show_custom_result(ok=True)
    else:
        show_custom_result(ok=False)

def find_and_copy_software(source_folder, target_folder, software_list):
    results = []
    for software in software_list:
        software = software.strip()
        if not software:
            continue
            
        # Xử lý trường hợp đặc biệt ES_SKIP.ON hoặc SKIP
        if software.strip().upper() in ["ES_SKIP.ON", "SKIP"]:
            found = False
            for root, _, files in os.walk(source_folder):
                if "ES_SKIP.ON" in files:
                    source_file = os.path.join(root, "ES_SKIP.ON")
                    target_file = os.path.join(target_folder, "ES_SKIP.ON")
                    shutil.copy2(source_file, target_file)
                    results.append(f"Copied: ES_SKIP.ON")
                    found = True
                    break
            if not found:
                results.append(f"{_t('msg_not_found')}: ES_SKIP.ON")
            continue

        # Thêm .zip nếu chưa có
        if not software.endswith('.zip'):
            software = software + '.zip'
            
        # Tìm file phù hợp
        found = False
        for root, _, files in os.walk(source_folder):
            for file in files:
                if file.endswith('.zip'):
                    # Bỏ đuôi .zip để so sánh
                    file_name = file[:-4]
                    pattern_name = software[:-4]
                    
                    # Chuyển đổi pattern thành regex
                    pattern_regex = pattern_name.replace('.', r'\.')  # Escape dấu chấm
                    pattern_regex = pattern_regex.replace('*', '.*')  # Chuyển * thành .*

                    pattern_regex = f".*{pattern_regex}.*"  # Thêm .* ở đầu và cuối
                    
                    # So sánh sử dụng regex
                    if re.match(pattern_regex, file_name, re.IGNORECASE):
                        source_file = os.path.join(root, file)
                        target_file = os.path.join(target_folder, file)
                        
                        # Copy file
                        shutil.copy2(source_file, target_file)
                        
                        # Giải nén và chỉ giữ lại file trong cùng
                        try:
                            with zipfile.ZipFile(target_file, 'r') as zip_ref:
                                # Lấy danh sách file trong zip
                                file_list = zip_ref.namelist()
                                
                                # Tìm tất cả các file (không phải thư mục)
                                all_files = [f for f in file_list if not f.endswith('/')]
                                
                                if all_files:
                                    # Tìm file trong cùng (file không có dấu / trong tên)
                                    inner_files = [f for f in all_files if '/' not in f]
                                    
                                    if not inner_files:
                                        # Nếu không có file trong cùng, tìm file trong thư mục con
                                        # Lấy tên file cuối cùng từ đường dẫn
                                        inner_files = [f.split('/')[-1] for f in all_files]
                                    
                                    # Giải nén từng file vào thư mục đích
                                    for inner_file in inner_files:
                                        # Lấy tên file gốc từ zip
                                        original_path = next((f for f in all_files if f.endswith('/' + inner_file) or f == inner_file), None)
                                        if original_path:
                                            # Đọc nội dung file
                                            with zip_ref.open(original_path) as source, open(os.path.join(target_folder, inner_file), 'wb') as target:
                                                shutil.copyfileobj(source, target)
                                    
                                    results.append(f"{_t('msg_copy_unzip')}: {file} ({', '.join(inner_files)})")
                                else:
                                    results.append(f"No files in zip: {file}")
                                    
                            # Xóa file zip sau khi giải nén
                            os.remove(target_file)
                        except Exception as e:
                            results.append(f"Error unzipping {file}: {str(e)}")
                            
                        found = True
                        break
            if found:
                break
                
        if not found:
            results.append(f"{_t('msg_not_found')}: {software}")
            
    return results

def show_help():
    help_text = """HƯỚNG DẪN SỬ DỤNG - PHIÊN BẢN CẢI TIẾN
-----------------------------------------
Phần mềm hỗ trợ quản lý bộ cài phần mềm, so sánh dữ liệu và tìm kiếm file nhanh chóng.

1. 📥 COPY PHẦN MỀM:
   • Nguồn: Thư mục chứa các file .zip phần mềm.
   • Đích: Thư mục bạn muốn giải nén phần mềm vào.
   • Danh sách: Nhập tên phần mềm (phân cách bởi dấu phẩy) hoặc chọn từ file .txt.
   • Tính năng: Tự động tìm kiếm, copy và giải nén file vào thư mục đích.

2. ⚖️ SO SÁNH THƯ MỤC:
   • Kiểm tra sự đồng nhất giữa 2 thư mục (Ví dụ: USB và Master).
   • Kết quả bao gồm: Số lượng file, dung lượng, chủng loại và danh sách file khác biệt.
   • Tự động loại bỏ file hệ thống (IndexerVolumeGuid, WPSettings.dat).

3. 🔎 TÌM FILE:
   • Tìm kiếm file trong thư mục gốc dựa trên từ khóa hoặc mẫu (wildcards like *).
   • Hiển thị đường dẫn chi tiết và thư mục chứa file.

Mọi góp ý vui lòng liên hệ bộ phận phát triển. Chúc bạn làm việc hiệu quả!
"""
    
    help_window = tk.Toplevel()
    help_window.title("Hướng dẫn sử dụng")
    help_window.geometry("700x550")
    help_window.configure(bg="#f5f6fa")
    
    # Center help
    help_window.update_idletasks()
    x = (help_window.winfo_screenwidth() // 2) - (350)
    y = (help_window.winfo_screenheight() // 2) - (275)
    help_window.geometry(f'+{x}+{y}')

    frame = ttk.Frame(help_window, padding=20)
    frame.pack(fill='both', expand=True)

    ttk.Label(frame, text=_t('help_title'), font=("Segoe UI", 16, "bold"), foreground="#3498db").pack(pady=(0, 10))
    
    help_v_text = f"{_t('help_v_copy')}\n\n{_t('help_v_compare')}\n\n{_t('help_v_find')}"
    
    help_text_widget = scrolledtext.ScrolledText(
        frame, 
        wrap=tk.WORD, 
        font=("Segoe UI", 11), 
        bg="white", 
        relief="flat", 
        padx=10, 
        pady=10
    )
    help_text_widget.pack(fill=tk.BOTH, expand=True)
    help_text_widget.insert(tk.END, help_v_text)
    help_text_widget.config(state='disabled')
    
    ttk.Button(frame, text=_t('btn_got_it'), command=help_window.destroy).pack(pady=10)


def find_files_by_name(root_folder, pattern):
    """Tìm tất cả các file khớp pattern trong root_folder và trả về danh sách (đường dẫn đầy đủ, thư mục chứa)"""
    matches = []
    # Chuyển pattern thành regex
    pattern_regex = re.escape(pattern).replace(r'\*', '.*')
    for folder, _, files in os.walk(root_folder):
        for file in files:
            if re.match(pattern_regex, file, re.IGNORECASE):
                full_path = os.path.join(folder, file)
                matches.append((full_path, folder))
    return matches

def main():
    root = tk.Tk()
    title_ver = CURRENT_VERSION if CURRENT_VERSION != "UNKNOWN" else "1.5"
    root.title(f"{_t('app_title')} - v{title_ver}")
    root.geometry("1000x850")
    root.configure(bg="#f5f6fa")

    # --- Setup Styles ---
    style = ttk.Style()
    try:
        style.theme_use('clam')
    except:
        pass

    BG_COLOR = "#f5f6fa"
    CARD_COLOR = "#ffffff"
    PRIMARY_COLOR = "#3498db"
    SECONDARY_COLOR = "#2ecc71"
    TEXT_COLOR = "#2f3640"

    style.configure("TNotebook", background=BG_COLOR, borderwidth=0)
    style.configure("TNotebook.Tab", padding=[20, 10], font=("Segoe UI", 10), background="#dcdde1")
    style.map("TNotebook.Tab", background=[("selected", PRIMARY_COLOR), ("active", "#bdc3c7")], foreground=[("selected", "white")])
    style.configure("Main.TFrame", background=BG_COLOR)
    style.configure("Card.TFrame", background=CARD_COLOR, relief="flat")
    style.configure("TLabel", background=BG_COLOR, foreground=TEXT_COLOR, font=("Segoe UI", 10))
    style.configure("Header.TLabel", background=BG_COLOR, foreground=PRIMARY_COLOR, font=("Segoe UI", 16, "bold"))
    style.configure("Card.TLabel", background=CARD_COLOR, foreground=TEXT_COLOR, font=("Segoe UI", 10, "bold"))
    style.configure("TButton", padding=8, font=("Segoe UI", 10, "bold"))
    style.configure("Action.TButton", background=PRIMARY_COLOR, foreground="white")
    style.map("Action.TButton", background=[("active", "#2980b9")])
    style.configure("Success.TButton", background=SECONDARY_COLOR, foreground="white")
    style.map("Success.TButton", background=[("active", "#27ae60")])
    style.configure("TEntry", padding=5)

    # --- Header ---
    header_frame = tk.Frame(root, bg=BG_COLOR)
    header_frame.pack(fill='x', padx=20, pady=10)
    
    title_label = ttk.Label(header_frame, text=_t('header'), style="Header.TLabel")
    title_label.pack(side='left')
    
    # Language Switcher
    lang_frame = tk.Frame(header_frame, bg=BG_COLOR)
    lang_frame.pack(side='right', padx=10)
    
    tk.Label(lang_frame, text="Language:", bg=BG_COLOR, font=("Segoe UI", 9)).pack(side='left')
    lang_var = tk.StringVar(value=CURRENT_LANG)
    lang_combo = ttk.Combobox(lang_frame, textvariable=lang_var, values=['vi', 'zh', 'en', 'ja'], width=5, state='readonly')
    lang_combo.pack(side='left', padx=5)

    def change_lang(event):
        global CURRENT_LANG
        CURRENT_LANG = lang_var.get()
        root.destroy()
        main()
    
    lang_combo.bind("<<ComboboxSelected>>", change_lang)
    
    help_btn = ttk.Button(header_frame, text=_t('help_btn'), command=show_help)
    help_btn.pack(side='right')

    # --- Main Content (Notebook) ---
    notebook = ttk.Notebook(root)
    notebook.pack(fill='both', expand=True, padx=20, pady=(0, 20))

    # --- Tab 1: Copy phần mềm ---
    copy_tab = ttk.Frame(notebook, style="Main.TFrame")
    notebook.add(copy_tab, text=_t('tab_copy'))

    copy_container = ttk.Frame(copy_tab, padding=20, style="Main.TFrame")
    copy_container.pack(fill='both', expand=True)

    ttk.Label(copy_container, text=_t('src_folder'), style="Card.TLabel").pack(anchor='w', pady=(0, 5))
    src_frame = ttk.Frame(copy_container, style="Main.TFrame")
    src_frame.pack(fill='x', pady=(0, 15))
    source_entry = ttk.Entry(src_frame)
    source_entry.pack(side='left', fill='x', expand=True, ipady=3)
    ttk.Button(src_frame, text=_t('btn_browse'), command=lambda: select_folder(source_entry)).pack(side='left', padx=(5, 0))

    ttk.Label(copy_container, text=_t('dst_folder'), style="Card.TLabel").pack(anchor='w', pady=(0, 5))
    dst_frame = ttk.Frame(copy_container, style="Main.TFrame")
    dst_frame.pack(fill='x', pady=(0, 15))
    target_entry = ttk.Entry(dst_frame)
    target_entry.pack(side='left', fill='x', expand=True, ipady=3)
    ttk.Button(dst_frame, text=_t('btn_browse'), command=lambda: select_folder(target_entry)).pack(side='left', padx=(5, 0))

    ttk.Label(copy_container, text=_t('software_list'), style="Card.TLabel").pack(anchor='w', pady=(0, 5))
    list_frame = ttk.Frame(copy_container, style="Main.TFrame")
    list_frame.pack(fill='both', expand=True)
    software_text = scrolledtext.ScrolledText(list_frame, height=8, font=("Consolas", 11), relief="flat", bd=1)
    software_text.pack(side='left', fill='both', expand=True)
    side_tools = ttk.Frame(list_frame, style="Main.TFrame")
    side_tools.pack(side='left', padx=(10, 0), fill='y')
    ttk.Button(side_tools, text=_t('btn_clear'), command=lambda: software_text.delete('1.0', tk.END)).pack(fill='x', pady=(0, 5))
    
    def upload_software_file():
        file_path = filedialog.askopenfilename(title="Select file", filetypes=[("Text files", "*.txt"), ("All files", "*.*")])
        if file_path:
            try:
                with open(file_path, 'r', encoding='utf-8') as f:
                    lines = [line.strip() for line in f.readlines() if line.strip()]
                    software_text.delete('1.0', tk.END)
                    software_text.insert(tk.END, ', '.join(lines))
                messagebox.showinfo(_t('msg_success'), "List loaded.")
            except Exception as e:
                messagebox.showerror(_t('msg_error'), str(e))
                
    ttk.Button(side_tools, text=_t('btn_file'), command=upload_software_file).pack(fill='x')

    def execute_copy():
        source = source_entry.get().strip()
        target = target_entry.get().strip()
        software_list = [s.strip() for s in software_text.get('1.0', tk.END).strip().split(',') if s.strip()]
        if not os.path.isdir(source) or not os.path.isdir(target):
            messagebox.showerror(_t('msg_error'), _t('msg_invalid_folder'))
            return
        if not software_list:
            messagebox.showerror(_t('msg_error'), _t('msg_no_list'))
            return
        results = find_and_copy_software(source, target, software_list)
        messagebox.showinfo(_t('msg_success'), "\n".join(results))

    ttk.Button(copy_container, text=_t('btn_execute_copy'), style="Success.TButton", command=execute_copy).pack(pady=20, ipady=5)

    # --- Tab 2: So sánh thư mục ---
    compare_tab = ttk.Frame(notebook, style="Main.TFrame")
    notebook.add(compare_tab, text=_t('tab_compare'))
    comp_container = ttk.Frame(compare_tab, padding=20, style="Main.TFrame")
    comp_container.pack(fill='both', expand=True)
    ttk.Label(comp_container, text=_t('comp_folder1'), style="Card.TLabel").pack(anchor='w', pady=(0, 5))
    f1_frame = ttk.Frame(comp_container, style="Main.TFrame")
    f1_frame.pack(fill='x', pady=(0, 15))
    entry1 = ttk.Entry(f1_frame)
    entry1.pack(side='left', fill='x', expand=True, ipady=3)
    ttk.Button(f1_frame, text=_t('btn_browse'), command=lambda: select_folder(entry1)).pack(side='left', padx=(5, 0))
    ttk.Label(comp_container, text=_t('comp_folder2'), style="Card.TLabel").pack(anchor='w', pady=(0, 5))
    f2_frame = ttk.Frame(comp_container, style="Main.TFrame")
    f2_frame.pack(fill='x', pady=(0, 15))
    entry2 = ttk.Entry(f2_frame)
    entry2.pack(side='left', fill='x', expand=True, ipady=3)
    ttk.Button(f2_frame, text=_t('btn_browse'), command=lambda: select_folder(entry2)).pack(side='left', padx=(5, 0))
    actions_frame = ttk.Frame(comp_container, style="Main.TFrame")
    actions_frame.pack(pady=10)
    ttk.Button(actions_frame, text=_t('btn_start_compare'), style="Action.TButton", command=lambda: run_compare(entry1, entry2, result_box)).pack(side='left', padx=5, ipady=3)
    ttk.Button(actions_frame, text=_t('btn_clear_result'), command=lambda: (result_box.config(state='normal'), result_box.delete(1.0, tk.END), result_box.config(state='disabled'))).pack(side='left', padx=5, ipady=3)
    result_box = scrolledtext.ScrolledText(comp_container, font=('Consolas', 10), relief="flat", bd=1)
    result_box.pack(fill='both', expand=True, pady=10)
    result_box.config(state='disabled')

    # --- Tab 3: Tìm tên file ---
    find_tab = ttk.Frame(notebook, style="Main.TFrame")
    notebook.add(find_tab, text=_t('tab_find'))
    find_container = ttk.Frame(find_tab, padding=20, style="Main.TFrame")
    find_container.pack(fill='both', expand=True)
    ttk.Label(find_container, text=_t('find_root'), style="Card.TLabel").pack(anchor='w', pady=(0, 5))
    ff_frame = ttk.Frame(find_container, style="Main.TFrame")
    ff_frame.pack(fill='x', pady=(0, 15))
    find_folder_entry = ttk.Entry(ff_frame)
    find_folder_entry.pack(side='left', fill='x', expand=True, ipady=3)
    ttk.Button(ff_frame, text=_t('btn_browse'), command=lambda: select_folder(find_folder_entry)).pack(side='left', padx=(5, 0))
    ttk.Label(find_container, text=_t('find_pattern'), style="Card.TLabel").pack(anchor='w', pady=(0, 5))
    fp_frame = ttk.Frame(find_container, style="Main.TFrame")
    fp_frame.pack(fill='x', pady=(0, 10))
    find_pattern_entry = ttk.Entry(fp_frame)
    find_pattern_entry.pack(side='left', fill='x', expand=True, ipady=3)
    
    def do_find_files():
        folder = find_folder_entry.get().strip()
        pattern = find_pattern_entry.get().strip()
        if not os.path.isdir(folder):
            messagebox.showerror(_t('msg_error'), _t('msg_invalid_folder'))
            return
        if not pattern:
            messagebox.showerror(_t('msg_error'), "Enter filename.")
            return
        results = find_files_by_name(folder, pattern)
        find_result_box.config(state='normal')
        find_result_box.delete(1.0, tk.END)
        if results:
            lines = [f"✅ {os.path.basename(f)}\n   Path: {f}" for f, d in results]
            find_result_box.insert(tk.END, '\n\n'.join(lines))
        else:
            find_result_box.insert(tk.END, "❌ No files found.")
        find_result_box.config(state='disabled')

    ttk.Button(fp_frame, text=_t('btn_find_file'), style="Action.TButton", command=do_find_files).pack(side='left', padx=(5, 0), ipady=3)
    ttk.Button(find_container, text=_t('btn_clear_result'), command=lambda: (find_result_box.config(state='normal'), find_result_box.delete(1.0, tk.END), find_result_box.config(state='disabled'))).pack(pady=(0, 10))
    find_result_box = scrolledtext.ScrolledText(find_container, font=('Consolas', 10), relief="flat", bd=1)
    find_result_box.pack(fill='both', expand=True)
    find_result_box.config(state='disabled')

    # Kiểm tra update sau 1 giây khởi động
    root.after(1000, check_app_update)

    root.mainloop()

if __name__ == "__main__":
    main()
