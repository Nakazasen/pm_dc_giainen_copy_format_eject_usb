"""Safe ZIP extraction, package staging from (WARNING) SOFT, and fsync USB copying."""

from __future__ import annotations

import os
import re
import shutil
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from core.config import LOG_DIR
from core.logger import write_log
from services.usb_manager import is_removable_drive

SKIP_TOKENS = {"SKIP", "ES_SKIP.ON", "ES_SKIP"}
IGNORED_SEARCH_DIRS = {"old"}
USB_LOG_FALLBACK_DIR = r"D:\Log_USB"
_UNPACKED_FW_DIR_RE = re.compile(r"^[Ss]?[A-Za-z0-9]{3,4}_[A-Za-z0-9]{4}\.")


@dataclass
class StageResult:
    """Outcome of resolving and flattening software packages into a staging folder."""

    staging_dir: str
    matched_sources: Dict[str, str] = field(default_factory=dict)
    missing_items: List[str] = field(default_factory=list)
    staged_files: List[str] = field(default_factory=list)
    collision_warnings: List[str] = field(default_factory=list)
    folder_fallback_items: List[str] = field(default_factory=list)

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


@dataclass
class SourceIndex:
    """Single-pass directory index built via os.scandir to avoid repeated SMB walks."""

    source_root: str
    skip_file: Optional[str] = None
    zips: List[Tuple[str, str, bool, float]] = field(default_factory=list)
    folders: List[Tuple[str, str, float]] = field(default_factory=list)


def extract_zip_unwrap_single_root(zip_path: str, target_dir: str) -> List[str]:
    """Extract a ZIP archive into target_dir, unwrapping a matching single top-level folder."""
    zip_stem = os.path.splitext(os.path.basename(zip_path))[0]
    target_base = os.path.basename(os.path.normpath(target_dir))
    with zipfile.ZipFile(zip_path, "r") as zf:
        file_members = [
            info
            for info in zf.infolist()
            if not info.is_dir() and not info.filename.replace("\\", "/").endswith("/")
        ]
        if not file_members:
            os.makedirs(target_dir, exist_ok=True)
            return []
        norm_paths = [info.filename.replace("\\", "/").lstrip("/") for info in file_members]
        all_nested = all("/" in p for p in norm_paths)
        top_dirs = {p.split("/", 1)[0] for p in norm_paths} if all_nested else set()
        unwrap_prefix = ""
        if len(top_dirs) == 1:
            top_seg = next(iter(top_dirs))
            if (
                top_seg.lower() == target_base.lower()
                or top_seg.lstrip("Ss").lower() == zip_stem.lstrip("Ss").lower()
            ):
                unwrap_prefix = top_seg + "/"
        if not unwrap_prefix:
            return safe_extract_zip(zip_path, target_dir)

        os.makedirs(target_dir, exist_ok=True)
        extracted: List[str] = []
        for info, norm_name in zip(file_members, norm_paths):
            inner_rel = norm_name[len(unwrap_prefix):] if norm_name.startswith(unwrap_prefix) else norm_name
            if not inner_rel:
                continue
            dest_path = _validate_zip_member_path(target_dir, inner_rel)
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


def validate_safe_pc_output_dir(
    dst_dir: str,
    *,
    src_dir: str = "",
    vault_root: str = "",
) -> str:
    """Block removable USB drives, drive roots, profile roots, source dir, and vault root."""
    raw = str(dst_dir or "").strip()
    if not raw:
        raise ValueError("Hãy chọn thư mục đích trên máy tính.")
    dst_abs = os.path.abspath(raw)
    if is_removable_drive(dst_abs):
        drive = os.path.splitdrive(dst_abs)[0]
        raise PermissionError(
            f"Chế độ chỉ đọc USB: Không được phép ghi hoặc giải nén file vào ổ USB ({drive}). "
            "Hãy chọn thư mục trên máy tính."
        )
    stripped = dst_abs.rstrip("\\/")
    if re.fullmatch(r"[A-Za-z]:", stripped) or os.path.dirname(dst_abs) == dst_abs:
        raise PermissionError(f"Không được chọn gốc ổ đĩa ({dst_abs}) làm thư mục đích. Hãy chọn một thư mục con.")

    home = Path.home()
    blocked_exact = {
        str(home),
        str(home / "Desktop"),
        str(home / "Documents"),
        str(home / "Downloads"),
    }
    for env_key in ("WINDIR", "SYSTEMROOT"):
        env_val = os.environ.get(env_key, "").strip()
        if env_val:
            blocked_exact.add(env_val)
    dst_norm = os.path.normcase(stripped)
    for b in blocked_exact:
        if dst_norm == os.path.normcase(os.path.abspath(b).rstrip("\\/")):
            raise PermissionError(
                f"Không được chọn trực tiếp thư mục hệ thống hoặc cá nhân ({dst_abs}). "
                "Hãy tạo hoặc chọn một thư mục con riêng."
            )

    if src_dir:
        src_norm = os.path.normcase(os.path.abspath(src_dir).rstrip("\\/"))
        if dst_norm == src_norm:
            raise PermissionError("Thư mục đích không được trùng với thư mục nguồn.")

    if vault_root:
        vault_abs = os.path.abspath(vault_root)
        try:
            if os.path.normcase(os.path.commonpath([dst_abs, vault_abs])) == os.path.normcase(vault_abs):
                raise PermissionError("Không được chọn thư mục đích nằm trong kho phần mềm (WARNING) SOFT.")
        except ValueError:
            pass
    return dst_abs


