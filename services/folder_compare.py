"""Single-pass folder and multi-USB comparison engine with optional SHA-256 verification."""

from __future__ import annotations

import hashlib
import os
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List

IGNORED_SYSTEM_DIRS = {"system volume information", "$recycle.bin"}
IGNORED_SYSTEM_FILES = {
    "system volume information/indexervolumeguid",
    "system volume information/wpsettings.dat",
}


@dataclass
class FolderSnapshot:
    """Single-pass inventory snapshot of a directory or USB volume."""

    path: str
    file_count: int = 0
    total_size: int = 0
    ext_counter: Counter = field(default_factory=Counter)
    rel_files: set[str] = field(default_factory=set)
    file_sizes: Dict[str, int] = field(default_factory=dict)
    file_hashes: Dict[str, str] = field(default_factory=dict)
    norm_to_display: Dict[str, str] = field(default_factory=dict)


@dataclass
class CompareReport:
    """Structured OK/NG comparison result between target (USB/folder1) and reference (folder2)."""

    target_path: str
    reference_path: str
    is_ok: bool
    count_target: int
    count_ref: int
    size_target: int
    size_ref: int
    only_in_target: List[str] = field(default_factory=list)
    only_in_ref: List[str] = field(default_factory=list)
    size_diffs: List[str] = field(default_factory=list)
    hash_diffs: List[str] = field(default_factory=list)
    ext_diff: bool = False
    summary_text: str = ""


