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


@dataclass
class RegisterMachineResult:
    """Outcome of creating a new machine folder and saving its firmware codes."""

    folder_name: str
    folder_path: str
    codes_added: List[str]
    excel_updated: bool
    shared_json_updated: bool
    message: str


_RESERVED_WIN_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_RESERVED_VAULT_NAMES = {"OLD", "ZIP_GOC", "DA_GIAI_NEN"}
_ILLEGAL_WIN_CHARS_RE = re.compile(r'[<>:"/\\|?*]')


def validate_machine_name(machine_name: str) -> str:
    """Validate a new machine folder name for Windows and (WARNING) SOFT safety."""
    cleaned = str(machine_name or "").strip()
    if not cleaned:
        raise ValueError("Hãy nhập tên dòng máy mới (ví dụ: IrisExp).")
    if ".." in cleaned or "\\" in cleaned or "/" in cleaned or ":" in cleaned:
        raise ValueError("Tên dòng máy không được chứa ký tự đường dẫn (\\, /, :, ..).")
    if _ILLEGAL_WIN_CHARS_RE.search(cleaned) or any(ord(ch) < 32 for ch in cleaned):
        raise ValueError('Tên dòng máy không được chứa ký tự đặc biệt (< > : " / \\ | ? *).')
    if cleaned.endswith("."):
        raise ValueError("Tên dòng máy không được kết thúc bằng dấu chấm.")
    stem_upper = cleaned.split(".", 1)[0].upper()
    if stem_upper in _RESERVED_WIN_NAMES or cleaned.upper() in _RESERVED_VAULT_NAMES:
        raise ValueError(f"Tên '{cleaned}' trùng tên hệ thống hoặc thư mục lưu trữ, hãy chọn tên khác.")
    return cleaned