def extract_all_zip(
    zip_folder: str,
    archive_subdir: str = "ZIP_GOC",
) -> Tuple[bool, Optional[str], List[str]]:
    """Extract all .zip files in zip_folder, keeping originals inside archive_subdir."""
    if is_removable_drive(zip_folder):
        raise PermissionError("Không giải nén trực tiếp trên ổ USB. Hãy giải nén trên máy tính hoặc kho phần mềm.")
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
        if os.path.isdir(target_folder):
            shutil.rmtree(target_folder, ignore_errors=True)
        extract_zip_unwrap_single_root(zip_path, target_folder)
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


def _compile_term_matchers(term: str) -> List[re.Pattern[str]]:
    """Build prioritized case-insensitive regex tiers blocking short noisy tokens."""
    clean = term.strip()
    if clean.lower().endswith(".zip"):
        clean = clean[:-4]
    if not clean:
        return []

    if "*" not in clean:
        if len(clean) < 8:
            return []
        core = clean[1:] if clean[0] in ("S", "s") else clean
        esc = re.escape(core)
        return [
            re.compile(rf"^S?{esc}$", re.IGNORECASE),
            re.compile(rf"^S?{esc}_BOOTIN$", re.IGNORECASE),
            re.compile(rf"^(?:.*[_\s-])?S?{esc}(?:[_\s(-].*)?$", re.IGNORECASE),
        ]

    if len(clean.replace("*", "").strip()) < 4:
        return []
    core = clean[1:] if (clean[0] in ("S", "s") and clean[1:2] != "*") else clean
    esc = re.escape(core).replace(r"\*", ".*")
    return [
        re.compile(rf"^S?{esc}$", re.IGNORECASE),
        re.compile(rf"^.*{esc}.*$", re.IGNORECASE),
    ]


def is_ignored_search_dir(dir_name: str) -> bool:
    """Return True for archived folders such as OLD or *.old (e.g. 1.old)."""
    low = dir_name.strip().lower()
    return low in IGNORED_SEARCH_DIRS or low.endswith(".old")


def build_source_index(source_root: str) -> SourceIndex:
    """Walk source_root once via os.scandir, caching ES_SKIP.ON, .zip files, and folders."""
    index = SourceIndex(source_root=source_root)
    stack: List[Tuple[str, bool]] = [(source_root, False)]

    while stack:
        current_dir, parent_in_zip_goc = stack.pop()
        try:
            entries = sorted(os.scandir(current_dir), key=lambda e: e.name.lower())
        except OSError:
            continue

        subdirs: List[Tuple[str, bool]] = []
        for entry in entries:
            name_lower = entry.name.lower()
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                continue

            if is_dir:
                if is_ignored_search_dir(entry.name):
                    continue
                if _UNPACKED_FW_DIR_RE.match(entry.name):
                    try:
                        mtime = entry.stat(follow_symlinks=False).st_mtime
                    except OSError:
                        mtime = 0.0
                    index.folders.append((entry.name, entry.path, mtime))
                    continue
                if not name_lower.endswith(".zip") and name_lower not in {"zip_goc", "da_giai_nen"}:
                    try:
                        mtime = entry.stat(follow_symlinks=False).st_mtime
                    except OSError:
                        mtime = 0.0
                    index.folders.append((entry.name, entry.path, mtime))
                subdirs.append((entry.path, parent_in_zip_goc or name_lower == "zip_goc"))
            else:
                if entry.name.upper() == "ES_SKIP.ON" and index.skip_file is None:
                    index.skip_file = entry.path
                elif name_lower.endswith(".zip"):
                    try:
                        mtime = entry.stat(follow_symlinks=False).st_mtime
                    except OSError:
                        mtime = 0.0
                    index.zips.append((entry.name[:-4], entry.path, parent_in_zip_goc, mtime))

        # Preserve alphabetical traversal order when popping from stack
        for sub in reversed(subdirs):
            stack.append(sub)

    return index


