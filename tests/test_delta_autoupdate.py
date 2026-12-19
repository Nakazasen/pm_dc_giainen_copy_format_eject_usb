"""Comprehensive tests for USB Software Manager delta auto-update, launcher, and NAS publish."""

from __future__ import annotations

import json
import os
import stat
import sys
import zipfile
from pathlib import Path
from typing import Any, Dict

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_ROOT = REPO_ROOT / "scripts"
for p in (str(REPO_ROOT), str(SCRIPTS_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

import package_app as pkg_mod  # noqa: E402
import publish_release_to_nas as nas_mod  # noqa: E402
import update_launcher as launcher_mod  # noqa: E402
from core import config as app_config  # noqa: E402
from services import app_updates as app_updates_mod  # noqa: E402
from services.app_updates import AppUpdateError, AppUpdateManager, LAUNCHER_EXE_NAME  # noqa: E402
from services.update_delivery import UpdateDeliveryService  # noqa: E402
from services.update_security import (  # noqa: E402
    SafeArchiveExtractor,
    UpdateSecurityError,
    compute_file_sha256,
    link_or_copy_file,
    verify_manifest_integrity,
)
from services.updater import resolve_relaunch_command  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_live_nas_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent unit tests from probing live corporate LAN NAS or host ProgramData."""
    monkeypatch.setattr(app_config, "SHARED_APP_DATA_DIR", "")
    monkeypatch.setattr(app_config, "UPDATE_FOLDERS", [])
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "_programdata"))


def _build_synthetic_bundle(
    root: Path,
    version: str,
    shared_bytes: bytes,
    app_text: str,
    launcher_bytes: bytes = b"MZ-LAUNCHER-V1",
) -> Path:
    app_dir = root / "apps" / version
    (app_dir / "_internal").mkdir(parents=True, exist_ok=True)
    (app_dir / "shared.bin").write_bytes(shared_bytes)
    (app_dir / "ver.txt").write_text(app_text, encoding="utf-8")
    (app_dir / "launcher").mkdir(parents=True, exist_ok=True)
    (app_dir / "launcher" / LAUNCHER_EXE_NAME).write_bytes(launcher_bytes)
    entry = app_dir / "USBSoftManager_App.py"
    entry.write_text(
        f"import sys\nif '--health-check' in sys.argv:\n    print('OK {version}')\n    sys.exit(0)\n# {app_text}\n",
        encoding="utf-8",
    )
    files_map: Dict[str, Any] = {}
    for item in sorted(app_dir.rglob("*")):
        if item.is_file() and item.name != "manifest.json":
            rel = item.relative_to(app_dir).as_posix()
            files_map[rel] = {"sha256": compute_file_sha256(item), "size": item.stat().st_size}
    manifest = {
        "schema": 1,
        "kind": "application",
        "id": "USBSoftManager",
        "version": version,
        "min_app_version": "7.0.0",
        "database_schema": 1,
        "health_check": "--health-check",
        "entrypoint": "USBSoftManager_App.py",
        "files": files_map,
    }
    (app_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return app_dir


def _set_current_pointer(root: Path, version: str) -> None:
    manifest_path = root / "apps" / version / "manifest.json"
    ptr = {
        "active_version": version,
        "entrypoint": f"apps/{version}/USBSoftManager_App.py",
        "manifest_sha256": compute_file_sha256(manifest_path),
    }
    (root / "current.json").write_text(json.dumps(ptr, indent=2), encoding="utf-8")


def test_safe_archive_rejects_zip_slip_and_symlinks(tmp_path: Path) -> None:
    extractor = SafeArchiveExtractor()

    slip_zip = tmp_path / "slip.zip"
    with zipfile.ZipFile(slip_zip, "w") as zf:
        zf.writestr("../escape.txt", "boom")
    with pytest.raises(UpdateSecurityError):
        extractor.extract_all(slip_zip, tmp_path / "out_slip")

    drive_zip = tmp_path / "drive.zip"
    with zipfile.ZipFile(drive_zip, "w") as zf:
        zf.writestr("C:/abs.txt", "boom")
    with pytest.raises(UpdateSecurityError):
        extractor.extract_all(drive_zip, tmp_path / "out_drive")

    sym_zip = tmp_path / "sym.zip"
    with zipfile.ZipFile(sym_zip, "w") as zf:
        info = zipfile.ZipInfo("evil_link")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "/etc/passwd")
    with pytest.raises(UpdateSecurityError):
        extractor.extract_all(sym_zip, tmp_path / "out_sym")


def test_hardlink_unlink_before_extract_preserves_base_file(tmp_path: Path) -> None:
    base_dir = tmp_path / "apps" / "7.0.0"
    stage_dir = tmp_path / ".staging" / "7.0.1"
    base_dir.mkdir(parents=True)
    original_bytes = b"IMMUTABLE-BASE-PAYLOAD-v7.0.0"
    (base_dir / "shared.bin").write_bytes(original_bytes)

    link_or_copy_file(base_dir / "shared.bin", stage_dir / "shared.bin")
    assert (stage_dir / "shared.bin").read_bytes() == original_bytes

    patch_zip = tmp_path / "patch.zip"
    modified_bytes = b"MODIFIED-DELTA-PAYLOAD-v7.0.1"
    with zipfile.ZipFile(patch_zip, "w") as zf:
        zf.writestr("shared.bin", modified_bytes)

    SafeArchiveExtractor().extract_all(patch_zip, stage_dir)
    assert (stage_dir / "shared.bin").read_bytes() == modified_bytes
    assert (base_dir / "shared.bin").read_bytes() == original_bytes


def test_delta_package_single_pass_verify_launcher_sync_and_rollback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shared_blob = os.urandom(64 * 1024)
    build_root = tmp_path / "build"
    _build_synthetic_bundle(build_root, "7.0.0", shared_blob, "v7.0.0", launcher_bytes=b"MZ-L1")
    _build_synthetic_bundle(build_root, "7.0.1", shared_blob, "v7.0.1", launcher_bytes=b"MZ-L2")

    builder = pkg_mod.PackageBuilder(build_root, version="7.0.1", bundle_local_config=False)
    builder.clean_and_prepare()
    builder.create_mpupdate_package(release_notes="Test delta 7.0.0 -> 7.0.1")

    ws_root = tmp_path / "ws"
    _build_synthetic_bundle(ws_root, "7.0.0", shared_blob, "v7.0.0", launcher_bytes=b"MZ-L1")
    (ws_root / LAUNCHER_EXE_NAME).write_bytes(b"MZ-L1")
    _set_current_pointer(ws_root, "7.0.0")
    (ws_root / "update_sources.json").write_text(
        json.dumps({
            "schema": 1,
            "sources": [{"type": "folder", "location": str(builder.release_update_dir), "enabled": True}],
        }),
        encoding="utf-8",
    )

    delivery = UpdateDeliveryService(ws_root, current_version="7.0.0")
    cand = delivery.check_for_updates()
    assert cand is not None
    assert cand.version == "7.0.1"
    assert cand.is_delta is True
    assert cand.package_name.endswith(".mpdelta")
    assert cand.fallback_package_name == "USBSoftManager-7.0.1.mpupdate"

    cached = delivery.download_package(cand)
    assert cached.is_file()

    # Spy verify_manifest_integrity to confirm single-pass verification per transition
    verify_calls = 0
    real_verify = verify_manifest_integrity

    def _spy_verify(manifest_data: Dict[str, Any], extracted_dir: Path):
        nonlocal verify_calls
        verify_calls += 1
        return real_verify(manifest_data, extracted_dir)

    monkeypatch.setattr(app_updates_mod, "verify_manifest_integrity", _spy_verify)
    monkeypatch.setattr(app_config, "LOCAL_HISTORY_DB", str(tmp_path / "hist.db"))
    (tmp_path / "hist.db").write_bytes(b"SQLITE-STUB")

    mgr = AppUpdateManager(ws_root)
    res = mgr.install_update_package(cached)
    assert res["version"] == "7.0.1"
    assert verify_calls == 1
    assert mgr.get_active_version() == "7.0.1"
    assert (ws_root / LAUNCHER_EXE_NAME).read_bytes() == b"MZ-L2"
    assert (ws_root / "backups" / "before-7.0.1" / "backup.json").is_file()
    assert (ws_root / "apps" / "7.0.0" / "ver.txt").read_text(encoding="utf-8") == "v7.0.0"

    # Roll back cleanly to 7.0.0
    assert mgr.rollback_activation() is True
    assert mgr.get_active_version() == "7.0.0"
    assert json.loads((ws_root / "previous.json").read_text(encoding="utf-8"))["active_version"] == "7.0.1"


def test_launcher_direct_jump_and_missing_old_full_fallback(tmp_path: Path) -> None:
    blob = os.urandom(32 * 1024)
    repo = tmp_path / "repo"
    _build_synthetic_bundle(repo, "7.0.0", blob, "v7.0.0")
    _build_synthetic_bundle(repo, "7.0.2", blob, "v7.0.2")
    pb = pkg_mod.PackageBuilder(repo, version="7.0.2", bundle_local_config=False)
    pb.clean_and_prepare()
    pb.create_mpupdate_package(release_notes="v7.0.2 release")

    # Case A: corrupt pending 7.0.1 delta + missing 7.0.1.mpupdate -> latest_full_fallback to 7.0.2
    ws_a = tmp_path / "ws_a"
    _build_synthetic_bundle(ws_a, "6.9.0", blob, "v6.9.0")
    _set_current_pointer(ws_a, "6.9.0")
    bad_delta = ws_a / ".updates" / "downloads" / "USBSoftManager-6.9.0_to_7.0.1.mpdelta"
    bad_delta.parent.mkdir(parents=True, exist_ok=True)
    bad_delta.write_bytes(b"corrupt")
    (ws_a / ".updates" / "pending_update.json").write_text(
        json.dumps({
            "version": "7.0.1",
            "package_path": str(bad_delta),
            "package_sha256": compute_file_sha256(bad_delta),
            "package_size": bad_delta.stat().st_size,
            "is_delta": True,
            "fallback_package_name": "USBSoftManager-7.0.1.mpupdate",
            "fallback_package_sha256": "a" * 64,
            "fallback_package_size": 1234,
            "source_location": str(pb.release_update_dir),
        }),
        encoding="utf-8",
    )
    assert launcher_mod.apply_pending_update_if_ready(ws_a) is True
    assert json.loads((ws_a / "current.json").read_text(encoding="utf-8"))["active_version"] == "7.0.2"
    st_a = json.loads((ws_a / ".updates" / "last_launcher_status.json").read_text(encoding="utf-8"))
    assert st_a["mode"] == "latest_full_fallback"

    # Case B: stale pending 7.0.1 jumps directly to 7.0.2 via direct delta
    ws_b = tmp_path / "ws_b"
    _build_synthetic_bundle(ws_b, "7.0.0", blob, "v7.0.0")
    _set_current_pointer(ws_b, "7.0.0")
    stale_pkg = ws_b / ".updates" / "downloads" / "USBSoftManager-7.0.0_to_7.0.1.mpdelta"
    stale_pkg.parent.mkdir(parents=True, exist_ok=True)
    stale_pkg.write_bytes(b"unused")
    (ws_b / ".updates" / "pending_update.json").write_text(
        json.dumps({
            "version": "7.0.1",
            "package_path": str(stale_pkg),
            "package_sha256": compute_file_sha256(stale_pkg),
            "package_size": stale_pkg.stat().st_size,
            "is_delta": True,
            "source_location": str(pb.release_update_dir),
        }),
        encoding="utf-8",
    )
    assert launcher_mod.apply_pending_update_if_ready(ws_b) is True
    assert json.loads((ws_b / "current.json").read_text(encoding="utf-8"))["active_version"] == "7.0.2"
    st_b = json.loads((ws_b / ".updates" / "last_launcher_status.json").read_text(encoding="utf-8"))
    assert st_b["mode"] == "direct_latest_delta"


def test_mutex_prevents_concurrent_stage_wipe(tmp_path: Path) -> None:
    ws_root = tmp_path / "ws_lock"
    staging_marker = ws_root / ".staging" / "7.0.1" / "keep.txt"
    staging_marker.parent.mkdir(parents=True, exist_ok=True)
    staging_marker.write_text("in-progress", encoding="utf-8")
    (ws_root / ".updates").mkdir(parents=True, exist_ok=True)
    (ws_root / ".updates" / "pending_update.json").write_text(
        json.dumps({"version": "7.0.1", "package_path": str(tmp_path / "missing.mpdelta")}),
        encoding="utf-8",
    )

    lock = launcher_mod._acquire_update_lock(ws_root)
    assert lock is not None
    try:
        assert launcher_mod.apply_pending_update_if_ready(ws_root) is False
        assert staging_marker.is_file()
    finally:
        lock.release()

    with app_updates_mod._acquire_install_root_mutex(ws_root):
        with pytest.raises(AppUpdateError):
            with app_updates_mod._acquire_install_root_mutex(ws_root, timeout_ms=50):
                pass


def test_prune_old_versions_protects_active_previous_and_pending(tmp_path: Path) -> None:
    ws_root = tmp_path / "ws_prune"
    for ver in ("6.8.0", "6.9.0", "7.0.1", "7.0.2", "7.0.3"):
        (ws_root / "apps" / ver).mkdir(parents=True, exist_ok=True)
    (ws_root / "current.json").write_text(json.dumps({"active_version": "7.0.2"}), encoding="utf-8")
    (ws_root / "previous.json").write_text(json.dumps({"active_version": "7.0.1"}), encoding="utf-8")
    (ws_root / ".updates").mkdir(parents=True, exist_ok=True)
    (ws_root / ".updates" / "pending_update.json").write_text(
        json.dumps({"version": "7.0.3", "package_name": "keep_me.mpdelta"}), encoding="utf-8"
    )
    dl_dir = ws_root / ".updates" / "downloads"
    dl_dir.mkdir(parents=True, exist_ok=True)
    for name, ts in (("old1.mpupdate", 10), ("old2.mpupdate", 20), ("recent1.mpupdate", 30), ("keep_me.mpdelta", 5)):
        f = dl_dir / name
        f.write_bytes(b"pkg")
        os.utime(f, (ts, ts))

    stats = AppUpdateManager(ws_root).prune_old_versions(keep_backups=1, keep_downloads=1)
    assert stats["removed_apps"] == 2
    assert not (ws_root / "apps" / "6.8.0").exists()
    assert not (ws_root / "apps" / "6.9.0").exists()
    assert (ws_root / "apps" / "7.0.1").is_dir()
    assert (ws_root / "apps" / "7.0.2").is_dir()
    assert (ws_root / "apps" / "7.0.3").is_dir()
    assert (dl_dir / "keep_me.mpdelta").is_file()
    assert (dl_dir / "recent1.mpupdate").is_file()


def test_publish_release_to_mock_nas_atomic_and_preserves_db(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    blob = b"X" * 4096
    _build_synthetic_bundle(repo, "7.0.0", blob, "v7.0.0")
    _build_synthetic_bundle(repo, "7.0.1", blob, "v7.0.1")
    pb = pkg_mod.PackageBuilder(repo, version="7.0.1", bundle_local_config=False)
    pb.clean_and_prepare()
    pb.create_mpupdate_package(release_notes="Mock NAS publish")
    setup_file = repo / "release_artifacts" / "USBSoftManager_Setup_7.0.1.exe"
    setup_file.write_bytes(b"MZ-SETUP-7.0.1")

    nas_root = tmp_path / "mock_nas"
    nas_rel = nas_root / "release_update"
    nas_old = nas_root / "old"
    nas_rel.mkdir(parents=True)
    (nas_old / "release_update").mkdir(parents=True)
    (nas_root / "usb_check_history.db").write_bytes(b"KEEP-DB")

    # Seed old archives
    for fname, ts in (
        ("USBSoftManager-6.9.0.mpupdate", 100),
        ("USBSoftManager-7.0.0.mpupdate", 200),
        ("USBSoftManager-6.9.0_to_7.0.0.mpdelta", 150),
    ):
        fp = nas_rel / fname
        fp.write_bytes(b"old")
        os.utime(fp, (ts, ts))
    old_setup = nas_root / "USBSoftManager_Setup_7.0.0.exe"
    old_setup.write_bytes(b"old-setup")

    rc = nas_mod.publish_release(
        "7.0.1",
        nas_root,
        repo_root=repo,
        retain_prior_mpupdate=1,
        archive_retain_count=1,
        min_free_gb=0.0,
    )
    assert rc == 0
    assert (nas_root / "usb_check_history.db").read_bytes() == b"KEEP-DB"
    assert (nas_root / "USBSoftManager_Setup_7.0.1.exe").is_file()
    assert not (nas_root / "USBSoftManager_Setup_7.0.0.exe").exists()
    assert (nas_old / "USBSoftManager_Setup_7.0.0.exe").is_file()
    assert (nas_rel / "USBSoftManager-7.0.0.mpupdate").is_file()  # retained
    assert not (nas_rel / "USBSoftManager-6.9.0.mpupdate").exists()  # archived
    assert not (nas_rel / "USBSoftManager-6.9.0_to_7.0.0.mpdelta").exists()
    assert (nas_rel / "latest.json").is_file()
    live_cat = json.loads((nas_rel / "latest.json").read_text(encoding="utf-8"))
    assert live_cat["version"] == "7.0.1"
    assert compute_file_sha256(nas_rel / live_cat["package"]) == live_cat["sha256"]


def test_publish_release_prunes_local_old_builds_and_keeps_two_app_bases(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    blob = b"Z" * 2048
    for ver in ("6.9.0", "7.0.0", "7.0.1", "7.0.2"):
        _build_synthetic_bundle(repo, ver, blob, f"v{ver}")
    pb = pkg_mod.PackageBuilder(repo, version="7.0.2", bundle_local_config=False)
    pb.clean_and_prepare()
    pb.create_mpupdate_package(release_notes="Prune local test")
    (repo / "release_artifacts" / "USBSoftManager_Setup_7.0.2.exe").write_bytes(b"MZ-702")

    # Seed old local build outputs + redundant dist staging
    (repo / "release_update" / "USBSoftManager-7.0.0.mpupdate").write_bytes(b"old-mp")
    (repo / "release_update" / "USBSoftManager-6.9.0_to_7.0.0.mpdelta").write_bytes(b"old-d")
    (repo / "release_artifacts" / "USBSoftManager_Setup_7.0.0.exe").write_bytes(b"old-setup")
    dist_app = repo / "dist" / "USBSoftManager_App"
    dist_app.mkdir(parents=True, exist_ok=True)
    (dist_app / "dummy.bin").write_bytes(b"dup")
    (repo / "dist" / "USBSoftManager_Launcher.exe").write_bytes(b"dup-l")

    mock_nas = tmp_path / "mock_nas_local_prune"
    mock_nas.mkdir(parents=True, exist_ok=True)
    rc = nas_mod.publish_release("7.0.2", mock_nas, repo_root=repo, local_apps_retain=2, min_free_gb=0.0)
    assert rc == 0

    assert (repo / "apps" / "7.0.2").is_dir()
    assert (repo / "apps" / "7.0.1").is_dir()
    assert not (repo / "apps" / "7.0.0").exists()
    assert not (repo / "apps" / "6.9.0").exists()
    assert not (repo / "release_update" / "USBSoftManager-7.0.0.mpupdate").exists()
    assert not (repo / "release_update" / "USBSoftManager-6.9.0_to_7.0.0.mpdelta").exists()
    assert not (repo / "release_artifacts" / "USBSoftManager_Setup_7.0.0.exe").exists()
    assert (repo / "release_update" / "USBSoftManager-7.0.2.mpupdate").is_file()
    assert (repo / "release_artifacts" / "USBSoftManager_Setup_7.0.2.exe").is_file()
    assert not dist_app.exists()
    assert not (repo / "dist" / "USBSoftManager_Launcher.exe").exists()


def test_parse_wait_for_pid_and_relaunch_command(tmp_path: Path) -> None:
    pid, rest = launcher_mod.parse_wait_for_pid_args(["--wait-for-pid", "1234", "--foreground"])
    assert pid == 1234
    assert rest == ["--foreground"]
    pid2, rest2 = launcher_mod.parse_wait_for_pid_args(["--wait-for-pid=5678", "--wait"])
    assert pid2 == 5678
    assert rest2 == ["--wait"]

    (tmp_path / LAUNCHER_EXE_NAME).write_bytes(b"MZ")
    cmd = resolve_relaunch_command(tmp_path, 9999)
    assert cmd == [str((tmp_path / LAUNCHER_EXE_NAME).resolve()), "--wait-for-pid", "9999"]
