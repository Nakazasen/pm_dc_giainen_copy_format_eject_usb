"""End-to-end 4-step USB copy pipeline and independent .zip double-check orchestration."""

from __future__ import annotations

import os
import shutil
import tempfile
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

from services.file_manager import StageResult, copy_directory_to_usb, resolve_and_stage_packages
from services.folder_compare import CompareReport, verify_usbs_against_reference
from services.usb_manager import (
    eject_usb_drive,
    format_usb_drive,
    get_drive_total_bytes,
    validate_removable_drive,
)

ProgressCB = Optional[Callable[[int, str], None]]
StepCB = Optional[Callable[[int, str], None]]


@dataclass
class PipelineResult:
    """Result of the 4-step Format -> Copy -> Verify -> Safe Eject workflow."""

    stage: StageResult
    reports: Dict[str, CompareReport] = field(default_factory=dict)
    ejected_drives: List[str] = field(default_factory=list)
    eject_failed_drives: List[str] = field(default_factory=list)
    format_errors: Dict[str, str] = field(default_factory=dict)
    copy_errors: Dict[str, str] = field(default_factory=dict)
    aborted_reason: str = ""

    @property
    def failed_drives(self) -> List[str]:
        bad: set[str] = set(self.format_errors.keys()) | set(self.copy_errors.keys())
        for drv, rep in self.reports.items():
            if not rep.is_ok:
                bad.add(drv)
        return sorted(bad)

    @property
    def all_ok(self) -> bool:
        return not self.aborted_reason and not self.failed_drives and bool(self.reports)


@dataclass
class IndependentCheckResult:
    """Result of read-only USB verification directly against original .zip archives."""

    stage: StageResult
    reports: Dict[str, CompareReport] = field(default_factory=dict)
    ejected_drives: List[str] = field(default_factory=list)
    eject_failed_drives: List[str] = field(default_factory=list)
    aborted_reason: str = ""
    used_folder_fallback: List[str] = field(default_factory=list)
    fallback_warning: str = ""

    @property
    def all_ok(self) -> bool:
        return (
            not self.aborted_reason
            and bool(self.reports)
            and all(rep.is_ok for rep in self.reports.values())
        )


def run_copy_verify_eject_pipeline(
    *,
    source_root: str,
    software_list: List[str],
    usb_drives: List[str],
    auto_eject: bool = True,
    check_hash: bool = True,
    prefer_zip: bool = True,
    staging_dir: Optional[str] = None,
    step_cb: StepCB = None,
    progress_cb: ProgressCB = None,
    format_fn: Callable[[str], object] = format_usb_drive,
    copy_fn: Callable[[str, str], tuple[int, str]] = copy_directory_to_usb,
    verify_fn: Callable[..., Dict[str, CompareReport]] = verify_usbs_against_reference,
    eject_fn: Callable[[str], bool] = eject_usb_drive,
    validate_fn: Callable[[str], str] = validate_removable_drive,
    capacity_fn: Callable[[str], int] = get_drive_total_bytes,
) -> PipelineResult:
    """Run Format -> Copy -> Read-back Verify -> Safe Eject with pre-flight missing check."""
    if not usb_drives:
        empty_stage = StageResult(staging_dir="")
        return PipelineResult(stage=empty_stage, aborted_reason="Chưa chọn ổ USB nào.")
    if not software_list:
        empty_stage = StageResult(staging_dir="")
        return PipelineResult(stage=empty_stage, aborted_reason="Danh sách phần mềm đang trống.")

    # Pre-flight: validate removable drives BEFORE touching anything
    safe_drives = [validate_fn(d) for d in usb_drives]

    created_temp = False
    work_stage_dir = staging_dir
    if not work_stage_dir:
        work_stage_dir = tempfile.mkdtemp(prefix="usb_soft_stage_")
        created_temp = True

    try:
        if progress_cb:
            progress_cb(5, "Đang tìm và chuẩn bị gói phần mềm...")
        stage = resolve_and_stage_packages(
            source_root,
            software_list,
            work_stage_dir,
            prefer_zip=prefer_zip,
            require_zip=False,
        )
        if stage.missing_items:
            missing_str = ", ".join(stage.missing_items)
            return PipelineResult(
                stage=stage,
                aborted_reason=f"Thiếu file nguồn trước khi format USB: {missing_str}",
            )
        if not stage.staged_files:
            return PipelineResult(stage=stage, aborted_reason="Không tìm thấy file nào để chép vào USB.")

        # Pre-flight FAT32 4 GiB single-file limit and per-USB capacity check before formatting
        fat32_max_file = 4 * (1024 ** 3) - 1
        total_staged_bytes = 0
        oversized_files: List[str] = []
        for root_dir, _, files in os.walk(work_stage_dir):
            for fname in files:
                try:
                    fsize = os.path.getsize(os.path.join(root_dir, fname))
                except OSError:
                    fsize = 0
                total_staged_bytes += fsize
                if fsize > fat32_max_file:
                    oversized_files.append(fname)
        if oversized_files:
            return PipelineResult(
                stage=stage,
                aborted_reason="Có file từ 4 GB trở lên vượt giới hạn định dạng FAT32: " + ", ".join(oversized_files),
            )

        required_bytes = total_staged_bytes + max(16 * 1024 * 1024, int(total_staged_bytes * 0.02))
        small_drives: List[str] = []
        for drv in safe_drives:
            cap_b = capacity_fn(drv)
            if cap_b > 0 and cap_b < required_bytes:
                cap_mb = cap_b / (1024 * 1024)
                req_mb = required_bytes / (1024 * 1024)
                small_drives.append(f"{drv} ({cap_mb:.0f} MB < cần {req_mb:.0f} MB)")
        if small_drives:
            return PipelineResult(
                stage=stage,
                aborted_reason="Dung lượng USB không đủ để chứa bộ phần mềm trước khi format: " + ", ".join(small_drives),
            )

        res = PipelineResult(stage=stage)

        # Step 1: Format all USB drives FAT32
        if step_cb:
            step_cb(1, "Đang format FAT32 toàn bộ USB...")
        ready_for_copy: List[str] = []
        for idx, drv in enumerate(safe_drives, start=1):
            try:
                format_fn(drv)
                ready_for_copy.append(drv)
            except Exception as exc:
                res.format_errors[drv] = str(exc)
            if progress_cb:
                progress_cb(10 + int(20 * idx / len(safe_drives)), f"Đã format {drv}")

        # Step 2: Copy files with fsync
        if step_cb:
            step_cb(2, "Đang chép phần mềm vào USB...")
        ready_for_verify: List[str] = []
        for idx, drv in enumerate(ready_for_copy, start=1):
            try:
                copy_fn(work_stage_dir, drv)
                ready_for_verify.append(drv)
            except Exception as exc:
                res.copy_errors[drv] = str(exc)
            if progress_cb:
                progress_cb(30 + int(35 * idx / max(1, len(ready_for_copy))), f"Đã chép xong {drv}")

        # Step 3: Read-back verification (single pass on reference)
        if step_cb:
            step_cb(3, "Đang đọc ngược kiểm tra từng USB...")
        if ready_for_verify:
            res.reports = verify_fn(ready_for_verify, work_stage_dir, check_hash=check_hash)
        if progress_cb:
            progress_cb(85, "Đã kiểm tra xong toàn bộ USB.")

        # Step 4: Auto-eject every drive that passed OK; leave NG drives mounted for retry
        if step_cb:
            step_cb(4, "Đang ngắt kết nối USB an toàn...")
        if auto_eject:
            for drv in ready_for_verify:
                rep = res.reports.get(drv)
                if rep is not None and rep.is_ok:
                    if eject_fn(drv):
                        res.ejected_drives.append(drv)
                    else:
                        res.eject_failed_drives.append(drv)
        if progress_cb:
            progress_cb(100, "Hoàn tất.")
        return res
    finally:
        if created_temp and staging_dir is None:
            shutil.rmtree(work_stage_dir, ignore_errors=True)


