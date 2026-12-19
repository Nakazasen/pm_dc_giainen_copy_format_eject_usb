"""Security and cryptographic verification for USB Software Manager auto-update.

Policy: HASH_ONLY_LAN
- Integrity enforced via SHA-256 digests and exact file size checks.
- Safe archive extraction with anti-Zip Slip checks, symlink rejection,
  NTFS hardlink helper, unlink-before-write protection, and size/count caps.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

logger = logging.getLogger("update_security")


class UpdateSecurityError(Exception):
    """Raised when an update package violates safety, size, or integrity rules."""


MAX_EXTRACTED_SIZE_BYTES = 512 * 1024 * 1024  # 512 MB
MAX_EXTRACTED_FILES = 20_000
CHUNK_SIZE_BYTES = 65536


def compute_file_sha256(file_path: Path | str) -> str:
    """Compute lowercase SHA-256 hex digest of a file in 64 KB chunks."""
    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(f"File not found for hashing: {file_path}")

    hasher = hashlib.sha256()
    try:
        with open(path, "rb") as fp:
            while chunk := fp.read(CHUNK_SIZE_BYTES):
                hasher.update(chunk)
    except Exception as exc:
        raise UpdateSecurityError(f"Failed reading file for SHA-256: {exc}") from exc

    return hasher.hexdigest().lower()


def is_safe_relative_path(path_str: str) -> bool:
    """Reject empty paths, null bytes, absolute paths, drive letters, and '..' segments."""
    if not path_str or not isinstance(path_str, str):
        return False
    cleaned = path_str.strip()
    if not cleaned or "\0" in cleaned:
        return False
    normalized = cleaned.replace("\\", "/")
    if len(normalized) > 1 and normalized[1] == ":":
        return False
    if normalized.startswith("/"):
        return False
    return ".." not in normalized.split("/")


def link_or_copy_file(src: Path, dst: Path) -> bool:
    """Hardlink an immutable file on the same NTFS volume, falling back to shutil.copy2."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.unlink(missing_ok=True)
    try:
        os.link(src, dst)
        return True
    except OSError:
        shutil.copy2(src, dst)
        return False


class SafeArchiveExtractor:
    """Validates and extracts .mpupdate/.mpdelta ZIP archives safely."""

    def __init__(
        self,
        max_size_bytes: int = MAX_EXTRACTED_SIZE_BYTES,
        max_files: int = MAX_EXTRACTED_FILES,
    ) -> None:
        self.max_size_bytes = max_size_bytes
        self.max_files = max_files

    def validate_archive_members(self, zf: zipfile.ZipFile) -> Tuple[int, int]:
        """Inspect all archive entries before writing any byte to disk."""
        infolist = zf.infolist()
        if len(infolist) > self.max_files:
            raise UpdateSecurityError(
                f"Archive contains {len(infolist)} entries, exceeding max {self.max_files}."
            )

        total_bytes = 0
        file_count = 0
        for info in infolist:
            if not is_safe_relative_path(info.filename):
                raise UpdateSecurityError(f"Insecure archive entry path: '{info.filename}'.")
            if (info.external_attr >> 16) & 0o120000 == 0o120000:
                raise UpdateSecurityError(f"Symlink forbidden in archive: '{info.filename}'.")
            total_bytes += info.file_size
            if not info.is_dir():
                file_count += 1
            if total_bytes > self.max_size_bytes:
                raise UpdateSecurityError(
                    f"Archive uncompressed size exceeds limit of {self.max_size_bytes} bytes."
                )
        return file_count, total_bytes

    def extract_all(self, archive_path: Path, target_dir: Path) -> List[Path]:
        """Safely extract archive entries into target_dir without mutating hardlinked files."""
        archive = Path(archive_path).resolve()
        target = Path(target_dir).resolve()
        target.mkdir(parents=True, exist_ok=True)
        if not archive.is_file():
            raise FileNotFoundError(f"Archive file does not exist: {archive}")

        extracted_files: List[Path] = []
        try:
            with zipfile.ZipFile(archive, "r") as zf:
                self.validate_archive_members(zf)
                bytes_extracted = 0
                for member in zf.infolist():
                    rel_clean = os.path.normpath(member.filename.replace("\\", "/"))
                    if not is_safe_relative_path(rel_clean):
                        raise UpdateSecurityError(f"Rejected path during extraction: '{rel_clean}'")
                    dest_path = (target / rel_clean).resolve()
                    try:
                        dest_path.relative_to(target)
                    except ValueError as exc:
                        raise UpdateSecurityError(
                            f"Extraction path escapes target directory: {dest_path}"
                        ) from exc

                    if member.is_dir():
                        dest_path.mkdir(parents=True, exist_ok=True)
                        continue

                    dest_path.parent.mkdir(parents=True, exist_ok=True)
                    # Always unlink before opening so NTFS hardlinked base files are never overwritten in place
                    dest_path.unlink(missing_ok=True)
                    with zf.open(member, "r") as src_f, open(dest_path, "wb") as dst_f:
                        while chunk := src_f.read(CHUNK_SIZE_BYTES):
                            bytes_extracted += len(chunk)
                            if bytes_extracted > self.max_size_bytes:
                                raise UpdateSecurityError(
                                    f"Extracted bytes exceeded max limit of {self.max_size_bytes}."
                                )
                            dst_f.write(chunk)
                    extracted_files.append(dest_path)
        except zipfile.BadZipFile as exc:
            raise UpdateSecurityError(f"Corrupted or invalid zip archive: {exc}") from exc
        except UpdateSecurityError:
            raise
        except Exception as exc:
            raise UpdateSecurityError(f"Error during archive extraction: {exc}") from exc

        return extracted_files


