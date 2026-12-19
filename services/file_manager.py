import os
import shutil
import zipfile
from datetime import datetime

def extract_all_zip(zip_folder):
    """
    Giải nén tất cả các tệp zip trong một thư mục
    Trả về tuple (có zip không, đường dẫn tệp txt chứa danh sách folder)
    """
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
    
    if has_zip:
        old_folder = os.path.join(zip_folder, "OLD")
        os.makedirs(old_folder, exist_ok=True)
        
        for zip_file in zip_files:
            shutil.move(zip_file, old_folder)
        
        txt_file_path = os.path.join(zip_folder, 'ten_folder_soft_da_giai_nen.txt')
        with open(txt_file_path, 'w', encoding='utf-8') as txt_file:
            for folder in extracted_folders:
                txt_file.write(f"{folder}\n")
        
        return True, txt_file_path
    
    return False, None


def find_matching_folders(search_term, root_folder):
    """Tìm các thư mục khớp với từ khóa"""
    matching_folders = []
    found_folders = set()
    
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
            if dir_name.lower().endswith('.zip'):
                continue
            if search_pattern.lower() in dir_name.lower():
                if dir_name not in found_folders:
                    matching_folders.append(dir_name)
                    found_folders.add(dir_name)
    
    return matching_folders


def copy_folders_to_usbs(root_folder, folder_list, usb_drives):
    """
    Copy danh sách folder từ root vào các ổ USB
    Trả về (tổng file đã copy, đường dẫn file log)
    """
    log_dir = r"D:\Log_USB"
    os.makedirs(log_dir, exist_ok=True)
    log_filename = f"log_{datetime.now().strftime('%Y%m%d')}.txt"
    log_file = os.path.join(log_dir, log_filename)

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

    return total_files_copied, log_file