def run_independent_usb_check(
    *,
    source_root: str,
    software_list: List[str],
    usb_drives: List[str],
    auto_eject: bool = True,
    check_hash: bool = True,
    require_zip: bool = False,
    step_cb: StepCB = None,
    progress_cb: ProgressCB = None,
    verify_fn: Callable[..., Dict[str, CompareReport]] = verify_usbs_against_reference,
    eject_fn: Callable[[str], bool] = eject_usb_drive,
) -> IndependentCheckResult:
    """Strictly read-only USB check preferring original .zip files with folder fallback for legacy models."""
    if not usb_drives:
        return IndependentCheckResult(stage=StageResult(staging_dir=""), aborted_reason="Chưa chọn ổ USB nào.")
    if not software_list:
        return IndependentCheckResult(stage=StageResult(staging_dir=""), aborted_reason="Danh sách phần mềm đang trống.")

    temp_ref = tempfile.mkdtemp(prefix="usb_soft_verify_ref_")
    try:
        if step_cb:
            step_cb(1, "Đang chuẩn bị bộ chuẩn từ kho phần mềm...")
        if progress_cb:
            progress_cb(20, "Đang chuẩn bị dữ liệu đối chiếu...")
        stage = resolve_and_stage_packages(
            source_root,
            software_list,
            temp_ref,
            prefer_zip=True,
            require_zip=require_zip,
        )
        if stage.missing_items:
            prefix = (
                "Thiếu file .zip gốc để đối chiếu độc lập: "
                if require_zip
                else "Không tìm thấy gói phần mềm để kiểm tra: "
            )
            return IndependentCheckResult(
                stage=stage,
                aborted_reason=prefix + ", ".join(stage.missing_items),
            )
        if not stage.staged_files:
            return IndependentCheckResult(stage=stage, aborted_reason="Không tìm thấy file nào trong gói nguồn.")

        if step_cb:
            step_cb(2, "Đang đọc và đối chiếu từng USB (chỉ đọc)...")
        if progress_cb:
            progress_cb(55, "Đang đối chiếu dữ liệu USB...")
        reports = verify_fn(usb_drives, temp_ref, check_hash=check_hash)

        res = IndependentCheckResult(stage=stage, reports=reports)
        if stage.folder_fallback_items:
            res.used_folder_fallback = list(stage.folder_fallback_items)
            res.fallback_warning = (
                "Lưu ý: Dòng máy này không còn file .zip gốc trên kho nên đã đối chiếu từ thư mục giải nén sẵn cho: "
                + ", ".join(stage.folder_fallback_items)
            )
        if auto_eject:
            ok_drives = [drv for drv in usb_drives if (reports.get(drv) is not None and reports[drv].is_ok)]
            if ok_drives:
                if step_cb:
                    step_cb(3, "Đang ngắt kết nối USB an toàn...")
                for drv in ok_drives:
                    if eject_fn(drv):
                        res.ejected_drives.append(drv)
                    else:
                        res.eject_failed_drives.append(drv)
        if progress_cb:
            progress_cb(100, "Đã hoàn tất đối chiếu.")
        return res
    finally:
        shutil.rmtree(temp_ref, ignore_errors=True)
