"""Safe ZIP extraction, package staging from (WARNING) SOFT, and fsync USB copying."""

from __future__ import annotations

import os
import re
import shutil
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from core.config import LOG_DIR
from core.logger import write_log

SKIP_TOKENS = {"SKIP", "ES_SKIP.ON", "ES_SKIP"}
IGNORED_SEARCH_DIRS = {"old"}
USB_LOG_FALLBACK_DIR = r"D:\Log_USB"


@dataclass
class StageResult:
    """Outcome of resolving and flattening software packages into a staging folder."""

    staging_dir: str
    matched_sources: Dict[str, str] = field(default_factory=dict)
    missing_items: List[str] = field(default_factory=list)
    staged_files: List[str] = field(default_factory=list)
    collision_warnings: List[str] = field(default_factory=list)

    @property
    def is_complete(self) -> bool:
        return not self.missing_items and bool(self.staged_files)


def parse_software_list_text(raw_text: str) -> List[str]:
    """Parse comma, semicolon, or newline-delimited software codes preserving order."""
    items: List[str] = []
    seen: set[str] = set()
    for token in re.split(r"[,;\r\n]+", str(raw_text or "")):
        clean = token.strip()
        if not clean:
            continue
        key = clean.lower()
        if key not in seen:
            seen.add(key)
            items.append(clean)
    return items


def read_software_list_file(file_path: str) -> List[str]:
    """Read software codes from a .txt file (UTF-8 with cp932/latin1 fallback)."""
    for enc in ("utf-8-sig", "utf-8", "cp932", "latin-1"):
        try:
            with open(file_path, "r", encoding=enc) as f:
                return parse_software_list_text(f.read())
        except UnicodeDecodeError:
            continue
    raise ValueError(f"Không đọc được file danh sách: {file_path}")


def _validate_zip_member_path(target_dir: str, member_name: str) -> str:
    """Prevent Zip-Slip directory traversal outside target_dir."""
    base_abs = os.path.abspath(target_dir)
    dest_abs = os.path.abspath(os.path.join(base_abs, member_name))
    if os.path.commonpath([base_abs, dest_abs]) != base_abs:
        raise ValueError(f"Phát hiện đường dẫn nguy hiểm trong file ZIP (Zip-Slip): {member_name}")
    return dest_abs


def safe_extract_zip(zip_path: str, target_dir: str) -> List[str]:
    """Extract a ZIP archive safely into target_dir enforcing commonpath check."""
    os.makedirs(target_dir, exist_ok=True)
    extracted: List[str] = []
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            norm_name = info.filename.replace("\\", "/")
            dest_path = _validate_zip_member_path(target_dir, norm_name)
            if info.is_dir() or norm_name.endswith("/"):
                os.makedirs(dest_path, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(dest_path), exist_ok=True)
            with zf.open(info, "r") as src, open(dest_path, "wb") as dst:
                shutil.copyfileobj(src, dst)
            extracted.append(dest_path)
    return extracted


def _extract_zip_flattened(zip_path: str, staging_dir: str) -> Tuple[List[str], List[str]]:
    """Extract firmware files from inside a ZIP directly into staging_dir root (no nested folder)."""
    os.makedirs(staging_dir, exist_ok=True)
    written: List[str] = []
    collisions: List[str] = []
    with zipfile.ZipFile(zip_path, "r") as zf:
        members = [i for i in zf.infolist() if not i.is_dir() and not i.filename.endswith("/")]
        top_level = [i for i in members if "/" not in i.filename.replace("\\", "/")]
        selected = top_level if top_level else members

        for info in selected:
            norm_name = info.filename.replace("\\", "/")
            _validate_zip_member_path(staging_dir, norm_name)
            leaf_name = os.path.basename(norm_name)
            if not leaf_name:
                continue
            dest_path = _validate_zip_member_path(staging_dir, leaf_name)
            if os.path.exists(dest_path):
                collisions.append(f"Trùng tên file '{leaf_name}' khi giải nén từ {os.path.basename(zip_path)}")
            with zf.open(info, "r") as src, open(dest_path, "wb") as dst:
                shutil.copyfileobj(src, dst)
            written.append(leaf_name)
    return written, collisions