def compute_sha256(file_path: str, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def scan_folder_single_pass(
    folder_path: str,
    *,
    ignore_system_files: bool = True,
    compute_hash: bool = True,
) -> FolderSnapshot:
    """Walk folder_path once to collect counts, extensions, byte sizes, and optional SHA-256."""
    snap = FolderSnapshot(path=folder_path)
    if not os.path.isdir(folder_path):
        raise FileNotFoundError(f"Không tìm thấy thư mục: {folder_path}")

    for root, dirs, files in os.walk(folder_path):
        if ignore_system_files:
            dirs[:] = [d for d in sorted(dirs) if d.lower() not in IGNORED_SYSTEM_DIRS]
        else:
            dirs.sort()
        for fname in sorted(files):
            full = os.path.join(root, fname)
            rel = os.path.relpath(full, folder_path).replace("\\", "/")
            if ignore_system_files and rel.lower() in IGNORED_SYSTEM_FILES:
                continue
            try:
                fsize = os.path.getsize(full)
            except OSError:
                fsize = -1
            snap.file_count += 1
            if fsize >= 0:
                snap.total_size += fsize
            ext = os.path.splitext(fname)[1].lower()
            snap.ext_counter[ext] += 1
            norm = rel.lower()
            snap.rel_files.add(norm)
            snap.file_sizes[norm] = fsize
            snap.norm_to_display[norm] = rel
            if compute_hash and fsize >= 0:
                snap.file_hashes[norm] = compute_sha256(full)
    return snap


def compare_snapshots(
    target: FolderSnapshot,
    reference: FolderSnapshot,
    *,
    check_hash: bool = True,
) -> CompareReport:
    """Compare two pre-scanned snapshots across count, size, extensions, paths, and SHA-256."""
    only_target_keys = sorted(target.rel_files - reference.rel_files)
    only_ref_keys = sorted(reference.rel_files - target.rel_files)
    common = sorted(target.rel_files & reference.rel_files)

    only_target = [target.norm_to_display.get(k, k) for k in only_target_keys]
    only_ref = [reference.norm_to_display.get(k, k) for k in only_ref_keys]

    size_diffs: List[str] = []
    hash_diffs: List[str] = []
    for norm in common:
        disp = target.norm_to_display.get(norm) or reference.norm_to_display.get(norm, norm)
        ts = target.file_sizes.get(norm, -1)
        rs = reference.file_sizes.get(norm, -1)
        if ts != rs:
            size_diffs.append(f"{disp} ({ts} vs {rs} bytes)")
        elif check_hash and norm in target.file_hashes and norm in reference.file_hashes:
            if target.file_hashes[norm] != reference.file_hashes[norm]:
                hash_diffs.append(disp)

    ext_diff = target.ext_counter != reference.ext_counter
    is_ok = (
        target.file_count == reference.file_count
        and target.total_size == reference.total_size
        and not ext_diff
        and not only_target
        and not only_ref
        and not size_diffs
        and not hash_diffs
    )

    lines = [
        f"Kết quả: {'ĐẠT (OK)' if is_ok else 'KHÔNG ĐẠT (NG)'}",
        f"- Đích: {target.path}",
        f"- Chuẩn: {reference.path}",
        f"- Số lượng file: {target.file_count} vs {reference.file_count}",
        f"- Tổng dung lượng (bytes): {target.total_size} vs {reference.total_size}",
    ]
    all_exts = sorted(set(target.ext_counter.keys()) | set(reference.ext_counter.keys()))
    if all_exts:
        lines.append("- Chủng loại file:")
        for ext in all_exts:
            lines.append(f"  {ext or '[không đuôi]'}: {target.ext_counter.get(ext, 0)} vs {reference.ext_counter.get(ext, 0)}")
    if only_target:
        lines.append(f"- Thừa ở đích ({len(only_target)}): " + ", ".join(only_target))
    if only_ref:
        lines.append(f"- Thiếu ở đích ({len(only_ref)}): " + ", ".join(only_ref))
    if size_diffs:
        lines.append(f"- Lệch dung lượng ({len(size_diffs)}): " + ", ".join(size_diffs))
    if hash_diffs:
        lines.append(f"- File bị lỗi nội dung ({len(hash_diffs)}): " + ", ".join(hash_diffs))

    return CompareReport(
        target_path=target.path,
        reference_path=reference.path,
        is_ok=is_ok,
        count_target=target.file_count,
        count_ref=reference.file_count,
        size_target=target.total_size,
        size_ref=reference.total_size,
        only_in_target=only_target,
        only_in_ref=only_ref,
        size_diffs=size_diffs,
        hash_diffs=hash_diffs,
        ext_diff=ext_diff,
        summary_text="\n".join(lines),
    )


def compare_folders_once(
    folder1: str,
    folder2: str,
    *,
    ignore_system_files: bool = True,
    check_hash: bool = False,
) -> CompareReport:
    """Compare two directories using a single pass on each."""
    s1 = scan_folder_single_pass(folder1, ignore_system_files=ignore_system_files, compute_hash=check_hash)
    s2 = scan_folder_single_pass(folder2, ignore_system_files=ignore_system_files, compute_hash=check_hash)
    return compare_snapshots(s1, s2, check_hash=check_hash)


def verify_usbs_against_reference(
    usb_drives: List[str],
    reference_dir: str,
    *,
    check_hash: bool = True,
) -> Dict[str, CompareReport]:
    """Scan reference_dir strictly once, then verify every plugged USB against that snapshot."""
    ref_snap = scan_folder_single_pass(reference_dir, ignore_system_files=True, compute_hash=check_hash)
    reports: Dict[str, CompareReport] = {}
    for drive in usb_drives:
        root = drive if drive.endswith("\\") else drive + "\\"
        try:
            usb_snap = scan_folder_single_pass(root, ignore_system_files=True, compute_hash=check_hash)
            reports[drive] = compare_snapshots(usb_snap, ref_snap, check_hash=check_hash)
        except Exception as exc:
            reports[drive] = CompareReport(
                target_path=drive,
                reference_path=reference_dir,
                is_ok=False,
                count_target=0,
                count_ref=ref_snap.file_count,
                size_target=0,
                size_ref=ref_snap.total_size,
                summary_text=f"Lỗi đọc ổ {drive}: {exc}",
            )
    return reports
