"""Sort downloaded .zip archives into (WARNING) SOFT/<Machine>/{ZIP_GOC,DA_GIAI_NEN,OLD} and audit vault."""

from __future__ import annotations

import os
import re
import shutil
import zipfile
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

from core.machine_catalog import MachineCatalog, discover_shipment_txt_files
from services.file_manager import (
    build_source_index,
    extract_zip_unwrap_single_root,
    find_zip_in_index,
    read_software_list_file,
)


@dataclass
class SortReport:
    """Summary of sorting .zip packages from inbox into the organized vault."""

    sorted_items: List[Dict[str, str]] = field(default_factory=list)
    archived_old: List[str] = field(default_factory=list)
    unclassified: List[str] = field(default_factory=list)
    corrupt_zips: List[str] = field(default_factory=list)


_STD_FW_RE = re.compile(r"^([A-Z0-9]+)_([A-Z0-9]+)\.[A-Z0-9.]+(?:_([A-Z0-9_]+))?$")


def _package_family_key(filename: str) -> str:
    """Extract package family preserving variant suffixes like _BOOTIN."""
    stem = os.path.splitext(os.path.basename(filename))[0].strip().upper()
    m = _STD_FW_RE.fullmatch(stem)
    if m:
        model_tok, sub_tok, variant = m.group(1), m.group(2), m.group(3)
        if len(model_tok) == 4 and model_tok.startswith("S"):
            model_tok = model_tok[1:]
        base = f"{model_tok}_{sub_tok}"
        return f"{base}__{variant}" if variant else base
    return stem


def verify_zip_integrity(zip_path: str) -> bool:
    """Return True if ZIP archive opens cleanly and passes CRC testzip()."""
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            return zf.testzip() is None
    except Exception:
        return False


def sort_zip_files_into_vault(
    zip_paths: Sequence[str],
    vault_root: str,
    *,
    catalog: Optional[MachineCatalog] = None,
    target_machine_override: Optional[str] = None,
    delete_source: bool = False,
) -> SortReport:
    """Classify selected .zip archives and copy/extract into <vault>/<Machine>/{ZIP_GOC,DA_GIAI_NEN}."""
    cat = catalog or MachineCatalog()
    report = SortReport()
    override = str(target_machine_override or "").strip()
    extracted_by_machine: Dict[str, List[str]] = {}

    for raw_path in zip_paths:
        src_zip = str(raw_path or "").strip()
        if not src_zip or not src_zip.lower().endswith(".zip") or not os.path.isfile(src_zip):
            continue
        name = os.path.basename(src_zip)
        if not verify_zip_integrity(src_zip):
            report.corrupt_zips.append(name)
            continue

        machine_folder = override if override else cat.classify_firmware_filename(name)
        if not machine_folder:
            report.unclassified.append(name)
            continue

        dest_machine_dir = os.path.join(vault_root, machine_folder)
        zip_goc_dir = os.path.join(dest_machine_dir, "ZIP_GOC")
        extracted_root = os.path.join(dest_machine_dir, "DA_GIAI_NEN")
        old_dir = os.path.join(dest_machine_dir, "OLD")
        os.makedirs(zip_goc_dir, exist_ok=True)
        os.makedirs(extracted_root, exist_ok=True)

        # Archive superseded versions of the same package family inside ZIP_GOC -> OLD
        fam_key = _package_family_key(name)
        for existing in sorted(os.listdir(zip_goc_dir)):
            if not existing.lower().endswith(".zip") or existing.lower() == name.lower():
                continue
            if _package_family_key(existing) == fam_key:
                os.makedirs(old_dir, exist_ok=True)
                old_src = os.path.join(zip_goc_dir, existing)
                old_dst = os.path.join(old_dir, existing)
                if os.path.exists(old_dst):
                    os.remove(old_dst)
                shutil.move(old_src, old_dst)
                old_extracted = os.path.join(extracted_root, os.path.splitext(existing)[0])
                if os.path.isdir(old_extracted):
                    shutil.rmtree(old_extracted, ignore_errors=True)
                report.archived_old.append(f"{machine_folder}/{existing}")

        dest_zip = os.path.join(zip_goc_dir, name)
        same_file = os.path.abspath(src_zip) == os.path.abspath(dest_zip)
        if not same_file:
            shutil.copy2(src_zip, dest_zip)
        stem = os.path.splitext(name)[0]
        target_extract = os.path.join(extracted_root, stem)
        if os.path.isdir(target_extract):
            shutil.rmtree(target_extract, ignore_errors=True)
        extract_zip_unwrap_single_root(dest_zip, target_extract)

        if delete_source and not same_file:
            os.remove(src_zip)

        extracted_by_machine.setdefault(machine_folder, []).append(stem)
        report.sorted_items.append({
            "file": name,
            "stem": stem,
            "machine": machine_folder,
            "zip_dest": dest_zip,
            "extract_dest": target_extract,
        })

    for machine_folder, stems in extracted_by_machine.items():
        list_txt = os.path.join(vault_root, machine_folder, "ten_folder_soft_da_giai_nen.txt")
        with open(list_txt, "w", encoding="utf-8") as fp:
            for s in stems:
                fp.write(f"{s}\n")

    return report


def sort_inbox_into_vault(
    inbox_dir: str,
    vault_root: str,
    *,
    catalog: Optional[MachineCatalog] = None,
    delete_from_inbox: bool = False,
) -> SortReport:
    """Classify .zip archives in inbox_dir and copy/extract into <vault>/<Machine>/{ZIP_GOC,DA_GIAI_NEN}."""
    if not os.path.isdir(inbox_dir):
        raise FileNotFoundError(f"Không tìm thấy thư mục đầu vào: {inbox_dir}")
    zip_paths = [
        os.path.join(inbox_dir, name)
        for name in sorted(os.listdir(inbox_dir))
        if name.lower().endswith(".zip") and os.path.isfile(os.path.join(inbox_dir, name))
    ]
    return sort_zip_files_into_vault(
        zip_paths,
        vault_root,
        catalog=catalog,
        delete_source=delete_from_inbox,
    )


def audit_warning_soft_vault(vault_root: str) -> Dict[str, object]:
    """Scan shipment .txt files inside (WARNING) SOFT and flag packages missing original .zip files."""
    if not os.path.isdir(vault_root):
        raise FileNotFoundError(f"Không truy cập được thư mục kho: {vault_root}")

    ignore_dirs = {"old", "pham mem", "program 確認結果", "2025"}
    missing_records: List[Dict[str, str]] = []
    checked_txt = 0

    for mname in sorted(os.listdir(vault_root)):
        if mname.lower() in ignore_dirs or mname.lower().endswith(".old") or mname.startswith("."):
            continue
        mpath = os.path.join(vault_root, mname)
        if not os.path.isdir(mpath):
            continue
        idx = build_source_index(mpath)
        for txt_fp in discover_shipment_txt_files(mpath):
            checked_txt += 1
            try:
                codes = read_software_list_file(txt_fp)
            except Exception:
                continue
            for code in codes:
                if code.upper() in {"SKIP", "ES_SKIP.ON", "ES_SKIP"}:
                    if not idx.skip_file:
                        missing_records.append({"machine": mname, "txt": os.path.relpath(txt_fp, vault_root), "missing": code})
                    continue
                if not find_zip_in_index(idx, code):
                    missing_records.append({"machine": mname, "txt": os.path.relpath(txt_fp, vault_root), "missing": code})

    return {
        "ok": not missing_records,
        "checked_txt_count": checked_txt,
        "missing_count": len(missing_records),
        "missing": missing_records,
    }