def extract_canonical_model_code(token_or_filename: str) -> str:
    """Normalize a firmware ZIP filename or raw code token into its canonical dictionary code."""
    raw = str(token_or_filename or "").strip()
    if not raw:
        return ""
    stem = os.path.splitext(os.path.basename(raw))[0].upper()
    prefix = stem.split("_", 1)[0].strip()
    if not prefix or not re.fullmatch(r"[A-Z0-9]+", prefix):
        return ""
    if len(prefix) == 5 and prefix.startswith("S"):
        return prefix[1:]
    if len(prefix) == 4 and prefix[0] in ("S", "D"):
        return "0" + prefix[1:]
    if len(prefix) == 3:
        return "0" + prefix
    if len(prefix) == 4:
        return prefix
    return ""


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
        shared_json_path: Optional[str] = None,
    ) -> None:
        is_default_prod = dict_excel_path is None and cache_file is None
        self.dict_excel_path = dict_excel_path if dict_excel_path is not None else _cfg.MACHINE_DICT_EXCEL_PATH
        self.cache_file = cache_file if cache_file is not None else _cfg.MACHINE_CACHE_FILE
        self.warning_soft_root = warning_soft_root if warning_soft_root is not None else _cfg.WARNING_SOFT_ROOT
        if shared_json_path is not None:
            self.shared_json_path = shared_json_path
        elif is_default_prod and _cfg.SHARED_APP_DATA_DIR:
            self.shared_json_path = os.path.join(_cfg.SHARED_APP_DATA_DIR, "custom_machine_codes.json")
        else:
            self.shared_json_path = ""
        self.code_to_folder: Dict[str, str] = dict(BUILTIN_CODE_TO_FOLDER)
        self._custom_code_to_folder: Dict[str, str] = {}
        self._cached_excel_mtime_ns: Optional[int] = None
        self._cached_shared_mtime_ns: Optional[int] = None
        self._cached_vault_folders: Optional[List[str]] = None
        self._cache_loaded: bool = False
        self._load_cache()
        self._load_shared_json()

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
                raw_shared_mtime = data.get("shared_mtime_ns")
                if isinstance(raw_shared_mtime, int):
                    self._cached_shared_mtime_ns = raw_shared_mtime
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
                        "shared_mtime_ns": self._cached_shared_mtime_ns,
                        "vault_folders": self._cached_vault_folders,
                    },
                    f,
                    ensure_ascii=False,
                    indent=2,
                )
        except Exception as exc:
            write_log(f"Failed saving machine catalog cache: {exc}", error=True)

    def _load_shared_json(self) -> bool:
        if not self.shared_json_path or not os.path.isfile(self.shared_json_path):
            return False
        try:
            with open(self.shared_json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                custom_map = data.get("code_to_folder")
                if isinstance(custom_map, dict):
                    for k, v in custom_map.items():
                        code = str(k).strip().upper()
                        folder = str(v).strip()
                        if code and folder:
                            self._custom_code_to_folder[code] = folder
                            self.code_to_folder[code] = folder
            self._cached_shared_mtime_ns = os.stat(self.shared_json_path).st_mtime_ns
            return True
        except Exception as exc:
            write_log(f"Failed loading shared custom machine codes: {exc}", error=True)
            return False

    def _save_shared_json(self, new_folder: str) -> bool:
        if not self.shared_json_path:
            return False
        merged_codes: Dict[str, str] = {}
        machines: List[str] = []
        if os.path.isfile(self.shared_json_path):
            try:
                with open(self.shared_json_path, "r", encoding="utf-8") as f:
                    old_data = json.load(f)
                if isinstance(old_data, dict):
                    old_map = old_data.get("code_to_folder")
                    if isinstance(old_map, dict):
                        for k, v in old_map.items():
                            merged_codes[str(k).strip().upper()] = str(v).strip()
                    old_machines = old_data.get("machines")
                    if isinstance(old_machines, list):
                        machines = [str(m).strip() for m in old_machines if str(m).strip()]
            except Exception as exc:
                write_log(f"Failed reading existing shared custom machine codes: {exc}", error=True)
        for k, v in self._custom_code_to_folder.items():
            merged_codes[k] = v
        if new_folder and new_folder.lower() not in {m.lower() for m in machines}:
            machines.append(new_folder)
        tmp_path = f"{self.shared_json_path}.tmp"
        try:
            parent = os.path.dirname(self.shared_json_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "code_to_folder": dict(sorted(merged_codes.items())),
                        "machines": sorted(machines, key=lambda s: s.lower()),
                    },
                    f,
                    ensure_ascii=False,
                    indent=2,
                )
            os.replace(tmp_path, self.shared_json_path)
            self._cached_shared_mtime_ns = os.stat(self.shared_json_path).st_mtime_ns
            return True
        except Exception as exc:
            write_log(f"Failed saving shared custom machine codes: {exc}", error=True)
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except OSError:
                pass
            return False

    def ensure_loaded(self) -> bool:
        """Sync from Excel/shared JSON when cache is missing, stale, or vault folders changed."""
        shared_changed = False
        if self.shared_json_path and os.path.isfile(self.shared_json_path):
            try:
                cur_shared_mtime = os.stat(self.shared_json_path).st_mtime_ns
                if self._cached_shared_mtime_ns != cur_shared_mtime:
                    shared_changed = True
            except OSError:
                pass

        if not self.dict_excel_path or not os.path.isfile(self.dict_excel_path):
            if shared_changed:
                self._load_shared_json()
                self._save_cache()
            return bool(self._cache_loaded or shared_changed)
        try:
            cur_mtime = os.stat(self.dict_excel_path).st_mtime_ns
        except OSError:
            if shared_changed:
                self._load_shared_json()
                self._save_cache()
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
        if shared_changed:
            self._load_shared_json()
            self._save_cache()
        return True

    def sync_from_excel(self, warning_soft_root: Optional[str] = None) -> tuple[bool, str]:
        """Refresh 4-char machine code mappings from pm_sosanhbom file_loaimay_nhommail.xlsx."""
        if not self.dict_excel_path or not os.path.isfile(self.dict_excel_path):
            self._load_shared_json()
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
            # Keep shared custom codes layered on top so locked-Excel entries are never lost
            self._load_shared_json()
            for k, v in self._custom_code_to_folder.items():
                self.code_to_folder[k] = v
            self._save_cache()
            return True, f"Đã đồng bộ {added} mã máy từ từ điển."
        except Exception as exc:
            write_log(f"Machine catalog sync error: {exc}", error=True)
            self._load_shared_json()
            return False, str(exc)
        finally:
            if wb is not None:
                wb.close()

    def register_machine_model(
        self,
        machine_name: str,
        raw_codes: Sequence[str] | str = (),
        warning_soft_root: Optional[str] = None,
    ) -> RegisterMachineResult:
        """Create <vault>/<machine_name>/{ZIP_GOC,DA_GIAI_NEN,OLD} and persist codes to Excel + shared JSON."""
        folder_name = validate_machine_name(machine_name)
        vault_root = warning_soft_root if warning_soft_root is not None else self.warning_soft_root
        if not vault_root:
            raise ValueError("Chưa cấu hình đường dẫn kho phần mềm (WARNING) SOFT.")

        vault_abs = os.path.abspath(vault_root)
        folder_path = os.path.abspath(os.path.join(vault_abs, folder_name))
        if os.path.normcase(os.path.commonpath([folder_path, vault_abs])) != os.path.normcase(vault_abs):
            raise ValueError("Tên dòng máy không hợp lệ (nằm ngoài thư mục kho).")

        for sub in ("", "ZIP_GOC", "DA_GIAI_NEN", "OLD"):
            target = os.path.join(folder_path, sub) if sub else folder_path
            os.makedirs(target, exist_ok=True)

        if isinstance(raw_codes, str):
            tokens = [t for t in re.split(r"[;,\s\r\n]+", raw_codes) if t.strip()]
        else:
            tokens = [str(t).strip() for t in raw_codes if str(t).strip()]

        codes_added: List[str] = []
        seen: set[str] = set()
        for tok in tokens:
            canon = extract_canonical_model_code(tok)
            if canon and canon not in seen:
                seen.add(canon)
                codes_added.append(canon)
                self.code_to_folder[canon] = folder_name
                self._custom_code_to_folder[canon] = folder_name

        excel_updated = False
        excel_locked_note = ""
        if self.dict_excel_path and os.path.isfile(self.dict_excel_path):
            wb = None
            try:
                wb = openpyxl.load_workbook(self.dict_excel_path)
                sheet_name = "Master" if "Master" in wb.sheetnames else wb.sheetnames[0]
                ws = wb[sheet_name]
                matched_row = None
                for row_idx in range(2, ws.max_row + 1):
                    cell_name = ws.cell(row=row_idx, column=1).value
                    if cell_name and str(cell_name).strip().lower() == folder_name.lower():
                        matched_row = row_idx
                        break
                if matched_row is not None:
                    existing_raw = ws.cell(row=matched_row, column=4).value
                    merged: List[str] = []
                    merged_seen: set[str] = set()
                    if existing_raw:
                        for part in re.split(r"[;,]", str(existing_raw)):
                            c = part.strip().upper()
                            if c and c not in merged_seen:
                                merged_seen.add(c)
                                merged.append(c)
                    for c in codes_added:
                        if c not in merged_seen:
                            merged_seen.add(c)
                            merged.append(c)
                    ws.cell(row=matched_row, column=4, value="; ".join(merged) if merged else None)
                else:
                    ws.append([folder_name, None, None, "; ".join(codes_added) if codes_added else None])
                wb.save(self.dict_excel_path)
                self._cached_excel_mtime_ns = os.stat(self.dict_excel_path).st_mtime_ns
                excel_updated = True
            except (PermissionError, OSError) as exc:
                write_log(f"Excel dictionary locked while saving {folder_name}: {exc}", error=True)
                excel_locked_note = "File Excel đang được người khác mở nên tạm lưu qua file chung nội bộ."
            except Exception as exc:
                write_log(f"Excel dictionary update error for {folder_name}: {exc}", error=True)
                excel_locked_note = f"Chưa ghi được vào Excel ({exc}), đã tạm lưu qua file chung nội bộ."
            finally:
                if wb is not None:
                    wb.close()

        shared_json_updated = self._save_shared_json(folder_name)
        self._cached_vault_folders = _read_existing_vault_folders(vault_abs)
        self._cache_loaded = True
        self._save_cache()

        parts = [f"Đã sẵn sàng thư mục {folder_name} (gồm ZIP_GOC, DA_GIAI_NEN, OLD)."]
        if codes_added:
            parts.append(f"Đã lưu mã: {', '.join(codes_added)}.")
        if excel_updated:
            parts.append("Đã cập nhật vào file từ điển Excel.")
        elif excel_locked_note:
            parts.append(excel_locked_note)
        elif shared_json_updated:
            parts.append("Đã lưu vào danh sách mã chung nội bộ.")

        return RegisterMachineResult(
            folder_name=folder_name,
            folder_path=folder_path,
            codes_added=codes_added,
            excel_updated=excel_updated,
            shared_json_updated=shared_json_updated,
            message="\n".join(parts),
        )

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
