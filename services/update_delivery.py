"""Update delivery service for USB Software Manager (LAN SMB / HTTP + delta selection).

Policy: HASH_ONLY_LAN
- Reads update sources with ascending precedence:
  bundled default -> local config.local.json fallbacks -> explicit update_sources.json overrides.
- Probes each LAN SMB folder source inside a worker thread with timeout >= 3.5s.
- Validates latest.json catalog and selects .mpdelta when base manifest exists locally.
- Downloads to a unique .part file, verifies size and SHA-256, then atomically renames.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sys
import threading
import time
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core import config as app_config
from services.update_security import (
    CHUNK_SIZE_BYTES,
    compute_file_sha256,
    is_safe_relative_path,
)

logger = logging.getLogger("update_delivery")


def atomic_replace_with_retry(
    src: Path,
    dst: Path,
    *,
    retries: int = 8,
    base_delay: float = 0.15,
) -> None:
    """Replace dst with src, retrying transient Windows sharing or AV locks."""
    attempts = max(1, int(retries))
    last_exc: Optional[OSError] = None
    for idx in range(attempts):
        try:
            os.replace(str(src), str(dst))
            return
        except OSError as exc:
            winerr = getattr(exc, "winerror", None)
            is_retryable = isinstance(exc, PermissionError) or winerr in (5, 32, 33)
            if not is_retryable or idx >= attempts - 1:
                raise
            last_exc = exc
            time.sleep(base_delay * (idx + 1))
    if last_exc is not None:
        raise last_exc


def copy_file_with_retry(
    src: Path,
    dst: Path,
    *,
    retries: int = 5,
    base_delay: float = 0.2,
) -> None:
    """Copy src to dst with retry for transient SMB/AV locks."""
    attempts = max(1, int(retries))
    last_exc: Optional[OSError] = None
    for idx in range(attempts):
        try:
            shutil.copy2(str(src), str(dst))
            return
        except OSError as exc:
            winerr = getattr(exc, "winerror", None)
            is_retryable = isinstance(exc, PermissionError) or winerr in (5, 32, 33, 53, 64)
            if not is_retryable or idx >= attempts - 1:
                raise
            last_exc = exc
            time.sleep(base_delay * (idx + 1))
    if last_exc is not None:
        raise last_exc


def _cleanup_stale_part_files(cache_dir: Path, max_age_sec: float = 3600.0) -> None:
    try:
        now = time.time()
        for item in cache_dir.glob("*.part"):
            try:
                if item.is_file() and (now - item.stat().st_mtime) >= max_age_sec:
                    item.unlink(missing_ok=True)
            except OSError:
                pass
    except OSError:
        pass


class UpdateDeliveryError(Exception):
    """Raised when update discovery, catalog parsing, or download fails."""


@dataclass
class UpdateCandidate:
    """Validated update candidate discovered from a latest.json catalog."""

    version: str
    package_name: str
    package_sha256: str
    package_size: int
    release_notes: str
    channel: str = "stable"
    min_app_version: Optional[str] = None
    min_launcher_version: Optional[str] = None
    database_schema: Optional[int] = None
    source_location: str = ""
    local_cached_package: Optional[Path] = None
    is_delta: bool = False
    base_version: Optional[str] = None
    changed_files: int = 0
    fallback_package_name: Optional[str] = None
    fallback_package_sha256: Optional[str] = None
    fallback_package_size: Optional[int] = None


def parse_version_tuple(v_str: str) -> Tuple[int, ...]:
    """Parse a semantic/dotted version string into an integer tuple."""
    if not v_str or not isinstance(v_str, str):
        return (0,)
    clean = re.sub(r"[^\d.]", "", v_str.strip())
    if not clean:
        return (0,)
    try:
        parts = tuple(int(p) for p in clean.split(".") if p)
        return parts or (0,)
    except ValueError:
        return (0,)


def is_version_greater(candidate_ver: str, current_ver: str) -> bool:
    """Return True when candidate_ver is strictly greater than current_ver (zero-padded)."""
    t1 = list(parse_version_tuple(candidate_ver))
    t2 = list(parse_version_tuple(current_ver))
    max_len = max(len(t1), len(t2))
    t1.extend([0] * (max_len - len(t1)))
    t2.extend([0] * (max_len - len(t2)))
    return tuple(t1) > tuple(t2)


def _dedupe_sources(sources: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    result: List[Dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for src in sources:
        if not isinstance(src, dict):
            continue
        src_type = str(src.get("type") or "folder").strip().lower()
        location = str(src.get("location") or "").strip()
        if not location:
            continue
        key = (src_type, location.rstrip("\\/").lower())
        if key in seen:
            continue
        seen.add(key)
        entry = dict(src)
        entry["type"] = src_type
        entry["location"] = location
        result.append(entry)
    return result


class UpdateDeliveryService:
    """Discovers, validates, and atomically caches .mpdelta/.mpupdate packages."""

    def __init__(
        self,
        install_root: Path,
        current_version: Optional[str] = None,
        programdata_dir: Optional[Path] = None,
        smb_probe_timeout_sec: float = 4.5,
    ) -> None:
        self.install_root = Path(install_root).resolve()
        self.current_version = str(current_version or app_config.CURRENT_VERSION).strip()
        self.smb_probe_timeout_sec = max(3.5, float(smb_probe_timeout_sec))
        self.programdata_dir = (
            Path(programdata_dir).resolve()
            if programdata_dir
            else Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "USB_Soft_Manager"
        )
        self.cache_dir = self.install_root / ".updates" / "downloads"
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _dynamic_config_sources(self) -> List[Dict[str, Any]]:
        """Derive LAN release_update folder candidates from local config.local.json settings."""
        dynamic: List[Dict[str, Any]] = []
        shared_dir = str(app_config.SHARED_APP_DATA_DIR or "").strip()
        if shared_dir:
            dynamic.append({
                "id": "config_shared_release_update",
                "type": "folder",
                "location": str(Path(shared_dir) / "release_update"),
                "enabled": True,
            })
        for folder in list(app_config.UPDATE_FOLDERS or []):
            clean = str(folder).strip()
            if not clean:
                continue
            dynamic.append({
                "id": "config_update_folder",
                "type": "folder",
                "location": clean,
                "enabled": True,
            })
            if not clean.rstrip("\\/").lower().endswith("release_update"):
                dynamic.append({
                    "id": "config_update_folder_sub",
                    "type": "folder",
                    "location": str(Path(clean) / "release_update"),
                    "enabled": True,
                })
        return dynamic

    def load_sources_configuration(self) -> Dict[str, Any]:
        """Load update source config with explicit override precedence."""
        config: Dict[str, Any] = {
            "schema": 1,
            "startup_check": True,
            "auto_download": True,
            "sources": [],
        }

        default_candidates: List[Path] = [
            self.install_root / "update_sources.default.json",
            self.install_root / "apps" / self.current_version / "update_sources.default.json",
        ]
        if getattr(sys, "frozen", False):
            exe_dir = Path(sys.executable).resolve().parent
            default_candidates.append(exe_dir / "update_sources.default.json")
            meipass = getattr(sys, "_MEIPASS", None)
            if meipass:
                default_candidates.append(Path(meipass) / "update_sources.default.json")

        for default_file in default_candidates:
            if default_file.is_file():
                try:
                    data = json.loads(default_file.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        config.update(data)
                        break
                except Exception as exc:
                    logger.warning("Could not read bundled sources %s: %s", default_file, exc)

        base_sources: List[Dict[str, Any]] = list(config.get("sources") or [])
        base_sources.extend(self._dynamic_config_sources())

        override_applied = False
        override_sources: List[Dict[str, Any]] = []
        override_candidates = [
            self.install_root / "apps" / self.current_version / "update_sources.json",
            self.install_root / "update_sources.json",
            self.programdata_dir / "update_sources.json",
        ]
        for ov_file in override_candidates:
            if not ov_file.is_file():
                continue
            try:
                data = json.loads(ov_file.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    continue
                for k, v in data.items():
                    if k != "sources":
                        config[k] = v
                if "sources" in data and isinstance(data["sources"], list):
                    override_applied = True
                    override_sources = list(data["sources"]) + override_sources
            except Exception as exc:
                logger.warning("Could not read override sources %s: %s", ov_file, exc)

        combined = (override_sources + base_sources) if override_applied else base_sources
        config["sources"] = _dedupe_sources(combined)
        return config

    def check_for_updates(self) -> Optional[UpdateCandidate]:
        """Query enabled update sources and return highest candidate newer than current_version."""
        cfg = self.load_sources_configuration()
        best_candidate: Optional[UpdateCandidate] = None

        for src in cfg.get("sources") or []:
            if not isinstance(src, dict) or not src.get("enabled", True):
                continue
            src_type = str(src.get("type") or "folder").strip().lower()
            location = str(src.get("location") or "").strip()
            if not location:
                continue
            try:
                candidate = self._inspect_source_with_timeout(src_type, location)
                if candidate and is_version_greater(candidate.version, self.current_version):
                    if best_candidate is None or is_version_greater(
                        candidate.version, best_candidate.version
                    ):
                        best_candidate = candidate
            except Exception as exc:
                logger.warning("Failed inspecting update source '%s': %s", location, exc)

        return best_candidate

    def _inspect_source_with_timeout(self, src_type: str, location: str) -> Optional[UpdateCandidate]:
        if src_type == "folder":
            pool = ThreadPoolExecutor(max_workers=1)
            fut = pool.submit(self._inspect_source, src_type, location)
            try:
                return fut.result(timeout=self.smb_probe_timeout_sec)
            except FuturesTimeout:
                logger.warning("Timed out probing LAN update source after %.1fs: %s", self.smb_probe_timeout_sec, location)
                return None
            finally:
                pool.shutdown(wait=False)
        return self._inspect_source(src_type, location)

    def _inspect_source(self, src_type: str, location: str) -> Optional[UpdateCandidate]:
        if src_type == "folder":
            folder_path = Path(location)
            if not folder_path.is_dir():
                return None
            latest_file = folder_path / "latest.json"
            if not latest_file.is_file():
                return None
            try:
                catalog_data = json.loads(latest_file.read_text(encoding="utf-8"))
            except Exception as exc:
                logger.warning("Could not parse %s: %s", latest_file, exc)
                return None
            return self._parse_catalog_data(catalog_data, source_location=location)

        if src_type in ("http", "https"):
            url = location.rstrip("/") + "/latest.json"
            req = urllib.request.Request(url, headers={"User-Agent": "USBSoftManager_UpdateClient/1.0"})
            try:
                with urllib.request.urlopen(req, timeout=10) as response:
                    if getattr(response, "status", 200) == 200:
                        catalog_data = json.loads(response.read().decode("utf-8"))
                        return self._parse_catalog_data(catalog_data, source_location=location)
            except Exception as exc:
                logger.debug("Could not fetch latest.json from %s: %s", url, exc)
            return None

        logger.warning("Unsupported update source type: %s", src_type)
        return None

    def _parse_catalog_data(
        self, catalog_data: Dict[str, Any], source_location: str
    ) -> Optional[UpdateCandidate]:
        if not isinstance(catalog_data, dict):
            raise UpdateDeliveryError("Invalid catalog format: root must be a JSON object.")

        schema = catalog_data.get("schema")
        if schema is None or not isinstance(schema, int):
            raise UpdateDeliveryError(f"Catalog missing valid 'schema' integer (got: {schema})")

        channel = str(catalog_data.get("channel") or "stable")
        version = catalog_data.get("version")
        if not version or not isinstance(version, str):
            raise UpdateDeliveryError("Catalog missing valid 'version' string.")

        pkg_name = catalog_data.get("package") or catalog_data.get("package_name")
        if not pkg_name or not isinstance(pkg_name, str) or not is_safe_relative_path(pkg_name):
            raise UpdateDeliveryError(f"Catalog has invalid package filename: '{pkg_name}'")

        pkg_sha256 = str(catalog_data.get("sha256") or catalog_data.get("package_sha256") or "").lower()
        if len(pkg_sha256) != 64 or not re.match(r"^[0-9a-f]{64}$", pkg_sha256):
            raise UpdateDeliveryError(f"Catalog has invalid 64-hex SHA-256: '{pkg_sha256}'")

        pkg_size = catalog_data.get("size") or catalog_data.get("package_size") or 0
        if not isinstance(pkg_size, int) or pkg_size <= 0:
            raise UpdateDeliveryError(f"Catalog has invalid package size: {pkg_size}")

        raw_notes = str(catalog_data.get("notes") or catalog_data.get("release_notes") or "")
        release_notes = raw_notes[:2000]
        min_app_ver = catalog_data.get("min_app_version")
        min_launcher_ver = catalog_data.get("min_launcher_version")
        db_schema = catalog_data.get("database_schema")

        deltas = catalog_data.get("deltas")
        base_manifest = self.install_root / "apps" / self.current_version / "manifest.json"
        if isinstance(deltas, dict) and self.current_version in deltas and base_manifest.is_file():
            delta_entry = deltas.get(self.current_version)
            if isinstance(delta_entry, dict):
                d_pkg = delta_entry.get("package") or delta_entry.get("package_name")
                d_sha = str(delta_entry.get("sha256") or delta_entry.get("package_sha256") or "").lower()
                d_size = delta_entry.get("size") or delta_entry.get("package_size") or 0
                if (
                    isinstance(d_pkg, str)
                    and is_safe_relative_path(d_pkg)
                    and len(d_sha) == 64
                    and bool(re.match(r"^[0-9a-f]{64}$", d_sha))
                    and isinstance(d_size, int)
                    and d_size > 0
                ):
                    return UpdateCandidate(
                        version=version,
                        package_name=d_pkg,
                        package_sha256=d_sha,
                        package_size=d_size,
                        release_notes=release_notes,
                        channel=channel,
                        min_app_version=str(min_app_ver) if min_app_ver else None,
                        min_launcher_version=str(min_launcher_ver) if min_launcher_ver else None,
                        database_schema=int(db_schema) if db_schema is not None else None,
                        source_location=source_location,
                        is_delta=True,
                        base_version=self.current_version,
                        changed_files=int(delta_entry.get("changed_files") or 0),
                        fallback_package_name=pkg_name,
                        fallback_package_sha256=pkg_sha256,
                        fallback_package_size=pkg_size,
                    )

        return UpdateCandidate(
            version=version,
            package_name=pkg_name,
            package_sha256=pkg_sha256,
            package_size=pkg_size,
            release_notes=release_notes,
            channel=channel,
            min_app_version=str(min_app_ver) if min_app_ver else None,
            min_launcher_version=str(min_launcher_ver) if min_launcher_ver else None,
            database_schema=int(db_schema) if db_schema is not None else None,
            source_location=source_location,
        )

    def download_package(
        self,
        candidate: UpdateCandidate,
        progress_callback: Optional[Callable[[int, int], None]] = None,
    ) -> Path:
        """Download or copy update archive atomically into .updates/downloads/<pkg>."""
        if not is_safe_relative_path(candidate.package_name):
            raise UpdateDeliveryError(f"Unsafe package filename: {candidate.package_name}")

        final_path = self.cache_dir / candidate.package_name
        if final_path.is_file():
            if (
                final_path.stat().st_size == candidate.package_size
                and compute_file_sha256(final_path) == candidate.package_sha256
            ):
                candidate.local_cached_package = final_path
                return final_path
            try:
                final_path.unlink()
            except OSError:
                pass

        _cleanup_stale_part_files(self.cache_dir)
        part_name = (
            f"{candidate.package_name}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.part"
        )
        part_path = self.cache_dir / part_name
        try:
            source_loc = candidate.source_location
            if source_loc.startswith(("http://", "https://")):
                pkg_url = source_loc.rstrip("/") + "/" + candidate.package_name
                req = urllib.request.Request(pkg_url, headers={"User-Agent": "USBSoftManager_UpdateClient/1.0"})
                with urllib.request.urlopen(req, timeout=30) as resp, open(part_path, "wb") as out_fp:
                    downloaded = 0
                    while chunk := resp.read(CHUNK_SIZE_BYTES):
                        out_fp.write(chunk)
                        downloaded += len(chunk)
                        if progress_callback:
                            progress_callback(downloaded, candidate.package_size)
            else:
                source_file = Path(source_loc) / candidate.package_name
                if not source_file.is_file():
                    raise FileNotFoundError(f"Package file not found at source: {source_file}")
                with open(source_file, "rb") as in_fp, open(part_path, "wb") as out_fp:
                    copied = 0
                    while chunk := in_fp.read(CHUNK_SIZE_BYTES):
                        out_fp.write(chunk)
                        copied += len(chunk)
                        if progress_callback:
                            progress_callback(copied, candidate.package_size)

            actual_size = part_path.stat().st_size
            if actual_size != candidate.package_size:
                raise UpdateDeliveryError(
                    f"Size mismatch: expected {candidate.package_size}, got {actual_size}."
                )
            actual_sha256 = compute_file_sha256(part_path)
            if actual_sha256 != candidate.package_sha256:
                raise UpdateDeliveryError(
                    f"SHA-256 mismatch: expected {candidate.package_sha256}, got {actual_sha256}."
                )

            try:
                atomic_replace_with_retry(part_path, final_path)
            except OSError:
                if (
                    final_path.is_file()
                    and final_path.stat().st_size == candidate.package_size
                    and compute_file_sha256(final_path) == candidate.package_sha256
                ):
                    pass
                else:
                    raise
        finally:
            if part_path.exists():
                try:
                    part_path.unlink(missing_ok=True)
                except OSError:
                    pass

        candidate.local_cached_package = final_path
        return final_path

    def download_fallback_package(
        self,
        candidate: UpdateCandidate,
        progress_callback: Optional[Callable[[int, int], None]] = None,
    ) -> Path:
        """Download full .mpupdate fallback archive when a .mpdelta patch fails."""
        if (
            not candidate.fallback_package_name
            or not candidate.fallback_package_sha256
            or not candidate.fallback_package_size
        ):
            raise UpdateDeliveryError("Candidate does not declare a full fallback package.")
        fallback_cand = UpdateCandidate(
            version=candidate.version,
            package_name=candidate.fallback_package_name,
            package_sha256=candidate.fallback_package_sha256,
            package_size=candidate.fallback_package_size,
            release_notes=candidate.release_notes,
            channel=candidate.channel,
            min_app_version=candidate.min_app_version,
            min_launcher_version=candidate.min_launcher_version,
            database_schema=candidate.database_schema,
            source_location=candidate.source_location,
            is_delta=False,
        )
        return self.download_package(fallback_cand, progress_callback=progress_callback)

    @property
    def pending_update_path(self) -> Path:
        return self.install_root / ".updates" / "pending_update.json"

    def write_pending_update_marker(self, candidate: UpdateCandidate, cached_path: Path) -> Path:
        """Persist verified pending update metadata for next launcher startup promotion."""
        marker_path = self.pending_update_path
        marker_path.parent.mkdir(parents=True, exist_ok=True)
        payload: Dict[str, Any] = {
            "schema": 1,
            "version": candidate.version,
            "package_name": candidate.package_name,
            "package_path": str(Path(cached_path).resolve()),
            "package_sha256": candidate.package_sha256,
            "package_size": candidate.package_size,
            "is_delta": bool(candidate.is_delta),
            "base_version": candidate.base_version,
            "fallback_package_name": candidate.fallback_package_name,
            "fallback_package_sha256": candidate.fallback_package_sha256,
            "fallback_package_size": candidate.fallback_package_size,
            "source_location": candidate.source_location,
            "staged_at": datetime.now(timezone.utc).isoformat() + "Z",
        }
        tmp_path = marker_path.with_name(f"{marker_path.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp")
        try:
            tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            atomic_replace_with_retry(tmp_path, marker_path)
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
        return marker_path

    def read_pending_update_marker(self) -> Optional[Dict[str, Any]]:
        marker_path = self.pending_update_path
        if not marker_path.is_file():
            return None
        try:
            data = json.loads(marker_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def clear_pending_update_marker(self) -> None:
        try:
            self.pending_update_path.unlink(missing_ok=True)
        except OSError:
            pass
