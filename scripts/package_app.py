"""Packaging, delta update (.mpdelta/.mpupdate), and Inno Setup builder for USB Software Manager.

Pipeline:
1. Builds lean onefile USBSoftManager_Launcher.exe (asserts < 12 MB, no Tcl/Tk or PyQt5).
2. Builds onedir USBSoftManager_App bundle (noarchive=True, upx=False).
3. Assembles apps/<version>/ including launcher/USBSoftManager_Launcher.exe BEFORE manifest.json.
4. Writes apps/<version>/manifest.json and root current.json.
5. Runs pre-package --health-check via USBSoftManager_Launcher.exe.
6. With --build-update: emits .mpupdate, auto-emits .mpdelta from prior apps/<old_ver>/, validates
   all archives with SafeArchiveExtractor, and atomically writes release_update/latest.json.
7. Compiles Inno Setup 6 installer release_artifacts/USBSoftManager_Setup_<version>.exe (unless skipped).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from services.update_security import SafeArchiveExtractor  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [Packager]: %(message)s",
)
logger = logging.getLogger("package_app")

APP_NAME = "USBSoftManager"
LAUNCHER_EXE_NAME = "USBSoftManager_Launcher.exe"
APP_EXE_NAME = "USBSoftManager_App.exe"
MAX_LAUNCHER_BYTES = 12 * 1024 * 1024
DEFAULT_VERSION = "7.0.0"
DEFAULT_MIN_APP_VERSION = "7.0.0"


def compute_sha256(file_path: Path) -> str:
    hasher = hashlib.sha256()
    with open(file_path, "rb") as fp:
        while chunk := fp.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest().lower()


def _build_known_iscc_paths() -> List[Path]:
    paths: List[Path] = []
    env_iscc = os.environ.get("ISCC_EXE", "").strip()
    if env_iscc:
        paths.append(Path(env_iscc))
    for env_key, sub_rel in (
        ("LOCALAPPDATA", Path("Programs") / "Inno Setup 6" / "ISCC.exe"),
        ("ProgramFiles(x86)", Path("Inno Setup 6") / "ISCC.exe"),
        ("ProgramFiles", Path("Inno Setup 6") / "ISCC.exe"),
    ):
        base_dir = os.environ.get(env_key, "").strip()
        if base_dir:
            paths.append(Path(base_dir) / sub_rel)
    return paths


def find_iscc_compiler() -> Optional[Path]:
    for iscc in _build_known_iscc_paths():
        if iscc.is_file():
            return iscc
    found = shutil.which("ISCC") or shutil.which("ISCC.exe") or shutil.which("iscc")
    return Path(found) if found else None


def _is_unc_path(value: str) -> bool:
    s = str(value or "").strip()
    return s.startswith("\\\\") or s.startswith("//")


def _sanitize_workstation_config(raw_cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Keep only UNC network paths for workstation bundles; strip dev drive paths and Box URLs."""
    sanitized: Dict[str, Any] = {}
    roster_list = [
        str(p).strip() for p in (raw_cfg.get("roster_excel_paths") or []) if _is_unc_path(str(p))
    ]
    if roster_list:
        sanitized["roster_excel_paths"] = roster_list

    for key in ("machine_dict_excel_path", "warning_soft_root", "shared_app_data_dir"):
        val = str(raw_cfg.get(key) or "").strip()
        if _is_unc_path(val):
            sanitized[key] = val

    upd_list = [
        str(p).strip()
        for p in (raw_cfg.get("update_folders") or [])
        if _is_unc_path(str(p))
    ]
    if upd_list:
        sanitized["update_folders"] = upd_list
    return sanitized


def _build_update_sources_from_config(sanitized_cfg: Dict[str, Any]) -> Dict[str, Any]:
    sources: List[Dict[str, Any]] = []
    seen: set[str] = set()

    def _add_folder(loc: str, src_id: str) -> None:
        clean = str(loc or "").strip()
        if not clean or not _is_unc_path(clean):
            return
        key = clean.rstrip("\\/").lower()
        if key in seen:
            return
        seen.add(key)
        sources.append({"id": src_id, "type": "folder", "location": clean, "enabled": True})

    shared_dir = str(sanitized_cfg.get("shared_app_data_dir") or "").strip()
    if shared_dir:
        _add_folder(str(Path(shared_dir) / "release_update"), "nas_shared_release_update")
    for idx, folder in enumerate(sanitized_cfg.get("update_folders") or []):
        _add_folder(str(folder), f"nas_update_folder_{idx}")
        if not str(folder).rstrip("\\/").lower().endswith("release_update"):
            _add_folder(str(Path(folder) / "release_update"), f"nas_update_folder_{idx}_sub")

    return {
        "schema": 1,
        "startup_check": True,
        "auto_download": True,
        "sources": sources,
    }


