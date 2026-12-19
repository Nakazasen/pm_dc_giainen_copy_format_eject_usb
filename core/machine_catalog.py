"""Machine family catalog and firmware filename classification aligned with pm_sosanhbom."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import openpyxl

from core import config as _cfg
from core.logger import write_log


@dataclass
class MachineFamily:
    """Maps a model family name and NAS folder name to 4-char/3-char firmware codes."""

    name: str
    folder_name: str
    codes_4char: List[str] = field(default_factory=list)


_IGNORE_VAULT_ROOT_NAMES = {"old", "pham mem", "program 確認結果", "2025"}


# Built-in fallback table aligned with pm_sosanhbom file_loaimay_nhommail.xlsx (non-secret model codes)
BUILTIN_CODE_TO_FOLDER: Dict[str, str] = {
    # 6th A3 / A4
    "02P7": "6th A3", "02R0": "6th A3", "02VC": "6th A3",
    "02R1": "6th A3", "02R2": "6th A3", "02R3": "6th A3",
    "02Y3": "6th A3", "02Y4": "6th A3", "02Y5": "6th A3",
    "02YB": "6th A3", "02YC": "6th A3", "02YD": "6th A3", "02YF": "6th A3",
    "02T6": "6th", "02T7": "6th", "02T8": "6th", "02T9": "6th",
    "02TP": "6th", "02TS": "6th", "02TR": "6th", "02TT": "6th",
    "02WD": "6th",
    "0C0T": "Polaris", "0C0W": "Polaris", "0C0X": "Polaris", "0C0Y": "Polaris",
    # Polaris
    "02TA": "Polaris", "02TB": "Polaris", "02V2": "Polaris", "02V3": "Polaris",
    "02TF": "Polaris", "02TG": "Polaris", "02WF": "Polaris", "02X9": "Polaris",
    "0C0V": "Polaris", "0C0Z": "Polaris",
    "0C10": "Polaris", "0C11": "Polaris", "0C12": "Polaris", "0C13": "Polaris",
    # Libra / Libra2
    "02RV": "Libra", "02RW": "Libra", "02RX": "Libra", "02RY": "Libra", "02VA": "Libra",
    "02S0": "Libra", "02S1": "Libra", "02S2": "Libra", "02S3": "Libra",
    "02S4": "Libra", "02S5": "Libra", "02SG": "Libra", "02SH": "Libra",
    "02VB": "Libra", "02VN": "Libra", "02VP": "Libra",
    "02VS": "Libra", "02VT": "Libra", "02VV": "Libra",
    "02SM": "Libra", "02SL": "Libra", "02SK": "Libra", "02TL": "Libra", "02TK": "Libra",
    "0C14": "Libra2", "0C15": "Libra2", "0C1B": "Libra2",
    "0C1C": "Libra2", "0C1D": "Libra2", "0C1F": "Libra2",
    "0C3C": "Libra2", "0C3D": "Libra2", "0C3F": "Libra2",
    "0C3G": "Libra2", "0C3H": "Libra2", "0C3J": "Libra2",
    # Mebius / Kairos
    "02TW": "Mebius", "02TX": "Mebius", "02TV": "Mebius",
    "02TY": "Mebius", "02TZ": "Mebius", "02V0": "Mebius",
    "02V1": "Mebius", "02VW": "Mebius", "02ZL": "Mebius",
    "02XA": "Kairos",
    # Virgo / Virgo2
    "02YJ": "Virgo", "02Z0": "Virgo", "02Z1": "Virgo", "02Z2": "Virgo",
    "02YK": "Virgo", "02Z3": "Virgo", "02Z4": "Virgo", "02Z5": "Virgo",
    "02Z6": "Virgo", "02Z7": "Virgo",
    "0C42": "Virgo2", "0C43": "Virgo2", "0C45": "Virgo2", "0C46": "Virgo2",
    "0C47": "Virgo2", "0C48": "Virgo2", "0C49": "Virgo2", "0C4A": "Virgo2",
    "0C4B": "Virgo2", "0C4C": "Virgo2", "0C4D": "Virgo2", "0C4F": "Virgo2",
    "0C4G": "Virgo2", "0C4H": "Virgo2", "0C4J": "Virgo2", "0C4K": "Virgo2",
    "0C4L": "Virgo2", "0C4M": "Virgo2", "0C4N": "Virgo2",
    # Iris
    "02YT": "Iris", "02YS": "Iris", "02YR": "Iris", "02XF": "Iris",
    "02YN": "Iris", "02YM": "Iris", "02YL": "Iris", "02XC": "Iris",
    "02YP": "Iris", "02XD": "Iris",
    "0C2G": "Iris", "0C2H": "Iris", "0C2J": "Iris", "0C2K": "Iris",
    "0C2L": "Iris", "0C2M": "Iris", "0C2N": "Iris", "0C2P": "Iris",
    "0C2R": "Iris", "0C2S": "Iris", "0C3M": "Iris",
    "03TC": "Iris", "03TD": "Iris", "03YH": "Iris", "0TV3": "Iris", "TV3Y": "Iris",
    "C2KA": "Iris", "C2SA": "Iris", "C2MA": "Iris", "C2GA": "Iris",
    # Sirius2
    "0C0D": "Sirius2", "0C0F": "Sirius2", "0C1G": "Sirius2",
    "0C0G": "Sirius2", "0C0H": "Sirius2",
    "0C22": "Sirius2", "0C23": "Sirius2", "0C24": "Sirius2", "0C25": "Sirius2",
    # Spica
    "0C1T": "Spica", "0C1V": "Spica", "0C1W": "Spica", "0C1X": "Spica",
    "0C1Y": "Spica", "0C1Z": "Spica", "0C34": "Spica", "0C35": "Spica",
    "0C36": "Spica", "0C37": "Spica", "0C38": "Spica", "0C39": "Spica",
    "0C0L": "Spica", "0C0M": "Spica", "0C0N": "Spica", "0C0P": "Spica",
    "0C0R": "Spica", "0C0S": "Spica",
    # Leo
    "0C17": "Leo", "0C18": "Leo", "0C20": "Leo", "0C21": "Leo",
    "0C28": "Leo", "0C29": "Leo", "0C2A": "Leo", "0C2B": "Leo",
    "0C2C": "Leo", "0C2D": "Leo", "0C2F": "Leo",
    # DF
    "03V8": "DF", "03RV": "DF",
}


def _compact_folder_token(text: str) -> str:
    return re.sub(r"[\s_-]+", "", str(text or "").strip()).lower()


def _read_existing_vault_folders(warning_soft_root: str) -> List[str]:
    if not warning_soft_root or not os.path.isdir(warning_soft_root):
        return []
    try:
        entries = os.listdir(warning_soft_root)
    except OSError:
        return []
    folders: List[str] = []
    for name in sorted(entries, key=lambda s: s.lower()):
        low = name.lower()
        if low in _IGNORE_VAULT_ROOT_NAMES or low.endswith(".old") or name.startswith("."):
            continue
        full = os.path.join(warning_soft_root, name)
        try:
            if os.path.isdir(full):
                folders.append(name)
        except OSError:
            continue
    return folders


def _normalize_family_to_folder(
    machine_name: str,
    existing_folders: Optional[Sequence[str]] = None,
) -> str:
    raw = str(machine_name or "").strip()
    if not raw:
        return "Khac"
    low = raw.lower()

    if existing_folders:
        for folder in existing_folders:
            f_clean = str(folder).strip()
            if f_clean and f_clean.lower() == low:
                return f_clean
        raw_compact = _compact_folder_token(raw)
        if raw_compact:
            for folder in existing_folders:
                f_clean = str(folder).strip()
                if f_clean and _compact_folder_token(f_clean) == raw_compact:
                    return f_clean

    if "6th a3" in low:
        return "6th A3"
    if "6th a4 next" in low:
        return "Polaris"
    if "df" in low:
        return "DF"
    if "polaris" in low:
        return "Polaris"
    if "virgo2" in low or "virgo 2" in low:
        return "Virgo2"
    if "virgo" in low:
        return "Virgo"
    if "sirius" in low:
        return "Sirius2"
    if "spica" in low:
        return "Spica"
    if "leo" in low:
        return "Leo"
    if "libra 2" in low or "libra2" in low:
        return "Libra2"
    if "libra" in low:
        return "Libra"
    if "iris" in low:
        return "Iris"
    if "mebius" in low:
        return "Mebius"
    if "kairos" in low:
        return "Kairos"
    if "6th" in low:
        return "6th"
    return raw or "Khac"


class MachineCatalog:
    """Resolves firmware codes to (WARNING) SOFT machine folders."""

    def __init__(
        self,
        dict_excel_path: Optional[str] = None,
        cache_file: Optional[str] = None,
        warning_soft_root: Optional[str] = None,
    ) -> None:
        self.dict_excel_path = dict_excel_path if dict_excel_path is not None else _cfg.MACHINE_DICT_EXCEL_PATH
        self.cache_file = cache_file if cache_file is not None else _cfg.MACHINE_CACHE_FILE
        self.warning_soft_root = warning_soft_root if warning_soft_root is not None else _cfg.WARNING_SOFT_ROOT
        self.code_to_folder: Dict[str, str] = dict(BUILTIN_CODE_TO_FOLDER)
        self._cached_excel_mtime_ns: Optional[int] = None
        self._cached_vault_folders: Optional[List[str]] = None
        self._cache_loaded: bool = False
        self._load_cache()

    def _load_cache(self) -> None:
        if not self.cache_file or not os.path.isfile(self.cache_file):
            return
        try:
            with open(self.cache_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and data.get("code_to_folder"):
                self.code_to_folder.update(data["code_to_folder"])
                raw_mtime = data.get("excel_mtime_ns")
                if isinstance(raw_mtime, int):
                    self._cached_excel_mtime_ns = raw_mtime
                    self._cache_loaded = True
                raw_folders = data.get("vault_folders")
                if isinstance(raw_folders, list):
                    self._cached_vault_folders = [str(x) for x in raw_folders]
        except Exception as exc:
            write_log(f"Failed loading machine catalog cache: {exc}", error=True)

    def _save_cache(self) -> None:
        if not self.cache_file:
            return
        try:
            os.makedirs(os.path.dirname(self.cache_file), exist_ok=True)
            with open(self.cache_file, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "code_to_folder": self.code_to_folder,
                        "excel_mtime_ns": self._cached_excel_mtime_ns,
                        "vault_folders": self._cached_vault_folders,
                    },
                    f,
                    ensure_ascii=False,
                    indent=2,
                )
        except Exception as exc:
            write_log(f"Failed saving machine catalog cache: {exc}", error=True)

    def ensure_loaded(self) -> bool:
        """Sync from Excel when cache is missing, stale, or vault folders changed."""
        if not self.dict_excel_path or not os.path.isfile(self.dict_excel_path):
            return bool(self._cache_loaded)
        try:
            cur_mtime = os.stat(self.dict_excel_path).st_mtime_ns
        except OSError:
            return bool(self._cache_loaded)
        cur_folders: Optional[List[str]] = None
        if self.warning_soft_root and os.path.isdir(self.warning_soft_root):
            cur_folders = _read_existing_vault_folders(self.warning_soft_root)
        need_sync = (
            not self._cache_loaded
            or self._cached_excel_mtime_ns != cur_mtime
            or (cur_folders is not None and self._cached_vault_folders != cur_folders)
        )
        if need_sync:
            ok, _ = self.sync_from_excel()
            return ok
        return True

    def sync_from_excel(self, warning_soft_root: Optional[str] = None) -> tuple[bool, str]:
        """Refresh 4-char machine code mappings from pm_sosanhbom file_loaimay_nhommail.xlsx."""
        if not self.dict_excel_path or not os.path.isfile(self.dict_excel_path):
            return False, f"Không tìm thấy từ điển loại máy: {self.dict_excel_path}"
        vault_root = warning_soft_root if warning_soft_root is not None else self.warning_soft_root
        existing_folders = _read_existing_vault_folders(vault_root)
        wb = None
        try:
            wb = openpyxl.load_workbook(self.dict_excel_path, read_only=True, data_only=True)
            sheet_name = "Master" if "Master" in wb.sheetnames else wb.sheetnames[0]
            ws = wb[sheet_name]
            current_name = ""
            added = 0
            for idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
                if idx == 1:
                    continue
                if row and row[0]:
                    current_name = str(row[0]).strip()
                raw_codes = str(row[3]).strip() if row and len(row) > 3 and row[3] else ""
                if not current_name or not raw_codes:
                    continue
                folder = _normalize_family_to_folder(current_name, existing_folders)
                for code in re.split(r"[;,]", raw_codes):
                    c = code.strip().upper()
                    if len(c) >= 3:
                        self.code_to_folder[c] = folder
                        added += 1
            self._cached_excel_mtime_ns = os.stat(self.dict_excel_path).st_mtime_ns
            self._cached_vault_folders = existing_folders
            self._cache_loaded = True
            self._save_cache()
            return True, f"Đã đồng bộ {added} mã máy từ từ điển."
        except Exception as exc:
            write_log(f"Machine catalog sync error: {exc}", error=True)
            return False, str(exc)
        finally:
            if wb is not None:
                wb.close()

    def classify_firmware_filename(self, filename: str) -> Optional[str]:
        """Map firmware archive name like 'SC4N_S000.D01.004_BOOTIN.zip' or 'SC2KA_S000.001.001.zip' to NAS folder."""
        stem = os.path.splitext(os.path.basename(filename))[0].upper()
        prefix = stem.split("_", 1)[0]
        if not prefix:
            return None
        candidates = [prefix]
        if len(prefix) == 5 and prefix.startswith("S"):
            candidates.append(prefix[1:])
        elif len(prefix) == 4 and prefix[0] in ("S", "D"):
            candidates.append("0" + prefix[1:])
            candidates.append(prefix[1:])
        elif len(prefix) == 3:
            candidates.append("0" + prefix)

        for cand in candidates:
            if cand in self.code_to_folder:
                return self.code_to_folder[cand]
        for cand in candidates:
            if len(cand) == 3 or (len(cand) == 4 and cand[0] in ("0", "S", "D")):
                tail3 = cand[-3:]
                for k, folder in self.code_to_folder.items():
                    if len(k) == 4 and k.startswith("0") and k[1:] == tail3:
                        return folder
        return None


def list_machine_folders(
    warning_soft_root: str,
    prioritize_names: Optional[List[str]] = None,
) -> List[Tuple[str, str]]:
    """List machine directories inside (WARNING) SOFT with clear permission error handling."""
    if not warning_soft_root:
        return []
    try:
        entries = os.listdir(warning_soft_root)
    except PermissionError as exc:
        raise PermissionError(
            "Tài khoản máy tính hiện tại chưa được cấp quyền truy cập thư mục kho phần mềm "
            f"(WARNING) SOFT:\n{warning_soft_root}"
        ) from exc
    except OSError as exc:
        raise OSError(f"Không truy cập được thư mục kho phần mềm:\n{warning_soft_root}\n({exc})") from exc

    folders: List[Tuple[str, str]] = []
    for name in sorted(entries, key=lambda s: s.lower()):
        if name.lower() in _IGNORE_VAULT_ROOT_NAMES or name.startswith("."):
            continue
        full = os.path.join(warning_soft_root, name)
        if os.path.isdir(full):
            folders.append((name, full))

    if prioritize_names:
        existing_names = [name for name, _ in folders]
        prio_rank: Dict[str, int] = {}
        for idx, p in enumerate(prioritize_names):
            clean_p = str(p or "").strip()
            if not clean_p:
                continue
            resolved = _normalize_family_to_folder(clean_p, existing_names)
            token = _compact_folder_token(resolved)
            if token and token not in prio_rank:
                prio_rank[token] = idx
        default_rank = len(prio_rank)

        def sort_key(item: Tuple[str, str]) -> Tuple[int, str]:
            token = _compact_folder_token(item[0])
            return (prio_rank.get(token, default_rank), item[0].lower())

        folders.sort(key=sort_key)

    return folders


_SKIP_TXT_DIRS = {
    "old",
    "zip_goc",
    "da_giai_nen",
    "rebootchk",
    "factoryrelease",
    "commtalk",
    "comtalk",
    "source",
    "testsample",
    "datafile",
    "ctrlfile",
    "stress test",
    "street test",
}
_UNPACKED_FW_DIR_RE = re.compile(r"^[Ss]?[A-Za-z0-9]{3,4}_[A-Za-z0-9]{4}\.")
_SKIP_TXT_FILES = {
    "ten_folder_soft_da_giai_nen.txt",
    "blacklist.txt",
    "errors.txt",
    "readme.txt",
}
_SKIP_TXT_SUBSTRINGS = ("hướng dẫn", "huong dan", "trình tự", "trinh tu", "駆動方法")


def _is_skipped_txt_dir(dir_name: str) -> bool:
    low = dir_name.strip().lower()
    if low in _SKIP_TXT_DIRS or low.endswith(".old") or "comtalk" in low or "commtalk" in low:
        return True
    return bool(_UNPACKED_FW_DIR_RE.match(dir_name.strip()))


def _is_skipped_txt_file(file_name: str) -> bool:
    low = file_name.strip().lower()
    if low in _SKIP_TXT_FILES or low.startswith("readme"):
        return True
    return any(sub in low for sub in _SKIP_TXT_SUBSTRINGS)


def discover_shipment_txt_files(machine_folder: str) -> List[str]:
    """Find shipment software list .txt files inside a machine folder (skipping OLD, tool dirs, and unpacked firmware)."""
    if not machine_folder or not os.path.isdir(machine_folder):
        return []
    found: List[str] = []
    try:
        for root, dirs, files in os.walk(machine_folder):
            dirs[:] = [d for d in sorted(dirs) if not _is_skipped_txt_dir(d)]
            for fname in sorted(files):
                if fname.lower().endswith(".txt") and not _is_skipped_txt_file(fname):
                    found.append(os.path.join(root, fname))
    except PermissionError:
        raise
    except OSError as exc:
        write_log(f"Error scanning shipment txt files in {machine_folder}: {exc}", error=True)
    return found