def verify_manifest_integrity(
    manifest_data: Dict[str, Any],
    extracted_dir: Path,
) -> Tuple[bool, str]:
    """Verify every file in extracted_dir matches manifest_data size and SHA-256 with no extras."""
    target = Path(extracted_dir).resolve()
    if not target.is_dir():
        return False, f"Target directory does not exist: {target}"
    if not isinstance(manifest_data, dict):
        return False, "Manifest data is not a valid JSON dictionary."

    version = manifest_data.get("version")
    if not version or not isinstance(version, str):
        return False, "Manifest missing valid 'version' field."

    entrypoint = manifest_data.get("entrypoint")
    if not entrypoint or not is_safe_relative_path(str(entrypoint)):
        return False, f"Manifest missing or invalid 'entrypoint': {entrypoint}"

    files_map = manifest_data.get("files")
    if not isinstance(files_map, dict):
        return False, "Manifest 'files' field must be a dictionary."

    normalized_keys: Dict[str, Any] = {}
    for rel_path, meta in files_map.items():
        if not is_safe_relative_path(rel_path):
            return False, f"Manifest declared unsafe file path: '{rel_path}'"
        norm_rel = rel_path.replace("\\", "/")
        normalized_keys[norm_rel] = meta
        file_on_disk = target / norm_rel
        if not file_on_disk.is_file():
            return False, f"Missing file declared in manifest: '{norm_rel}'"

        expected_size = meta.get("size")
        actual_size = file_on_disk.stat().st_size
        if expected_size is not None and actual_size != expected_size:
            return False, (
                f"File size mismatch for '{norm_rel}': expected {expected_size}, got {actual_size}."
            )

        expected_sha = str(meta.get("sha256") or "").lower()
        if len(expected_sha) != 64:
            return False, f"Manifest missing valid 64-hex sha256 for '{norm_rel}'"
        actual_sha = compute_file_sha256(file_on_disk)
        if actual_sha != expected_sha:
            return False, (
                f"SHA-256 mismatch for '{norm_rel}': expected {expected_sha}, got {actual_sha}."
            )

    allowed_rel_paths = set(normalized_keys.keys()) | {"manifest.json"}
    for disk_file in target.rglob("*"):
        if disk_file.is_file():
            rel_disk = disk_file.relative_to(target).as_posix()
            if rel_disk not in allowed_rel_paths:
                return False, f"Undeclared foreign file found: '{rel_disk}'"

    if not (target / str(entrypoint)).is_file():
        return False, f"Entrypoint declared in manifest does not exist: '{entrypoint}'"

    return True, "OK"