def extract_all_zip(
    zip_folder: str,
    archive_subdir: str = "ZIP_GOC",
) -> Tuple[bool, Optional[str], List[str]]:
    """Extract all .zip files in zip_folder, keeping originals inside archive_subdir."""
    if not os.path.isdir(zip_folder):
        return False, None, []

    zip_files = [
        os.path.join(zip_folder, name)
        for name in sorted(os.listdir(zip_folder))
        if name.lower().endswith(".zip") and os.path.isfile(os.path.join(zip_folder, name))
    ]
    if not zip_files:
        return False, None, []

    extracted_folders: List[str] = []
    for zip_path in zip_files:
        folder_name = os.path.splitext(os.path.basename(zip_path))[0]
        target_folder = os.path.join(zip_folder, folder_name)
        with zipfile.ZipFile(zip_path, "r") as zf:
            has_root = any("/" in n.replace("\\", "/") for n in zf.namelist())
        if has_root:
            safe_extract_zip(zip_path, zip_folder)
            with zipfile.ZipFile(zip_path, "r") as zf:
                first_entry = zf.namelist()[0].replace("\\", "/")
                root_name = first_entry.split("/", 1)[0]
                extracted_folders.append(root_name or folder_name)
        else:
            safe_extract_zip(zip_path, target_folder)
            extracted_folders.append(folder_name)

    archive_dir = os.path.join(zip_folder, archive_subdir)
    os.makedirs(archive_dir, exist_ok=True)
    for zp in zip_files:
        dest = os.path.join(archive_dir, os.path.basename(zp))
        if os.path.exists(dest):
            os.remove(dest)
        shutil.move(zp, dest)

    txt_path = os.path.join(zip_folder, "ten_folder_soft_da_giai_nen.txt")
    with open(txt_path, "w", encoding="utf-8") as f:
        for folder in extracted_folders:
            f.write(f"{folder}\n")

    return True, txt_path, extracted_folders


def _build_term_regex(term: str) -> re.Pattern[str]:
    """Build case-insensitive regex matching optional leading 'S' and wildcards '*'."""
    clean = term.strip()
    if clean.lower().endswith(".zip"):
        clean = clean[:-4]
    # Legacy KDTVN convention: 'C4N_81BR.001.001' matches 'SC4N_81BR.001.001' and vice versa
    if len(clean) >= 12 and clean[0] in ("S", "s") and "*" not in clean[:2]:
        core = clean[1:]
    else:
        core = clean
    escaped = re.escape(core).replace(r"\*", ".*")
    return re.compile(rf".*{escaped}.*", re.IGNORECASE)


def _find_skip_file(source_root: str) -> Optional[str]:
    for root, dirs, files in os.walk(source_root):
        dirs[:] = [d for d in sorted(dirs) if d.lower() not in IGNORED_SEARCH_DIRS]
        for fname in files:
            if fname.upper() == "ES_SKIP.ON":
                return os.path.join(root, fname)
    return None


def _find_zip_match(source_root: str, pattern: re.Pattern[str]) -> Optional[str]:
    candidates: List[Tuple[str, float]] = []
    for root, dirs, files in os.walk(source_root):
        dirs[:] = [d for d in sorted(dirs) if d.lower() not in IGNORED_SEARCH_DIRS]
        for fname in sorted(files):
            if not fname.lower().endswith(".zip"):
                continue
            stem = fname[:-4]
            if pattern.fullmatch(stem):
                full = os.path.join(root, fname)
                try:
                    mtime = os.path.getmtime(full)
                except OSError:
                    mtime = 0.0
                candidates.append((full, mtime))
    if not candidates:
        return None
    # Prefer ZIP_GOC directory first, then newest mtime
    candidates.sort(key=lambda item: (0 if "zip_goc" in item[0].lower() else 1, -item[1]))
    return candidates[0][0]


def _find_folder_match(source_root: str, pattern: re.Pattern[str]) -> Optional[str]:
    candidates: List[Tuple[str, float]] = []
    for root, dirs, _ in os.walk(source_root):
        dirs[:] = [d for d in sorted(dirs) if d.lower() not in IGNORED_SEARCH_DIRS]
        for dname in dirs:
            if dname.lower().endswith(".zip") or dname.lower() in {"zip_goc", "da_giai_nen"}:
                continue
            if pattern.fullmatch(dname):
                full = os.path.join(root, dname)
                try:
                    mtime = os.path.getmtime(full)
                except OSError:
                    mtime = 0.0
                candidates.append((full, mtime))
    if not candidates:
        return None
    candidates.sort(key=lambda item: -item[1])
    return candidates[0][0]


