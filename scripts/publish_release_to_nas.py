"""Fail-closed atomic NAS publisher for USB Software Manager releases.

Reads NAS root from --nas-root, USB_SOFT_NAS_ROOT, or shared_app_data_dir in config.local.json
so zero corporate UNC paths are hardcoded in source control.
Uploads .mpupdate/.mpdelta and verifies NAS SHA-256 BEFORE flipping latest.json LAST.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
import re
import shutil
import sys
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from services.update_delivery import (  # noqa: E402
    atomic_replace_with_retry,
    copy_file_with_retry,
    parse_version_tuple,
)
from services.update_security import (  # noqa: E402
    SafeArchiveExtractor,
    compute_file_sha256,
    is_safe_relative_path,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [NasPublisher]: %(message)s",
)
logger = logging.getLogger("publish_release_to_nas")

_RELEASE_ARCHIVE_RE = re.compile(r"^USBSoftManager-.*\.(?:mpupdate|mpdelta)$", re.IGNORECASE)
_RELEASE_SETUP_RE = re.compile(r"^USBSoftManager_Setup_.*\.exe$", re.IGNORECASE)


def _read_default_version() -> str:
    rel_json = REPO_ROOT / "release.json"
    if not rel_json.is_file():
        raise FileNotFoundError(f"Missing release.json at {rel_json}")
    ver = str(json.loads(rel_json.read_text(encoding="utf-8")).get("version") or "").strip()
    if not ver:
        raise ValueError("release.json missing valid 'version'")
    return ver


def _resolve_default_nas_root() -> Optional[Path]:
    env_nas = os.environ.get("USB_SOFT_NAS_ROOT", "").strip()
    if env_nas:
        return Path(env_nas)
    local_cfg = REPO_ROOT / "config.local.json"
    if local_cfg.is_file():
        try:
            data = json.loads(local_cfg.read_text(encoding="utf-8"))
            shared = str(data.get("shared_app_data_dir") or "").strip()
            if shared:
                return Path(shared)
        except Exception:
            pass
    return None


def _is_prior_release_artifact(filename: str, keep_names: Set[str]) -> bool:
    if filename in keep_names:
        return False
    return bool(_RELEASE_ARCHIVE_RE.match(filename) or _RELEASE_SETUP_RE.match(filename))


def _select_retained_prior_mpupdates(
    release_update_dir: Path,
    keep_names: Set[str],
    retain_count: int,
) -> Set[str]:
    if retain_count <= 0 or not release_update_dir.is_dir():
        return set()
    candidates = [
        p
        for p in release_update_dir.iterdir()
        if p.is_file()
        and p.name not in keep_names
        and p.suffix.lower() == ".mpupdate"
        and _RELEASE_ARCHIVE_RE.match(p.name)
    ]
    candidates.sort(key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
    return {p.name for p in candidates[:retain_count]}


def _atomic_upload_and_verify(
    src_file: Path,
    dst_file: Path,
    expected_sha256: str,
    expected_size: int,
) -> None:
    dst_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_dst = dst_file.with_name(f".{dst_file.name}.tmp")
    if tmp_dst.exists():
        tmp_dst.unlink(missing_ok=True)

    logger.info("Uploading %s -> %s (%d bytes)...", src_file.name, dst_file, expected_size)
    copy_file_with_retry(src_file, tmp_dst)
    atomic_replace_with_retry(tmp_dst, dst_file)

    if not dst_file.is_file():
        raise RuntimeError(f"Missing uploaded file: {dst_file}")
    if dst_file.stat().st_size != expected_size:
        raise RuntimeError(f"NAS size mismatch for {dst_file}")
    actual_sha = compute_file_sha256(dst_file)
    if actual_sha != expected_sha256.lower():
        raise RuntimeError(f"NAS SHA-256 mismatch for {dst_file}: {actual_sha} != {expected_sha256}")


def _get_quota_free_bytes(target_dir: Path) -> Optional[Tuple[int, int]]:
    probe_dir = target_dir if target_dir.is_dir() else target_dir.parent
    if not probe_dir.is_dir():
        return None
    try:
        if os.name == "nt":
            get_free = ctypes.windll.kernel32.GetDiskFreeSpaceExW
            get_free.argtypes = [
                ctypes.c_wchar_p,
                ctypes.POINTER(ctypes.c_ulonglong),
                ctypes.POINTER(ctypes.c_ulonglong),
                ctypes.POINTER(ctypes.c_ulonglong),
            ]
            avail = ctypes.c_ulonglong(0)
            total = ctypes.c_ulonglong(0)
            total_free = ctypes.c_ulonglong(0)
            if get_free(str(probe_dir), ctypes.byref(avail), ctypes.byref(total), ctypes.byref(total_free)):
                return int(avail.value), int(total.value)
        du = shutil.disk_usage(probe_dir)
        return int(du.free), int(du.total)
    except Exception:
        return None


def validate_local_release(
    target_version: str,
    *,
    repo_root: Path = REPO_ROOT,
    require_installer: bool = True,
) -> Tuple[Dict[str, Any], List[Tuple[Path, str, int]], Optional[Path], str, int]:
    release_update_dir = repo_root / "release_update"
    release_artifacts_dir = repo_root / "release_artifacts"
    latest_path = release_update_dir / "latest.json"
    if not latest_path.is_file():
        raise FileNotFoundError(f"Missing local catalog: {latest_path}")

    catalog = json.loads(latest_path.read_text(encoding="utf-8"))
    cat_ver = str(catalog.get("version") or "").strip()
    if cat_ver != target_version:
        raise ValueError(f"latest.json version '{cat_ver}' != target version '{target_version}'")

    extractor = SafeArchiveExtractor()
    archives: List[Tuple[Path, str, int]] = []

    def _verify_entry(entry: Dict[str, Any], label: str) -> None:
        pkg_name = str(entry.get("package") or entry.get("package_name") or "").strip()
        exp_sha = str(entry.get("sha256") or entry.get("package_sha256") or "").strip().lower()
        exp_size = int(entry.get("size") or entry.get("package_size") or 0)
        if not pkg_name or not is_safe_relative_path(pkg_name):
            raise ValueError(f"Invalid package name in {label}: '{pkg_name}'")
        pkg_path = release_update_dir / pkg_name
        if not pkg_path.is_file():
            raise FileNotFoundError(f"Missing package referenced by {label}: {pkg_path}")
        actual_size = pkg_path.stat().st_size
        if actual_size != exp_size:
            raise ValueError(f"Local size mismatch for {pkg_name}: {actual_size} != {exp_size}")
        actual_sha = compute_file_sha256(pkg_path)
        if actual_sha != exp_sha:
            raise ValueError(f"Local SHA-256 mismatch for {pkg_name}: {actual_sha} != {exp_sha}")
        with zipfile.ZipFile(pkg_path, "r") as zf:
            extractor.validate_archive_members(zf)
        archives.append((pkg_path, actual_sha, actual_size))

    _verify_entry(catalog, "latest.json main package")
    deltas = catalog.get("deltas") or {}
    if not isinstance(deltas, dict):
        raise ValueError("latest.json 'deltas' must be a dict")
    for base_ver, d_entry in sorted(deltas.items()):
        if not isinstance(d_entry, dict):
            raise ValueError(f"Invalid delta entry for {base_ver}")
        _verify_entry(d_entry, f"delta[{base_ver}]")

    setup_path: Optional[Path] = release_artifacts_dir / f"USBSoftManager_Setup_{target_version}.exe"
    setup_sha = ""
    setup_size = 0
    if setup_path.is_file():
        setup_size = setup_path.stat().st_size
        setup_sha = compute_file_sha256(setup_path)
    elif require_installer:
        raise FileNotFoundError(f"Missing Inno Setup installer: {setup_path}")
    else:
        setup_path = None

    return catalog, archives, setup_path, setup_sha, setup_size


def _archive_prior_files(src_dir: Path, archive_dir: Path, keep_names: Set[str], dry_run: bool) -> List[str]:
    moved: List[str] = []
    if not src_dir.is_dir():
        return moved
    for item in sorted(src_dir.iterdir()):
        if not item.is_file() or not _is_prior_release_artifact(item.name, keep_names):
            continue
        dst = archive_dir / item.name
        if dry_run:
            logger.info("[DRY-RUN] Would archive %s -> %s", item, dst)
        else:
            archive_dir.mkdir(parents=True, exist_ok=True)
            dst.unlink(missing_ok=True)
            shutil.move(str(item), str(dst))
            logger.info("Archived %s -> %s", item.name, dst)
        moved.append(item.name)
    return moved


def _prune_archive_dir(
    archive_dir: Path,
    *,
    retain_setups: int = 1,
    retain_mpupdates: int = 1,
    dry_run: bool = False,
) -> List[str]:
    """Prune old release archives inside NAS/old/ while never touching non-release files."""
    pruned: List[str] = []
    if not archive_dir.is_dir():
        return pruned

    def _prune_matching(directory: Path, pattern: re.Pattern[str], keep_newest: int) -> None:
        if not directory.is_dir():
            return
        files = [p for p in directory.iterdir() if p.is_file() and pattern.match(p.name)]
        files.sort(key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
        for victim in files[max(0, keep_newest):]:
            if dry_run:
                logger.info("[DRY-RUN] Would prune old archive: %s", victim)
            else:
                victim.unlink(missing_ok=True)
                logger.info("Pruned old archive: %s", victim)
            pruned.append(victim.name)

    _prune_matching(archive_dir, _RELEASE_SETUP_RE, retain_setups)
    _prune_matching(archive_dir / "release_update", re.compile(r"^USBSoftManager-.*\.mpupdate$", re.IGNORECASE), retain_mpupdates)
    _prune_matching(archive_dir / "release_update", re.compile(r"^USBSoftManager-.*\.mpdelta$", re.IGNORECASE), 0)
    return pruned


def _prune_local_build_artifacts(
    repo_root: Path,
    *,
    target_version: str,
    keep_release_update_names: Set[str],
    keep_setup_names: Set[str],
    local_apps_retain: int = 2,
    dry_run: bool = False,
) -> List[str]:
    """Prune obsolete local build outputs on the build machine after verified NAS publish."""
    removed: List[str] = []

    for sub_name, keep_set in (
        ("release_update", keep_release_update_names),
        ("release_artifacts", keep_setup_names),
    ):
        target_dir = repo_root / sub_name
        if not target_dir.is_dir():
            continue
        for item in sorted(target_dir.iterdir()):
            if not item.is_file() or not _is_prior_release_artifact(item.name, keep_set):
                continue
            if dry_run:
                logger.info("[DRY-RUN] Would prune local old artifact: %s", item)
            else:
                item.unlink(missing_ok=True)
                logger.info("Pruned local old artifact: %s", item)
            removed.append(str(item.relative_to(repo_root)))

    apps_dir = repo_root / "apps"
    if apps_dir.is_dir():
        protected_vers: Set[str] = {target_version}
        curr_json = repo_root / "current.json"
        if curr_json.is_file():
            try:
                active_ver = str(json.loads(curr_json.read_text(encoding="utf-8")).get("active_version") or "").strip()
                if active_ver:
                    protected_vers.add(active_ver)
            except Exception:
                pass
        other_vers = [d for d in apps_dir.iterdir() if d.is_dir() and d.name not in protected_vers]
        other_vers.sort(key=lambda d: (parse_version_tuple(d.name), d.name), reverse=True)
        keep_extra = max(0, max(1, int(local_apps_retain)) - 1)
        for victim in other_vers[keep_extra:]:
            if dry_run:
                logger.info("[DRY-RUN] Would prune local old app tree: %s", victim)
            else:
                shutil.rmtree(victim, ignore_errors=True)
                logger.info("Pruned local old app tree: %s", victim)
            removed.append(str(victim.relative_to(repo_root)))

    dist_app = repo_root / "dist" / "USBSoftManager_App"
    if dist_app.is_dir():
        if dry_run:
            logger.info("[DRY-RUN] Would prune redundant local dist dir: %s", dist_app)
        else:
            shutil.rmtree(dist_app, ignore_errors=True)
            logger.info("Pruned redundant local dist dir: %s", dist_app)
        removed.append("dist/USBSoftManager_App")

    dist_launcher = repo_root / "dist" / "USBSoftManager_Launcher.exe"
    if dist_launcher.is_file():
        if dry_run:
            logger.info("[DRY-RUN] Would prune redundant local dist launcher: %s", dist_launcher)
        else:
            dist_launcher.unlink(missing_ok=True)
            logger.info("Pruned redundant local dist launcher: %s", dist_launcher)
        removed.append("dist/USBSoftManager_Launcher.exe")

    return removed


def publish_release(
    target_version: str,
    nas_root: Path,
    *,
    repo_root: Path = REPO_ROOT,
    dry_run: bool = False,
    skip_installer: bool = False,
    skip_archive_old: bool = False,
    retain_prior_mpupdate: int = 1,
    archive_retain_count: int = 1,
    prune_local_old: bool = True,
    local_apps_retain: int = 3,
    min_free_gb: float = 2.0,
) -> int:
    catalog, archives, setup_path, setup_sha, setup_size = validate_local_release(
        target_version,
        repo_root=repo_root,
        require_installer=not skip_installer,
    )

    probe_parent = nas_root if nas_root.is_dir() else nas_root.parent
    if not probe_parent.is_dir():
        raise FileNotFoundError(f"Target NAS location is unreachable: {nas_root}")

    nas_release_update = nas_root / "release_update"
    nas_old_root = nas_root / "old"
    current_release_update_names: Set[str] = {p.name for p, _, _ in archives} | {"latest.json"}
    keep_release_update: Set[str] = set(current_release_update_names)
    retained_prior = _select_retained_prior_mpupdates(
        nas_release_update,
        keep_release_update,
        max(0, int(retain_prior_mpupdate)),
    )
    keep_release_update |= retained_prior
    keep_setup_only: Set[str] = {setup_path.name} if setup_path else set()

    latest_path = repo_root / "release_update" / "latest.json"
    latest_size = latest_path.stat().st_size
    latest_sha = compute_file_sha256(latest_path)

    guide_path: Optional[Path] = repo_root / "docs" / "HUONG_DAN_SU_DUNG.html"
    guide_size = 0
    guide_sha = ""
    if guide_path.is_file():
        guide_size = guide_path.stat().st_size
        guide_sha = compute_file_sha256(guide_path)
    else:
        guide_path = None

    planned_bytes = sum(sz for _, _, sz in archives) + latest_size + setup_size + guide_size
    quota = _get_quota_free_bytes(nas_root)
    if quota is not None:
        avail_b, total_b = quota
        min_free_b = int(max(0.0, float(min_free_gb)) * (1024 ** 3))
        logger.info(
            "NAS quota check: free=%.2f GB / total=%.2f GB (planned=%.2f MB, margin=%.2f GB)",
            avail_b / (1024 ** 3),
            total_b / (1024 ** 3),
            planned_bytes / (1024 * 1024),
            min_free_b / (1024 ** 3),
        )
        if not dry_run and avail_b < (planned_bytes + min_free_b):
            raise RuntimeError(
                f"NAS free space too low: {avail_b / (1024 ** 3):.2f} GB free, "
                f"require >= {(planned_bytes + min_free_b) / (1024 ** 3):.2f} GB."
            )

    if dry_run:
        logger.info("[DRY-RUN] Version: %s | Target: %s", target_version, nas_root)
        for p, sha, sz in archives:
            logger.info("[DRY-RUN] Would upload %s (%d bytes, %s)", p.name, sz, sha)
        logger.info("[DRY-RUN] Would flip %s LAST", nas_release_update / "latest.json")
        if setup_path:
            logger.info("[DRY-RUN] Would upload %s (%d bytes, %s)", setup_path.name, setup_size, setup_sha)
        if guide_path:
            logger.info("[DRY-RUN] Would upload %s (%d bytes, %s) -> %s", guide_path.name, guide_size, guide_sha, nas_root / guide_path.name)
        if not skip_archive_old:
            _archive_prior_files(nas_root, nas_old_root, keep_setup_only, dry_run=True)
            _archive_prior_files(nas_release_update, nas_old_root / "release_update", keep_release_update, dry_run=True)
            _prune_archive_dir(
                nas_old_root,
                retain_setups=archive_retain_count,
                retain_mpupdates=archive_retain_count,
                dry_run=True,
            )
        if prune_local_old:
            _prune_local_build_artifacts(
                repo_root,
                target_version=target_version,
                keep_release_update_names=current_release_update_names,
                keep_setup_names=keep_setup_only,
                local_apps_retain=local_apps_retain,
                dry_run=True,
            )
        return 0

    nas_release_update.mkdir(parents=True, exist_ok=True)
    for src_pkg, pkg_sha, pkg_size in archives:
        _atomic_upload_and_verify(src_pkg, nas_release_update / src_pkg.name, pkg_sha, pkg_size)

    # Flip latest.json LAST atomically + read-back verify
    dst_latest = nas_release_update / "latest.json"
    _atomic_upload_and_verify(latest_path, dst_latest, latest_sha, latest_size)
    nas_cat = json.loads(dst_latest.read_text(encoding="utf-8"))
    if str(nas_cat.get("version") or "") != target_version:
        raise RuntimeError("Post-publish latest.json version mismatch")
    if str(nas_cat.get("sha256") or "").lower() != str(catalog.get("sha256") or "").lower():
        raise RuntimeError("Post-publish latest.json SHA-256 mismatch")

    if setup_path:
        _atomic_upload_and_verify(setup_path, nas_root / setup_path.name, setup_sha, setup_size)
    if guide_path:
        _atomic_upload_and_verify(guide_path, nas_root / guide_path.name, guide_sha, guide_size)

    if not skip_archive_old:
        _archive_prior_files(nas_root, nas_old_root, keep_setup_only, dry_run=False)
        _archive_prior_files(nas_release_update, nas_old_root / "release_update", keep_release_update, dry_run=False)
        _prune_archive_dir(
            nas_old_root,
            retain_setups=archive_retain_count,
            retain_mpupdates=archive_retain_count,
            dry_run=False,
        )

    if prune_local_old:
        _prune_local_build_artifacts(
            repo_root,
            target_version=target_version,
            keep_release_update_names=current_release_update_names,
            keep_setup_names=keep_setup_only,
            local_apps_retain=local_apps_retain,
            dry_run=False,
        )

    logger.info("Published USBSoftManager v%s atomically to %s", target_version, nas_root)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Publish validated USBSoftManager release to NAS")
    parser.add_argument("--version", type=str, default=None)
    parser.add_argument("--nas-root", type=str, default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--skip-installer", action="store_true")
    parser.add_argument("--skip-archive-old", action="store_true")
    parser.add_argument("--retain-prior-mpupdate", type=int, default=1)
    parser.add_argument("--archive-retain-count", type=int, default=1)
    parser.add_argument("--no-prune-local-old", action="store_true", help="Disable automatic local old-build cleanup after publish")
    parser.add_argument("--local-apps-retain", type=int, default=3, help="Number of local apps/<ver> trees to keep for delta bases (default: 3)")
    parser.add_argument("--min-free-gb", type=float, default=2.0)
    args = parser.parse_args()

    nas_root = Path(args.nas_root) if args.nas_root else _resolve_default_nas_root()
    if nas_root is None:
        raise ValueError("Missing NAS root: pass --nas-root, set USB_SOFT_NAS_ROOT, or set shared_app_data_dir in config.local.json.")

    target_version = (args.version or _read_default_version()).strip()
    return publish_release(
        target_version=target_version,
        nas_root=nas_root,
        dry_run=args.dry_run,
        skip_installer=args.skip_installer,
        skip_archive_old=args.skip_archive_old,
        retain_prior_mpupdate=args.retain_prior_mpupdate,
        archive_retain_count=args.archive_retain_count,
        prune_local_old=not args.no_prune_local_old,
        local_apps_retain=max(1, args.local_apps_retain),
        min_free_gb=args.min_free_gb,
    )


if __name__ == "__main__":
    sys.exit(main())