def _parse_ver_tuple(v_str: str) -> tuple[int, ...]:
    nums = [int(p) for p in v_str.split(".") if p.isdigit()]
    return tuple(nums) if nums else (0,)


class PackageBuilder:
    """Builds launcher, versioned onedir app bundle, .mpupdate/.mpdelta, and Setup installer."""

    def __init__(
        self,
        root_dir: Path,
        version: Optional[str] = None,
        bundle_local_config: bool = True,
    ) -> None:
        self.root_dir = Path(root_dir).resolve()
        self.bundle_local_config = bundle_local_config
        self.release_json_path = self.root_dir / "release.json"

        self.notes = ""
        self.min_app_version = DEFAULT_MIN_APP_VERSION
        self.version = version or DEFAULT_VERSION
        if self.release_json_path.is_file():
            try:
                meta = json.loads(self.release_json_path.read_text(encoding="utf-8"))
                if not version:
                    self.version = str(meta.get("version") or DEFAULT_VERSION).strip()
                self.notes = str(meta.get("notes") or "")
                self.min_app_version = str(meta.get("min_app_version") or DEFAULT_MIN_APP_VERSION)
            except Exception as exc:
                logger.warning("Could not read release.json (%s); using %s", exc, self.version)

        self.dist_dir = self.root_dir / "dist"
        self.build_dir = self.root_dir / "build"
        self.release_artifacts_dir = self.root_dir / "release_artifacts"
        self.release_update_dir = self.root_dir / "release_update"
        self.apps_dir = self.root_dir / "apps" / self.version

    def clean_and_prepare(self) -> None:
        self.dist_dir.mkdir(parents=True, exist_ok=True)
        self.release_artifacts_dir.mkdir(parents=True, exist_ok=True)
        self.release_update_dir.mkdir(parents=True, exist_ok=True)
        self.apps_dir.mkdir(parents=True, exist_ok=True)

    def build_launcher_executable(self) -> Path:
        spec_file = self.root_dir / "USBSoftManager_Launcher.spec"
        if not spec_file.is_file():
            raise FileNotFoundError(f"Missing launcher spec: {spec_file}")
        logger.info("Building lean %s via PyInstaller...", LAUNCHER_EXE_NAME)
        cmd = [
            sys.executable, "-m", "PyInstaller", "--clean", "--noconfirm",
            "--distpath", str(self.dist_dir),
            "--workpath", str(self.build_dir),
            str(spec_file),
        ]
        res = subprocess.run(cmd, cwd=str(self.root_dir), capture_output=True, text=True, encoding="utf-8", errors="replace")
        if res.returncode != 0:
            raise RuntimeError(f"PyInstaller launcher build failed:\n{res.stderr}\n{res.stdout}")

        dist_launcher = self.dist_dir / LAUNCHER_EXE_NAME
        if not dist_launcher.is_file():
            raise FileNotFoundError(f"Missing built launcher at {dist_launcher}")
        launcher_size = dist_launcher.stat().st_size
        logger.info("Built %s: %.2f MB (%d bytes)", LAUNCHER_EXE_NAME, launcher_size / (1024 * 1024), launcher_size)
        if launcher_size >= MAX_LAUNCHER_BYTES:
            raise RuntimeError(
                f"Lean launcher gate failed: {LAUNCHER_EXE_NAME} is {launcher_size:,} bytes "
                f"(limit {MAX_LAUNCHER_BYTES:,} bytes)."
            )

        root_launcher = self.root_dir / LAUNCHER_EXE_NAME
        shutil.copy2(dist_launcher, root_launcher)
        return root_launcher

    def build_app_bundle(self) -> Path:
        spec_path = self.root_dir / "USBSoftManager.spec"
        if not spec_path.is_file():
            raise FileNotFoundError(f"Missing app spec: {spec_path}")
        logger.info("Building onedir USBSoftManager_App via PyInstaller...")
        cmd = [
            sys.executable, "-m", "PyInstaller", "--clean", "--noconfirm",
            "--distpath", str(self.dist_dir),
            "--workpath", str(self.build_dir),
            str(spec_path),
        ]
        res = subprocess.run(cmd, cwd=str(self.root_dir), capture_output=True, text=True, encoding="utf-8", errors="replace")
        if res.returncode != 0:
            raise RuntimeError(f"PyInstaller app build failed:\n{res.stderr}\n{res.stdout}")

        dist_app = self.dist_dir / "USBSoftManager_App"
        if not (dist_app / APP_EXE_NAME).is_file():
            raise FileNotFoundError(f"Missing built app executable at {dist_app / APP_EXE_NAME}")
        return dist_app

    def assemble_app_bundle(self) -> None:
        logger.info("Assembling app bundle into %s...", self.apps_dir)
        if self.apps_dir.exists():
            shutil.rmtree(self.apps_dir)
        self.apps_dir.mkdir(parents=True, exist_ok=True)

        dist_app = self.dist_dir / "USBSoftManager_App"
        if not (dist_app / APP_EXE_NAME).is_file():
            dist_app = self.build_app_bundle()

        for item in dist_app.iterdir():
            if item.name in (".env", "config.local.json"):
                continue
            dest = self.apps_dir / item.name
            if item.is_dir():
                shutil.copytree(item, dest)
            else:
                shutil.copy2(item, dest)

        # Write version-stamped release.json into apps/<ver>/
        release_payload: Dict[str, Any] = {
            "name": APP_NAME,
            "version": self.version,
            "channel": "stable",
            "policy": "HASH_ONLY_LAN",
            "database_schema": 1,
            "min_app_version": self.min_app_version,
            "min_launcher_version": "1.0.0",
            "notes": self.notes,
        }
        (self.apps_dir / "release.json").write_text(
            json.dumps(release_payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        update_default = self.root_dir / "update_sources.default.json"
        if update_default.is_file():
            shutil.copy2(update_default, self.apps_dir / "update_sources.default.json")

        # Optionally generate sanitized workstation config.local.json + update_sources.json (gitignored)
        local_cfg_path = self.root_dir / "config.local.json"
        if self.bundle_local_config and local_cfg_path.is_file():
            try:
                raw_cfg = json.loads(local_cfg_path.read_text(encoding="utf-8"))
                if isinstance(raw_cfg, dict):
                    sanitized = _sanitize_workstation_config(raw_cfg)
                    if sanitized:
                        (self.apps_dir / "config.local.json").write_text(
                            json.dumps(sanitized, ensure_ascii=False, indent=2), encoding="utf-8"
                        )
                    upd_sources = _build_update_sources_from_config(sanitized)
                    if upd_sources["sources"]:
                        src_text = json.dumps(upd_sources, ensure_ascii=False, indent=2)
                        (self.apps_dir / "update_sources.json").write_text(src_text, encoding="utf-8")
                        (self.root_dir / "update_sources.json").write_text(src_text, encoding="utf-8")
            except Exception as exc:
                logger.warning("Skipping workstation config sanitization: %s", exc)

        # Include rebuilt launcher inside apps/<ver>/launcher/ BEFORE computing manifest.json
        built_launcher = self.root_dir / LAUNCHER_EXE_NAME
        if built_launcher.is_file():
            launcher_dest = self.apps_dir / "launcher"
            launcher_dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(built_launcher, launcher_dest / LAUNCHER_EXE_NAME)

        manifest_files: Dict[str, Any] = {}
        for p in sorted(self.apps_dir.rglob("*")):
            if p.is_file() and p.name != "manifest.json":
                rel_path = p.relative_to(self.apps_dir).as_posix()
                manifest_files[rel_path] = {
                    "sha256": compute_sha256(p),
                    "size": p.stat().st_size,
                }

        manifest_data = {
            "schema": 1,
            "kind": "application",
            "id": APP_NAME,
            "version": self.version,
            "min_app_version": self.min_app_version,
            "database_schema": 1,
            "health_check": "--health-check",
            "created_at": datetime.now(timezone.utc).isoformat() + "Z",
            "entrypoint": APP_EXE_NAME,
            "files": manifest_files,
        }
        manifest_path = self.apps_dir / "manifest.json"
        manifest_path.write_text(json.dumps(manifest_data, indent=2), encoding="utf-8")
        manifest_sha = compute_sha256(manifest_path)

        current_data = {
            "active_version": self.version,
            "entrypoint": f"apps/{self.version}/{APP_EXE_NAME}",
            "manifest_sha256": manifest_sha,
            "updated_at": datetime.now(timezone.utc).isoformat() + "Z",
        }
        (self.root_dir / "current.json").write_text(json.dumps(current_data, indent=2), encoding="utf-8")
        logger.info("Assembled apps/%s (%d files), manifest SHA-256=%s", self.version, len(manifest_files), manifest_sha)

    def run_pre_package_health_check(self) -> None:
        launcher_exe = self.root_dir / LAUNCHER_EXE_NAME
        cmd = (
            [str(launcher_exe), "--health-check"]
            if launcher_exe.is_file()
            else [sys.executable, str(self.root_dir / "scripts" / "update_launcher.py"), "--health-check"]
        )
        logger.info("Running pre-package health check: %s", " ".join(cmd))
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "USB_SOFT_INSTALL_ROOT": str(self.root_dir)}
        res = subprocess.run(cmd, cwd=str(self.root_dir), capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
        if res.returncode != 0:
            raise RuntimeError(f"Pre-package health check failed ({res.returncode}): {res.stderr} {res.stdout}")
        logger.info("Pre-package health check passed: %s", (res.stdout or "").strip())

    def create_mpdelta_package(
        self,
        base_version: str,
        base_apps_dir: Optional[Path] = None,
    ) -> Optional[Dict[str, Any]]:
        src_base_dir = Path(base_apps_dir or (self.root_dir / "apps" / base_version)).resolve()
        base_manifest_path = src_base_dir / "manifest.json"
        target_manifest_path = self.apps_dir / "manifest.json"
        if not base_manifest_path.is_file() or not target_manifest_path.is_file():
            return None

        base_files: Dict[str, Any] = json.loads(base_manifest_path.read_text(encoding="utf-8")).get("files") or {}
        target_files: Dict[str, Any] = json.loads(target_manifest_path.read_text(encoding="utf-8")).get("files") or {}

        delta_files: List[str] = []
        unchanged_count = 0
        for rel_path, t_meta in sorted(target_files.items()):
            b_meta = base_files.get(rel_path)
            if (
                isinstance(b_meta, dict)
                and b_meta.get("sha256") == t_meta.get("sha256")
                and b_meta.get("size") == t_meta.get("size")
            ):
                unchanged_count += 1
            else:
                delta_files.append(rel_path)

        delta_filename = f"{APP_NAME}-{base_version}_to_{self.version}.mpdelta"
        delta_path = self.release_update_dir / delta_filename
        delta_meta = {
            "schema": 1,
            "package_type": "delta",
            "base_version": base_version,
            "target_version": self.version,
            "delta_files": delta_files,
            "unchanged_file_count": unchanged_count,
            "created_at": datetime.now(timezone.utc).isoformat() + "Z",
        }
        with zipfile.ZipFile(delta_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(target_manifest_path, arcname="manifest.json")
            zf.writestr("delta_meta.json", json.dumps(delta_meta, ensure_ascii=False, indent=2))
            for rel_path in delta_files:
                zf.write(self.apps_dir / rel_path, arcname=rel_path)

        with zipfile.ZipFile(delta_path, "r") as zf:
            SafeArchiveExtractor().validate_archive_members(zf)

        delta_sha = compute_sha256(delta_path)
        delta_size = delta_path.stat().st_size
        logger.info("Built delta %s: %.2f MB (%d changed, %d unchanged)", delta_filename, delta_size / (1024 * 1024), len(delta_files), unchanged_count)
        return {
            "base_version": base_version,
            "package": delta_filename,
            "package_name": delta_filename,
            "sha256": delta_sha,
            "package_sha256": delta_sha,
            "size": delta_size,
            "package_size": delta_size,
            "changed_files": len(delta_files),
        }

    def create_mpupdate_package(
        self,
        min_app_version: Optional[str] = None,
        release_notes: Optional[str] = None,
        delta_from_versions: Optional[List[str]] = None,
    ) -> Path:
        notes_to_use = (release_notes or self.notes or "Bản phát hành USB Software Manager.")[:2000]
        min_ver = min_app_version or self.min_app_version
        mpupdate_filename = f"{APP_NAME}-{self.version}.mpupdate"
        mpupdate_path = self.release_update_dir / mpupdate_filename

        with zipfile.ZipFile(mpupdate_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for p in sorted(self.apps_dir.rglob("*")):
                if p.is_file():
                    zf.write(p, arcname=p.relative_to(self.apps_dir).as_posix())

        with zipfile.ZipFile(mpupdate_path, "r") as zf:
            SafeArchiveExtractor().validate_archive_members(zf)

        package_sha256 = compute_sha256(mpupdate_path)
        package_size = mpupdate_path.stat().st_size

        candidate_bases: List[str] = list(delta_from_versions or [])
        apps_parent = self.root_dir / "apps"
        if apps_parent.is_dir():
            curr_tuple = _parse_ver_tuple(self.version)
            for sub in sorted(apps_parent.iterdir()):
                if sub.is_dir() and sub.name != self.version and (sub / "manifest.json").is_file():
                    prev_tuple = _parse_ver_tuple(sub.name)
                    if prev_tuple < curr_tuple and sub.name not in candidate_bases:
                        candidate_bases.append(sub.name)

        deltas_map: Dict[str, Any] = {}
        for base_v in candidate_bases:
            d_info = self.create_mpdelta_package(base_version=base_v)
            if d_info:
                deltas_map[base_v] = d_info

        latest_data: Dict[str, Any] = {
            "schema": 1,
            "channel": "stable",
            "policy": "HASH_ONLY_LAN",
            "version": self.version,
            "package": mpupdate_filename,
            "package_name": mpupdate_filename,
            "sha256": package_sha256,
            "package_sha256": package_sha256,
            "size": package_size,
            "package_size": package_size,
            "published_at": datetime.now(timezone.utc).isoformat() + "Z",
            "min_app_version": min_ver,
            "min_launcher_version": "1.0.0",
            "notes": notes_to_use,
            "release_notes": notes_to_use,
            "deltas": deltas_map,
        }
        latest_path = self.release_update_dir / "latest.json"
        tmp_latest = self.release_update_dir / "latest.json.tmp"
        tmp_latest.write_text(json.dumps(latest_data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_latest.replace(latest_path)
        logger.info("Built %s (%.2f MB) + latest.json (deltas=%d)", mpupdate_filename, package_size / (1024 * 1024), len(deltas_map))
        return mpupdate_path

    def compile_inno_setup(self) -> Path:
        iscc_exe = find_iscc_compiler()
        if not iscc_exe:
            raise FileNotFoundError("Inno Setup 6 compiler (ISCC.exe) not found.")
        iss_path = self.root_dir / "installer" / "USBSoftManager.iss"
        if not iss_path.is_file():
            raise FileNotFoundError(f"Missing Inno Setup script: {iss_path}")
        logger.info("Compiling Inno Setup installer v%s using %s...", self.version, iscc_exe)
        res = subprocess.run(
            [str(iscc_exe), f"/DAppVersion={self.version}", str(iss_path)],
            cwd=str(self.root_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if res.returncode != 0:
            raise RuntimeError(f"Inno Setup compile failed:\n{res.stderr}\n{res.stdout}")
        setup_exe = self.release_artifacts_dir / f"{APP_NAME}_Setup_{self.version}.exe"
        if not setup_exe.is_file():
            raise FileNotFoundError(f"Expected installer missing at {setup_exe}")
        return setup_exe


def main() -> int:
    parser = argparse.ArgumentParser(description="USB Software Manager packager and delta builder")
    parser.add_argument("--version", type=str, default=None)
    parser.add_argument("--skip-build", action="store_true")
    parser.add_argument("--assemble-only", action="store_true")
    parser.add_argument("--launcher-only", action="store_true")
    parser.add_argument("--build-update", action="store_true")
    parser.add_argument("--skip-installer", action="store_true")
    parser.add_argument("--no-local-config", action="store_true")
    parser.add_argument("--delta-from", action="append", default=[])
    parser.add_argument("--notes", type=str, default=None)
    args = parser.parse_args()

    builder = PackageBuilder(
        REPO_ROOT,
        version=args.version,
        bundle_local_config=not args.no_local_config,
    )
    builder.clean_and_prepare()

    if args.launcher_only:
        builder.build_launcher_executable()
        return 0

    if args.assemble_only:
        builder.assemble_app_bundle()
    elif not args.skip_build:
        builder.build_launcher_executable()
        builder.build_app_bundle()
        builder.assemble_app_bundle()

    builder.run_pre_package_health_check()

    if args.build_update:
        pkg_path = builder.create_mpupdate_package(
            release_notes=args.notes,
            delta_from_versions=args.delta_from,
        )
        print(f"[OK] Update Package: {pkg_path}")
        print(f"[OK] Update Catalog: {builder.release_update_dir / 'latest.json'}")

    if not args.skip_installer:
        setup_exe = builder.compile_inno_setup()
        print(f"[OK] Setup Installer: {setup_exe} ({setup_exe.stat().st_size:,} bytes, SHA-256={compute_sha256(setup_exe)})")

    return 0


if __name__ == "__main__":
    sys.exit(main())