def resolve_and_stage_packages(
    source_root: str,
    software_list: List[str],
    staging_dir: str,
    *,
    prefer_zip: bool = True,
    require_zip: bool = False,
) -> StageResult:
    """Resolve software codes recursively in source_root and stage flattened files into staging_dir."""
    if not os.path.isdir(source_root):
        raise FileNotFoundError(f"Không tìm thấy thư mục nguồn: {source_root}")

    if os.path.isdir(staging_dir):
        shutil.rmtree(staging_dir, ignore_errors=True)
    os.makedirs(staging_dir, exist_ok=True)

    result = StageResult(staging_dir=staging_dir)

    for raw_term in software_list:
        term = raw_term.strip()
        if not term:
            continue

        if term.upper() in SKIP_TOKENS:
            skip_path = _find_skip_file(source_root)
            if not skip_path:
                result.missing_items.append(term)
                continue
            dest = os.path.join(staging_dir, "ES_SKIP.ON")
            if os.path.exists(dest):
                result.collision_warnings.append("Trùng file ES_SKIP.ON")
            shutil.copy2(skip_path, dest)
            result.matched_sources[term] = skip_path
            result.staged_files.append("ES_SKIP.ON")
            continue

        pattern = _build_term_regex(term)
        zip_hit = _find_zip_match(source_root, pattern) if (prefer_zip or require_zip) else None

        if zip_hit:
            written, collisions = _extract_zip_flattened(zip_hit, staging_dir)
            result.matched_sources[term] = zip_hit
            result.staged_files.extend(written)
            result.collision_warnings.extend(collisions)
            continue

        if require_zip:
            result.missing_items.append(f"{term} (không thấy file .zip gốc)")
            continue

        folder_hit = _find_folder_match(source_root, pattern)
        if not folder_hit:
            zip_fallback = _find_zip_match(source_root, pattern)
            if zip_fallback:
                written, collisions = _extract_zip_flattened(zip_fallback, staging_dir)
                result.matched_sources[term] = zip_fallback
                result.staged_files.extend(written)
                result.collision_warnings.extend(collisions)
                continue
            result.missing_items.append(term)
            continue

        copied_any = False
        for root, _, files in os.walk(folder_hit):
            for fname in sorted(files):
                src = os.path.join(root, fname)
                dst = os.path.join(staging_dir, fname)
                if os.path.exists(dst):
                    result.collision_warnings.append(f"Trùng tên file '{fname}' từ thư mục {os.path.basename(folder_hit)}")
                shutil.copy2(src, dst)
                result.staged_files.append(fname)
                copied_any = True
        if copied_any:
            result.matched_sources[term] = folder_hit
        else:
            result.missing_items.append(term)

    return result


def copy_file_with_fsync(src: str, dst: str, chunk_size: int = 1024 * 1024) -> int:
    """Copy a file while flushing buffers to hardware flash storage via os.fsync."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    total = 0
    with open(src, "rb") as fsrc, open(dst, "wb") as fdst:
        while True:
            buf = fsrc.read(chunk_size)
            if not buf:
                break
            fdst.write(buf)
            total += len(buf)
        fdst.flush()
        os.fsync(fdst.fileno())
    shutil.copystat(src, dst)
    return total


def _append_usb_copy_log(lines: List[str]) -> str:
    target_dir = USB_LOG_FALLBACK_DIR
    try:
        os.makedirs(target_dir, exist_ok=True)
    except OSError:
        target_dir = LOG_DIR
        os.makedirs(target_dir, exist_ok=True)
    log_path = os.path.join(target_dir, f"log_{datetime.now().strftime('%Y%m%d')}.txt")
    with open(log_path, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n\n")
    return log_path


def copy_directory_to_usb(staging_dir: str, usb_drive: str) -> tuple[int, str]:
    """Copy all staged files into usb_drive root with fsync and write a copy log."""
    root_target = usb_drive if usb_drive.endswith("\\") else usb_drive + "\\"
    count = 0
    log_lines = [
        f"### COPY START {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} ###",
        f"Source: {staging_dir}",
        f"Target: {root_target}",
    ]
    for root, _, files in os.walk(staging_dir):
        rel_dir = os.path.relpath(root, staging_dir)
        for fname in sorted(files):
            src = os.path.join(root, fname)
            rel_path = fname if rel_dir == "." else os.path.join(rel_dir, fname)
            dst = os.path.join(root_target, rel_path)
            size = copy_file_with_fsync(src, dst)
            count += 1
            log_lines.append(f"  OK {rel_path} ({size} bytes)")
    log_lines.append(f"Total copied: {count}")
    log_lines.append("### COPY END ###")
    log_path = _append_usb_copy_log(log_lines)
    write_log(f"Copied {count} files to {usb_drive} (log: {log_path})")
    return count, log_path
