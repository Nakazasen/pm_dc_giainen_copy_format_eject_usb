"""Application update staging, single-pass verification, health-check, mutex, and rollback manager.

Policy: HASH_ONLY_LAN
- Supports full .mpupdate and differential .mpdelta packages (delta_meta.json).
- Reuses unchanged base files via NTFS hardlinks (os.link -> shutil.copy2 fallback).
- Verifies manifest SHA-256 and sizes strictly ONCE in .staging/<ver> before promotion.
- Guards staging/activation with a per-install-root Windows Named Mutex + in-process guard.
- Self-syncs root USBSoftManager_Launcher.exe safely via .new -> .old swap with rollback.
- Defers heavy old version/backup/download pruning to background cleanup after restart.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, Optional, Set

from core import config as app_config
from services.update_delivery import (
    atomic_replace_with_retry,
    is_version_greater,
    parse_version_tuple,
)
from services.update_security import (
    SafeArchiveExtractor,
    UpdateSecurityError,
    compute_file_sha256,
    is_safe_relative_path,
    link_or_copy_file,
    verify_manifest_integrity,
)

logger = logging.getLogger("app_updates")

LAUNCHER_EXE_NAME = "USBSoftManager_Launcher.exe"
APP_EXE_NAME = "USBSoftManager_App.exe"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

_IN_PROCESS_UPDATE_LOCK = threading.Lock()
_IN_PROCESS_ACTIVE_KEYS: set[str] = set()


class AppUpdateError(Exception):
    """Raised when update staging, verification, health-check, or activation fails."""


def sync_root_launcher_executable(
    install_root: Path,
    app_dir: Path,
    *,
    create_if_missing: bool = False,
) -> bool:
    """Atomically upgrade root USBSoftManager_Launcher.exe from apps/<ver>/launcher/ on SHA mismatch."""
    root = Path(install_root).resolve()
    bundled = Path(app_dir).resolve() / "launcher" / LAUNCHER_EXE_NAME
    root_exe = root / LAUNCHER_EXE_NAME
    if not bundled.is_file():
        return False
    if not root_exe.is_file() and not create_if_missing:
        return False

    bundled_sha = compute_file_sha256(bundled)
    if root_exe.is_file() and compute_file_sha256(root_exe) == bundled_sha:
        return False

    tmp_new = root / f"{LAUNCHER_EXE_NAME}.new"
    backup_old = root / f"{LAUNCHER_EXE_NAME}.old"
    if backup_old.exists():
        try:
            backup_old.unlink()
        except OSError:
            backup_old = root / f"{LAUNCHER_EXE_NAME}.old.{os.getpid()}"

    moved_old = False
    try:
        shutil.copy2(bundled, tmp_new)
        if compute_file_sha256(tmp_new) != bundled_sha:
            raise RuntimeError("Launcher staging SHA-256 verification failed.")
        if root_exe.exists():
            os.replace(str(root_exe), str(backup_old))
            moved_old = True
        os.replace(str(tmp_new), str(root_exe))
        if compute_file_sha256(root_exe) != bundled_sha:
            raise RuntimeError("Installed launcher SHA-256 mismatch after replace.")
    except Exception:
        try:
            if moved_old and backup_old.is_file():
                os.replace(str(backup_old), str(root_exe))
        except OSError:
            pass
        try:
            tmp_new.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    try:
        if backup_old.exists():
            backup_old.unlink(missing_ok=True)
    except OSError:
        pass
    logger.info("Synchronized root %s (%s).", LAUNCHER_EXE_NAME, bundled_sha[:12])
    return True


def _compute_mutex_key(install_root: Path) -> str:
    norm_root = str(Path(install_root).resolve()).lower()
    digest = hashlib.sha256(norm_root.encode("utf-8")).hexdigest()[:16]
    return f"Local\\USBSoftManager_Update_{digest}"


@contextmanager
def _acquire_install_root_mutex(install_root: Path, timeout_ms: int = 15_000) -> Iterator[None]:
    """Serialize update operations on the same install root across threads and processes."""
    lock_key = _compute_mutex_key(install_root)
    with _IN_PROCESS_UPDATE_LOCK:
        if lock_key in _IN_PROCESS_ACTIVE_KEYS:
            raise AppUpdateError("Đang có một tiến trình cập nhật khác chạy trên cùng thư mục cài đặt.")
        _IN_PROCESS_ACTIVE_KEYS.add(lock_key)

    handle = None
    kernel32 = None
    lock_file: Optional[Path] = None
    try:
        if sys.platform == "win32":
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
            kernel32.CreateMutexW.restype = wintypes.HANDLE
            kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            kernel32.WaitForSingleObject.restype = wintypes.DWORD
            kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
            kernel32.ReleaseMutex.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL

            handle = kernel32.CreateMutexW(None, False, lock_key)
            if handle:
                wait_res = kernel32.WaitForSingleObject(handle, int(timeout_ms))
                if wait_res not in (0x00000000, 0x00000080):  # WAIT_OBJECT_0 / WAIT_ABANDONED
                    kernel32.CloseHandle(handle)
                    handle = None
                    raise AppUpdateError("Hết thời gian chờ tiến trình cập nhật khác kết thúc.")
        else:
            lock_dir = Path(install_root).resolve() / ".updates"
            lock_dir.mkdir(parents=True, exist_ok=True)
            digest = lock_key.rsplit("_", 1)[-1]
            cand = lock_dir / f"update_{digest}.lock"
            fd = os.open(str(cand), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            lock_file = cand
        yield
    except FileExistsError as exc:
        raise AppUpdateError("Hết thời gian chờ tiến trình cập nhật khác kết thúc.") from exc
    finally:
        if handle and kernel32 is not None:
            try:
                kernel32.ReleaseMutex(handle)
            except Exception:
                pass
            try:
                kernel32.CloseHandle(handle)
            except Exception:
                pass
        if lock_file is not None:
            try:
                lock_file.unlink(missing_ok=True)
            except OSError:
                pass
        with _IN_PROCESS_UPDATE_LOCK:
            _IN_PROCESS_ACTIVE_KEYS.discard(lock_key)


class AppUpdateManager:
    """Manages staging, single-pass manifest verification, health checks, activation, and rollback."""

    def __init__(self, install_root: Path) -> None:
        self.install_root = Path(install_root).resolve()
        self.staging_dir = self.install_root / ".staging"
        self.apps_dir = self.install_root / "apps"
        self.backups_dir = self.install_root / "backups"
        self.downloads_dir = self.install_root / ".updates" / "downloads"
        self.current_json_path = self.install_root / "current.json"
        self.previous_json_path = self.install_root / "previous.json"
        self.release_json_path = self.install_root / "release.json"

    def get_current_state(self) -> Dict[str, Any]:
        """Read current.json pointer, falling back to release.json or APP_VERSION."""
        if self.current_json_path.is_file():
            try:
                data = json.loads(self.current_json_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except Exception as exc:
                logger.error("Failed to read current.json: %s", exc)

        if self.release_json_path.is_file():
            try:
                data = json.loads(self.release_json_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    ver = str(data.get("version") or app_config.APP_VERSION)
                    return {
                        "active_version": ver,
                        "entrypoint": f"apps/{ver}/{APP_EXE_NAME}",
                        "manifest_sha256": "",
                    }
            except Exception:
                pass

        ver = app_config.APP_VERSION
        return {
            "active_version": ver,
            "entrypoint": f"apps/{ver}/{APP_EXE_NAME}",
            "manifest_sha256": "",
        }

    def get_active_version(self) -> str:
        return str(self.get_current_state().get("active_version") or app_config.APP_VERSION)

    def get_current_database_schema(self) -> int:
        current_ver = self.get_active_version()
        manifest_path = self.apps_dir / current_ver / "manifest.json"
        if manifest_path.is_file():
            try:
                m = json.loads(manifest_path.read_text(encoding="utf-8"))
                return int(m.get("database_schema", 1))
            except Exception:
                pass
        return 1

    def clean_staging_cache(self) -> None:
        """Synchronously clear temporary .staging directories."""
        if self.staging_dir.is_dir():
            for child in list(self.staging_dir.iterdir()):
                try:
                    if child.is_dir():
                        shutil.rmtree(child, ignore_errors=True)
                    else:
                        child.unlink(missing_ok=True)
                except OSError:
                    pass

    def install_update_package(
        self,
        package_path: Path,
        allow_same_version: bool = False,
    ) -> Dict[str, Any]:
        """Install a .mpdelta or .mpupdate archive under the install-root mutex."""
        with _acquire_install_root_mutex(self.install_root, timeout_ms=15_000):
            return self._install_update_package_locked(
                package_path=package_path,
                allow_same_version=allow_same_version,
            )

    def _install_update_package_locked(
        self,
        package_path: Path,
        allow_same_version: bool = False,
    ) -> Dict[str, Any]:
        pkg = Path(package_path).resolve()
        if not pkg.is_file():
            raise FileNotFoundError(f"Update package not found: {pkg}")

        current_ver = self.get_active_version()
        current_schema = self.get_current_database_schema()
        is_delta_pkg = False
        delta_base_version = ""
        delta_files_set: set[str] = set()

        try:
            with zipfile.ZipFile(pkg, "r") as zf:
                namelist = zf.namelist()
                if "manifest.json" not in namelist:
                    raise AppUpdateError("Package is missing required 'manifest.json' at root.")
                manifest_data = json.loads(zf.read("manifest.json").decode("utf-8"))
                manifest_files = manifest_data.get("files")
                if not isinstance(manifest_files, dict):
                    raise AppUpdateError("Manifest 'files' field must be a dictionary.")

                manifest_keys = [k.replace("\\", "/") for k in manifest_files.keys()]
                manifest_keys_set = set(manifest_keys)

                if "delta_meta.json" in namelist:
                    is_delta_pkg = True
                    delta_meta = json.loads(zf.read("delta_meta.json").decode("utf-8"))
                    if not isinstance(delta_meta, dict) or delta_meta.get("package_type") != "delta":
                        raise AppUpdateError("Invalid delta_meta.json in delta package.")
                    delta_base_version = str(delta_meta.get("base_version") or "").strip()
                    raw_delta_files = delta_meta.get("delta_files")
                    if not delta_base_version or not isinstance(raw_delta_files, list):
                        raise AppUpdateError("Delta package missing 'base_version' or 'delta_files'.")
                    for df in raw_delta_files:
                        if not isinstance(df, str) or not is_safe_relative_path(df):
                            raise AppUpdateError(f"Unsafe path in delta_files: '{df}'")
                        norm_df = df.replace("\\", "/")
                        if norm_df not in manifest_keys_set:
                            raise AppUpdateError(f"Delta file '{norm_df}' not declared in manifest.json.")
                        delta_files_set.add(norm_df)

                    base_app_dir = self.apps_dir / delta_base_version
                    if not (base_app_dir / "manifest.json").is_file():
                        raise AppUpdateError(
                            f"Delta base version '{delta_base_version}' missing at {base_app_dir}."
                        )

                    archive_non_dirs = [
                        m.filename.replace("\\", "/")
                        for m in zf.infolist()
                        if not m.is_dir() and m.filename not in ("manifest.json", "delta_meta.json")
                    ]
                    archive_set = set(archive_non_dirs)
                    for df in delta_files_set:
                        if df not in archive_set:
                            raise AppUpdateError(f"Delta archive missing declared file: '{df}'")
                    for a_file in archive_non_dirs:
                        if a_file not in delta_files_set:
                            raise AppUpdateError(f"Delta archive has undeclared file: '{a_file}'")
                else:
                    archive_non_dirs = [
                        m.filename.replace("\\", "/")
                        for m in zf.infolist()
                        if not m.is_dir() and m.filename != "manifest.json"
                    ]
                    archive_set = set(archive_non_dirs)
                    for k in manifest_keys:
                        if k not in archive_set:
                            raise AppUpdateError(f"Archive missing declared file: '{k}'")
                    for a_file in archive_non_dirs:
                        if a_file not in manifest_keys_set:
                            raise AppUpdateError(f"Archive has undeclared file: '{a_file}'")
        except AppUpdateError:
            raise
        except Exception as exc:
            raise AppUpdateError(f"Cannot read or validate manifest from archive: {exc}") from exc

        target_version = manifest_data.get("version")
        if not target_version or not isinstance(target_version, str):
            raise AppUpdateError("Manifest missing valid target version.")
        if not allow_same_version and not is_version_greater(target_version, current_ver):
            raise AppUpdateError(
                f"Target version ({target_version}) is not newer than current ({current_ver})."
            )

        min_app_ver = manifest_data.get("min_app_version")
        if min_app_ver and parse_version_tuple(current_ver) < parse_version_tuple(str(min_app_ver)):
            raise AppUpdateError(
                f"Current version {current_ver} is below required minimum {min_app_ver}."
            )

        target_schema = manifest_data.get("database_schema", 1)
        if isinstance(target_schema, int) and target_schema < current_schema:
            raise AppUpdateError(
                f"Cannot downgrade database schema from {current_schema} to {target_schema}."
            )

        health_cmd = manifest_data.get("health_check")
        if health_cmd != "--health-check":
            raise AppUpdateError(
                f"Invalid health_check command '{health_cmd}'. Must be '--health-check'."
            )

        entrypoint = str(manifest_data.get("entrypoint") or APP_EXE_NAME)
        if not is_safe_relative_path(entrypoint):
            raise AppUpdateError(f"Unsafe entrypoint specified in manifest: '{entrypoint}'")

        self.staging_dir.mkdir(parents=True, exist_ok=True)
        staged_target = self.staging_dir / target_version
        if staged_target.exists():
            shutil.rmtree(staged_target, ignore_errors=True)
        staged_target.mkdir(parents=True, exist_ok=True)

        if is_delta_pkg:
            base_app_dir = (self.apps_dir / delta_base_version).resolve()
            staged_resolved = staged_target.resolve()
            hardlinked_count = 0
            copied_count = 0
            try:
                for rel_k in manifest_keys:
                    if rel_k in delta_files_set:
                        continue
                    src_f = (base_app_dir / rel_k).resolve()
                    src_f.relative_to(base_app_dir)
                    if not src_f.is_file():
                        raise AppUpdateError(f"Missing unchanged base file '{rel_k}' in {base_app_dir}")
                    dst_f = (staged_target / rel_k).resolve()
                    dst_f.relative_to(staged_resolved)
                    if link_or_copy_file(src_f, dst_f):
                        hardlinked_count += 1
                    else:
                        copied_count += 1
                logger.info(
                    "Staged unchanged base files from v%s (hardlinked=%d, copied=%d)",
                    delta_base_version,
                    hardlinked_count,
                    copied_count,
                )
            except Exception as exc:
                shutil.rmtree(staged_target, ignore_errors=True)
                if isinstance(exc, AppUpdateError):
                    raise
                raise AppUpdateError(f"Failed linking unchanged base files: {exc}") from exc

        extractor = SafeArchiveExtractor()
        try:
            extractor.extract_all(pkg, staged_target)
            if is_delta_pkg:
                (staged_target / "delta_meta.json").unlink(missing_ok=True)
        except UpdateSecurityError as exc:
            shutil.rmtree(staged_target, ignore_errors=True)
            raise AppUpdateError(f"Security violation during extraction: {exc}") from exc

        # Verify 100% of manifest files strictly ONCE in staging before promotion
        is_intact, reason = verify_manifest_integrity(manifest_data, staged_target)
        if not is_intact:
            shutil.rmtree(staged_target, ignore_errors=True)
            raise AppUpdateError(f"Manifest integrity verification failed: {reason}")

        manifest_sha256 = compute_file_sha256(staged_target / "manifest.json")
        return self.activate_staged_update(
            target_version=target_version,
            verify=False,
            _preverified_manifest_data=manifest_data,
            _preverified_manifest_sha256=manifest_sha256,
        )

    def activate_staged_update(
        self,
        target_version: str,
        verify: bool = True,
        _preverified_manifest_data: Optional[Dict[str, Any]] = None,
        _preverified_manifest_sha256: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Promote .staging/<target_version> -> apps/<target_version>, health-check, and activate."""
        staged_target = self.staging_dir / target_version
        manifest_path_staged = staged_target / "manifest.json"
        manifest_data = _preverified_manifest_data
        if manifest_data is None:
            if not manifest_path_staged.is_file():
                raise AppUpdateError(f"Staged manifest missing: {manifest_path_staged}")
            manifest_data = json.loads(manifest_path_staged.read_text(encoding="utf-8"))

        entrypoint = str(manifest_data.get("entrypoint") or APP_EXE_NAME)
        if not is_safe_relative_path(entrypoint):
            raise AppUpdateError(f"Unsafe entrypoint specified in manifest: '{entrypoint}'")

        if verify:
            is_intact, reason = verify_manifest_integrity(manifest_data, staged_target)
            if not is_intact:
                shutil.rmtree(staged_target, ignore_errors=True)
                raise AppUpdateError(f"Manifest integrity verification failed: {reason}")

        manifest_sha256 = _preverified_manifest_sha256 or compute_file_sha256(manifest_path_staged)

        self.apps_dir.mkdir(parents=True, exist_ok=True)
        final_app_dir = self.apps_dir / target_version
        if final_app_dir.exists():
            shutil.rmtree(final_app_dir, ignore_errors=True)

        try:
            os.replace(str(staged_target), str(final_app_dir))
        except OSError:
            try:
                shutil.move(str(staged_target), str(final_app_dir))
            except Exception as exc:
                shutil.rmtree(staged_target, ignore_errors=True)
                raise AppUpdateError(f"Failed promoting staged files to apps/: {exc}") from exc

        if not self._run_health_check(final_app_dir, entrypoint):
            shutil.rmtree(final_app_dir, ignore_errors=True)
            raise AppUpdateError(f"Health check failed for version {target_version}. Aborting update.")

        self._backup_runtime_data(target_version)
        self._activate_version_atomically(
            target_version=target_version,
            entrypoint=f"apps/{target_version}/{entrypoint}",
            manifest_sha256=manifest_sha256,
        )

        try:
            sync_root_launcher_executable(
                self.install_root,
                final_app_dir,
                create_if_missing=getattr(sys, "frozen", False),
            )
        except Exception as sync_exc:
            logger.warning("Root launcher self-sync skipped safely: %s", sync_exc)

        self.clean_staging_cache()
        return {
            "version": target_version,
            "manifest_sha256": manifest_sha256,
            "installed_at": datetime.now(timezone.utc).isoformat() + "Z",
            "entrypoint": f"apps/{target_version}/{entrypoint}",
        }

    def _run_health_check(self, app_dir: Path, entrypoint: str) -> bool:
        entry_file = app_dir / entrypoint
        if not entry_file.is_file():
            logger.error("Health check entrypoint missing: %s", entry_file)
            return False

        with tempfile.TemporaryDirectory() as isolated_dir:
            env = os.environ.copy()
            env["LOCALAPPDATA"] = isolated_dir
            env["APPDATA"] = isolated_dir
            env["PYTHONPATH"] = str(app_dir)
            env["PYTHONIOENCODING"] = "utf-8"
            cmd = (
                [str(entry_file), "--health-check"]
                if entry_file.suffix.lower() == ".exe"
                else [sys.executable, str(entry_file), "--health-check"]
            )
            run_kwargs: Dict[str, Any] = {
                "cwd": str(app_dir),
                "env": env,
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.PIPE,
                "text": True,
                "encoding": "utf-8",
                "errors": "replace",
                "timeout": 60,
            }
            if sys.platform == "win32":
                run_kwargs["creationflags"] = CREATE_NO_WINDOW
            try:
                res = subprocess.run(cmd, **run_kwargs)
                if res.returncode == 0:
                    return True
                logger.error("Health check exited %d: %s %s", res.returncode, res.stdout, res.stderr)
                return False
            except Exception as exc:
                logger.error("Health check execution failed: %s", exc)
                return False

    def _backup_runtime_data(self, target_version: str) -> None:
        backup_folder = self.backups_dir / f"before-{target_version}"
        backup_folder.mkdir(parents=True, exist_ok=True)
        inventory: Dict[str, Any] = {
            "created_at": datetime.now(timezone.utc).isoformat() + "Z",
            "target_version": target_version,
            "files": {},
        }

        candidates: list[Path] = []
        local_hist = Path(app_config.LOCAL_HISTORY_DB)
        if local_hist.is_file():
            candidates.append(local_hist)
        for s_dir in (self.install_root, self.install_root / "data"):
            if not s_dir.is_dir():
                continue
            for pat in ("*.db", "*.sqlite", "*.sqlite3"):
                candidates.extend(p for p in s_dir.glob(pat) if p.is_file())

        seen: set[str] = set()
        for db_file in candidates:
            norm = os.path.normcase(str(db_file.resolve()))
            if norm in seen:
                continue
            seen.add(norm)
            try:
                dest_name = f"appdata_{db_file.name}" if db_file == local_hist else (
                    db_file.relative_to(self.install_root).as_posix().replace("/", "_")
                )
            except ValueError:
                dest_name = f"ext_{db_file.name}"
            dest = backup_folder / dest_name
            try:
                shutil.copy2(db_file, dest)
                inventory["files"][dest_name] = {
                    "source_path": str(db_file),
                    "sha256": compute_file_sha256(dest),
                    "size": dest.stat().st_size,
                }
            except OSError as exc:
                logger.warning("Could not back up %s: %s", db_file, exc)

        (backup_folder / "backup.json").write_text(json.dumps(inventory, indent=2), encoding="utf-8")

    def _activate_version_atomically(
        self,
        target_version: str,
        entrypoint: str,
        manifest_sha256: str,
    ) -> None:
        if self.current_json_path.is_file():
            tmp_prev = self.previous_json_path.with_suffix(".tmp")
            shutil.copy2(self.current_json_path, tmp_prev)
            atomic_replace_with_retry(tmp_prev, self.previous_json_path)

        new_state = {
            "active_version": target_version,
            "entrypoint": entrypoint,
            "manifest_sha256": manifest_sha256,
            "updated_at": datetime.now(timezone.utc).isoformat() + "Z",
        }
        tmp_curr = self.current_json_path.with_suffix(".tmp")
        tmp_curr.write_text(json.dumps(new_state, indent=2), encoding="utf-8")
        atomic_replace_with_retry(tmp_curr, self.current_json_path)

    def rollback_activation(self) -> bool:
        """Atomically swap current.json back to previous.json after verifying manifest SHA-256."""
        if not self.previous_json_path.is_file():
            return False
        try:
            prev_data = json.loads(self.previous_json_path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.error("Failed reading previous.json: %s", exc)
            return False

        prev_version = str(prev_data.get("active_version") or "").strip()
        prev_entry = str(prev_data.get("entrypoint") or "").strip()
        expected_manifest_sha = str(prev_data.get("manifest_sha256") or "").lower()
        if not prev_version or not prev_entry:
            return False

        entry_path = self.install_root / prev_entry
        if not entry_path.is_file():
            return False

        manifest_path = self.apps_dir / prev_version / "manifest.json"
        if manifest_path.is_file() and expected_manifest_sha:
            if compute_file_sha256(manifest_path) != expected_manifest_sha:
                return False

        old_current = self.get_current_state()
        tmp_curr = self.current_json_path.with_suffix(".tmp")
        tmp_curr.write_text(json.dumps(prev_data, indent=2), encoding="utf-8")
        atomic_replace_with_retry(tmp_curr, self.current_json_path)

        tmp_prev = self.previous_json_path.with_suffix(".tmp")
        tmp_prev.write_text(json.dumps(old_current, indent=2), encoding="utf-8")
        atomic_replace_with_retry(tmp_prev, self.previous_json_path)
        return True

    def prune_old_versions(
        self,
        keep_versions: Optional[Set[str]] = None,
        keep_backups: int = 3,
        keep_downloads: int = 2,
    ) -> Dict[str, int]:
        """Remove obsolete apps/, old downloads, and old backups while protecting active/previous/pending."""
        protected: Set[str] = set(keep_versions or set())
        protected.add(self.get_active_version())
        if app_config.CURRENT_VERSION:
            protected.add(app_config.CURRENT_VERSION)

        if self.previous_json_path.is_file():
            try:
                prev_data = json.loads(self.previous_json_path.read_text(encoding="utf-8"))
                prev_ver = str(prev_data.get("active_version") or "").strip()
                if prev_ver:
                    protected.add(prev_ver)
            except Exception:
                pass

        pending_pkg_names: Set[str] = set()
        pending_file = self.install_root / ".updates" / "pending_update.json"
        if pending_file.is_file():
            try:
                pend = json.loads(pending_file.read_text(encoding="utf-8"))
                p_ver = str(pend.get("version") or "").strip()
                if p_ver:
                    protected.add(p_ver)
                for key in ("package_name", "fallback_package_name"):
                    val = str(pend.get(key) or "").strip()
                    if val:
                        pending_pkg_names.add(val)
            except Exception:
                pass

        removed_apps = 0
        if self.apps_dir.is_dir():
            for sub in list(self.apps_dir.iterdir()):
                if not sub.is_dir() or sub.name in protected:
                    continue
                try:
                    shutil.rmtree(sub)
                    removed_apps += 1
                except OSError as exc:
                    logger.debug("Skipping prune for locked dir %s: %s", sub, exc)

        removed_downloads = 0
        if self.downloads_dir.is_dir():
            dl_files = [
                f for f in self.downloads_dir.iterdir()
                if f.is_file() and f.name not in pending_pkg_names
            ]
            dl_files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            for obsolete in dl_files[max(0, keep_downloads):]:
                try:
                    obsolete.unlink(missing_ok=True)
                    removed_downloads += 1
                except OSError:
                    pass

        removed_backups = 0
        if self.backups_dir.is_dir():
            b_dirs = [d for d in self.backups_dir.iterdir() if d.is_dir()]
            b_dirs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            for obsolete in b_dirs[max(0, keep_backups):]:
                try:
                    shutil.rmtree(obsolete)
                    removed_backups += 1
                except OSError:
                    pass

        return {
            "removed_apps": removed_apps,
            "removed_downloads": removed_downloads,
            "removed_backups": removed_backups,
        }