def find_zip_in_index(index: SourceIndex, term: str) -> Optional[str]:
    """Return best matching .zip path ranked by (match tier, ZIP_GOC preference, newest mtime)."""
    matchers = _compile_term_matchers(term)
    if not matchers:
        return None
    hits: List[Tuple[int, int, float, str]] = []
    for stem, full_path, in_zip_goc, mtime in index.zips:
        for tier, pat in enumerate(matchers):
            if pat.fullmatch(stem):
                hits.append((tier, 0 if in_zip_goc else 1, -mtime, full_path))
                break
    if not hits:
        return None
    hits.sort()
    return hits[0][3]


def find_folder_in_index(index: SourceIndex, term: str) -> Optional[str]:
    """Return best matching unpacked folder path ranked by (match tier, newest mtime)."""
    matchers = _compile_term_matchers(term)
    if not matchers:
        return None
    hits: List[Tuple[int, float, str]] = []
    for dname, full_path, mtime in index.folders:
        for tier, pat in enumerate(matchers):
            if pat.fullmatch(dname):
                hits.append((tier, -mtime, full_path))
                break
    if not hits:
        return None
    hits.sort()
    return hits[0][2]


def _build_term_regex(term: str) -> re.Pattern[str]:
    """Return highest-priority regex matcher for legacy callers."""
    matchers = _compile_term_matchers(term)
    return matchers[-1] if matchers else re.compile(r"(?!)")


def _find_skip_file(source_root: str) -> Optional[str]:
    return build_source_index(source_root).skip_file


def _find_zip_match(source_root: str, term_or_pattern: str | re.Pattern[str]) -> Optional[str]:
    idx = build_source_index(source_root)
    if isinstance(term_or_pattern, str):
        return find_zip_in_index(idx, term_or_pattern)
    hits = [
        (0 if in_zip_goc else 1, -mtime, full_path)
        for stem, full_path, in_zip_goc, mtime in idx.zips
        if term_or_pattern.fullmatch(stem)
    ]
    if not hits:
        return None
    hits.sort()
    return hits[0][2]


def _find_folder_match(source_root: str, term_or_pattern: str | re.Pattern[str]) -> Optional[str]:
    idx = build_source_index(source_root)
    if isinstance(term_or_pattern, str):
        return find_folder_in_index(idx, term_or_pattern)
    hits = [
        (-mtime, full_path)
        for dname, full_path, mtime in idx.folders
        if term_or_pattern.fullmatch(dname)
    ]
    if not hits:
        return None
    hits.sort()
    return hits[0][1]


def resolve_and_stage_packages(
    source_root: str,
    software_list: List[str],
    staging_dir: str,
    *,
    prefer_zip: bool = True,
    require_zip: bool = False,
    clean_destination: bool = True,
) -> StageResult:
    """Resolve software codes using a single os.scandir pass and stage flattened files."""
    if not os.path.isdir(source_root):
        raise FileNotFoundError(f"Không tìm thấy thư mục nguồn: {source_root}")

    stage_abs = os.path.abspath(staging_dir)
    is_drive_root = os.path.dirname(stage_abs) == stage_abs
    if clean_destination and os.path.isdir(staging_dir) and not is_removable_drive(stage_abs) and not is_drive_root:
        shutil.rmtree(staging_dir, ignore_errors=True)
    os.makedirs(staging_dir, exist_ok=True)

    index = build_source_index(source_root)
    result = StageResult(staging_dir=staging_dir)

    for raw_term in software_list:
        term = raw_term.strip()
        if not term:
            continue

        if term.upper() in SKIP_TOKENS:
            skip_path = index.skip_file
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

        zip_hit = find_zip_in_index(index, term) if (prefer_zip or require_zip) else None

        if zip_hit:
            written, collisions = _extract_zip_flattened(zip_hit, staging_dir)
            result.matched_sources[term] = zip_hit
            result.staged_files.extend(written)
            result.collision_warnings.extend(collisions)
            continue

        if require_zip:
            result.missing_items.append(f"{term} (không thấy file .zip gốc)")
            continue

        folder_hit = find_folder_in_index(index, term)
        if not folder_hit:
            zip_fallback = find_zip_in_index(index, term)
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
            result.folder_fallback_items.append(term)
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
