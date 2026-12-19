"""Lean stdlib-only update launcher for USB Software Manager.

No Tkinter or PyQt5 imports so the compiled onefile executable stays small (< 10 MB):
- Supports --wait-for-pid <pid> for deterministic restart handoff.
- Uses a per-install-root Windows Named Mutex preventing double-click staging races.
- Shows a pure Win32 ctypes progress window only while applying a pending update.
- Supports NTFS hardlinks + unlink-before-extract + single-pass SHA-256 verification.
- Supports 1-hop direct jump to latest.json delta and two-tier full .mpupdate fallback.
- Atomically self-syncs root USBSoftManager_Launcher.exe from apps/<ver>/launcher/.
- Releases the update mutex before launching the GUI app so in-app updates never deadlock.
"""

from __future__ import annotations

import ctypes
import datetime
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

for _s_name in ("stdout", "stderr"):
    if getattr(sys, _s_name, None) is None:
        try:
            setattr(sys, _s_name, open(os.devnull, "w", encoding="utf-8", errors="replace"))
        except OSError:
            pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [Launcher]: %(message)s",
)
logger = logging.getLogger("USBSoftManager_Launcher")

LAUNCHER_EXE_NAME = "USBSoftManager_Launcher.exe"
APP_EXE_NAME = "USBSoftManager_App.exe"
MAX_EXTRACTED_BYTES = 512 * 1024 * 1024
MAX_EXTRACTED_FILES = 20_000
CHUNK_BYTES = 65536

_IN_PROCESS_LOCK_GUARD = threading.Lock()
_IN_PROCESS_HELD_LOCKS: set[str] = set()


def _link_or_copy(src: Path, dst: Path) -> None:
    """Hardlink immutable file on the same NTFS volume, falling back to shutil.copy2."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.unlink(missing_ok=True)
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


class _UpdateInstanceLock:
    """Per-install-root single-instance lock avoiding overlapping staging runs."""

    def __init__(
        self,
        key: str,
        *,
        handle: Any = None,
        kernel32: Any = None,
        lock_file: Optional[Path] = None,
    ) -> None:
        self.key = key
        self._handle = handle
        self._kernel32 = kernel32
        self._lock_file = lock_file
        self._released = False

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        try:
            if self._handle and self._kernel32 is not None:
                try:
                    self._kernel32.ReleaseMutex(self._handle)
                except Exception:
                    pass
                try:
                    self._kernel32.CloseHandle(self._handle)
                except Exception:
                    pass
            if self._lock_file is not None:
                try:
                    self._lock_file.unlink(missing_ok=True)
                except OSError:
                    pass
        finally:
            with _IN_PROCESS_LOCK_GUARD:
                _IN_PROCESS_HELD_LOCKS.discard(self.key)


def _acquire_update_lock(install_root: Path) -> Optional[_UpdateInstanceLock]:
    """Acquire non-blocking per-install-root lock; return None if another instance holds it."""
    norm_root = str(Path(install_root).resolve()).lower()
    digest = hashlib.sha256(norm_root.encode("utf-8")).hexdigest()[:16]
    lock_key = f"Local\\USBSoftManager_Update_{digest}"

    with _IN_PROCESS_LOCK_GUARD:
        if lock_key in _IN_PROCESS_HELD_LOCKS:
            return None
        _IN_PROCESS_HELD_LOCKS.add(lock_key)

    if sys.platform == "win32":
        from ctypes import wintypes

        try:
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
            if not handle:
                return _UpdateInstanceLock(lock_key)
            wait_res = kernel32.WaitForSingleObject(handle, 0)
            if wait_res in (0x00000000, 0x00000080):  # WAIT_OBJECT_0 / WAIT_ABANDONED
                return _UpdateInstanceLock(lock_key, handle=handle, kernel32=kernel32)
            kernel32.CloseHandle(handle)
            with _IN_PROCESS_LOCK_GUARD:
                _IN_PROCESS_HELD_LOCKS.discard(lock_key)
            return None
        except Exception as exc:
            logger.debug("Win32 mutex fallback cleanly: %s", exc)
            return _UpdateInstanceLock(lock_key)

    lock_dir = Path(install_root).resolve() / ".updates"
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock_path = lock_dir / f"update_{digest}.lock"
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        try:
            os.write(fd, str(os.getpid()).encode("ascii", errors="ignore"))
        finally:
            os.close(fd)
        return _UpdateInstanceLock(lock_key, lock_file=lock_path)
    except FileExistsError:
        with _IN_PROCESS_LOCK_GUARD:
            _IN_PROCESS_HELD_LOCKS.discard(lock_key)
        return None
    except OSError:
        return _UpdateInstanceLock(lock_key)


class _UpdateProgressSplash:
    """Zero-dependency pure Win32 ctypes progress window shown while promoting an update."""

    _WM_DESTROY = 0x0002
    _WM_PAINT = 0x000F
    _WM_CLOSE = 0x0010
    _WM_ERASEBKGND = 0x0014
    _WM_APP_UPDATE = 0x8001

    def __init__(self, target_version: str) -> None:
        self._target_version = str(target_version or "").strip()
        self._title = f"Đang cập nhật Phần mềm USB lên v{self._target_version}..."
        self._detail = "Đang chuẩn bị tệp ứng dụng..."
        self._pct = 5
        self._state_lock = threading.Lock()
        self._ready = threading.Event()
        self._closed = False
        self._hwnd = None
        self._thread: Optional[threading.Thread] = None
        self._wndproc_ref = None
        self._user32 = None
        self._enabled = (
            sys.platform == "win32"
            and not os.environ.get("PYTEST_CURRENT_TEST")
            and os.environ.get("USB_SOFT_LAUNCHER_NO_SPLASH") != "1"
        )

    def start(self) -> None:
        if not self._enabled or self._thread is not None:
            return
        try:
            self._thread = threading.Thread(
                target=self._run_window_loop,
                name="usb-launcher-splash",
                daemon=True,
            )
            self._thread.start()
            self._ready.wait(timeout=1.0)
        except Exception:
            self._enabled = False

    def update(self, detail: str, pct: int) -> None:
        if not self._enabled or self._closed:
            return
        with self._state_lock:
            self._detail = str(detail or "")
            self._pct = max(0, min(100, int(pct)))
        hwnd = self._hwnd
        user32 = self._user32
        if hwnd and user32 is not None:
            try:
                user32.PostMessageW(hwnd, self._WM_APP_UPDATE, 0, 0)
            except Exception:
                pass

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        hwnd = self._hwnd
        user32 = self._user32
        if hwnd and user32 is not None:
            try:
                user32.PostMessageW(hwnd, self._WM_CLOSE, 0, 0)
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            try:
                self._thread.join(timeout=1.5)
            except Exception:
                pass

    def _run_window_loop(self) -> None:
        from ctypes import wintypes

        LRESULT = ctypes.c_ssize_t
        WPARAM = ctypes.c_size_t
        LPARAM = ctypes.c_ssize_t
        HCURSOR = wintypes.HANDLE
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM)

        class WNDCLASSEXW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.UINT),
                ("style", wintypes.UINT),
                ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON),
                ("hCursor", HCURSOR),
                ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR),
                ("hIconSm", wintypes.HICON),
            ]

        class PAINTSTRUCT(ctypes.Structure):
            _fields_ = [
                ("hdc", wintypes.HDC),
                ("fErase", wintypes.BOOL),
                ("rcPaint", wintypes.RECT),
                ("fRestore", wintypes.BOOL),
                ("fIncUpdate", wintypes.BOOL),
                ("rgbReserved", ctypes.c_byte * 32),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
        user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
        user32.LoadCursorW.restype = HCURSOR
        user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
        user32.RegisterClassExW.restype = wintypes.ATOM
        user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
        user32.UnregisterClassW.restype = wintypes.BOOL
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        user32.GetSystemMetrics.restype = ctypes.c_int
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL
        user32.UpdateWindow.argtypes = [wintypes.HWND]
        user32.UpdateWindow.restype = wintypes.BOOL
        user32.InvalidateRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT), wintypes.BOOL]
        user32.InvalidateRect.restype = wintypes.BOOL
        user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        user32.GetMessageW.restype = ctypes.c_int
        user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.TranslateMessage.restype = wintypes.BOOL
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.restype = LRESULT
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
        user32.PostMessageW.restype = wintypes.BOOL
        user32.PostQuitMessage.argtypes = [ctypes.c_int]
        user32.PostQuitMessage.restype = None
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        user32.DestroyWindow.restype = wintypes.BOOL
        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
        user32.DefWindowProcW.restype = LRESULT
        user32.BeginPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
        user32.BeginPaint.restype = wintypes.HDC
        user32.EndPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
        user32.EndPaint.restype = wintypes.BOOL
        user32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
        user32.FillRect.restype = ctypes.c_int
        user32.DrawTextW.argtypes = [wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.RECT), wintypes.UINT]
        user32.DrawTextW.restype = ctypes.c_int
        gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
        gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
        gdi32.CreateFontW.argtypes = [
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
            wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR,
        ]
        gdi32.CreateFontW.restype = wintypes.HFONT
        gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        gdi32.SelectObject.restype = wintypes.HGDIOBJ
        gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        gdi32.DeleteObject.restype = wintypes.BOOL
        gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
        gdi32.SetBkMode.restype = ctypes.c_int
        gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
        gdi32.SetTextColor.restype = wintypes.COLORREF

        self._user32 = user32
        width, height = 440, 136
        class_name = f"USBSoftManagerSplash_{os.getpid()}"
        hinst = kernel32.GetModuleHandleW(None)

        def _wndproc(hwnd: wintypes.HWND, msg: int, wparam: int, lparam: int) -> int:
            if msg == self._WM_ERASEBKGND:
                return 1
            if msg == self._WM_APP_UPDATE:
                user32.InvalidateRect(hwnd, None, False)
                return 0
            if msg == self._WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            if msg == self._WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            if msg == self._WM_PAINT:
                ps = PAINTSTRUCT()
                hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
                if hdc:
                    bg_brush = track_brush = fill_brush = accent_brush = None
                    font_head = font_sub = None
                    try:
                        with self._state_lock:
                            title_txt = self._title
                            detail_txt = self._detail
                            pct_val = self._pct

                        bg_brush = gdi32.CreateSolidBrush(0x002A170F)
                        accent_brush = gdi32.CreateSolidBrush(0x00F8BD38)
                        track_brush = gdi32.CreateSolidBrush(0x00554133)
                        fill_brush = gdi32.CreateSolidBrush(0x00E9A50E)

                        user32.FillRect(hdc, ctypes.byref(wintypes.RECT(0, 0, width, height)), bg_brush)
                        user32.FillRect(hdc, ctypes.byref(wintypes.RECT(0, 0, width, 4)), accent_brush)

                        gdi32.SetBkMode(hdc, 1)
                        font_head = gdi32.CreateFontW(-17, 0, 0, 0, 700, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
                        font_sub = gdi32.CreateFontW(-13, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")

                        old_font = gdi32.SelectObject(hdc, font_head) if font_head else None
                        gdi32.SetTextColor(hdc, 0x00FCF8F1)
                        user32.DrawTextW(hdc, title_txt, -1, ctypes.byref(wintypes.RECT(22, 20, width - 22, 50)), 0x8024)

                        if font_sub:
                            gdi32.SelectObject(hdc, font_sub)
                        gdi32.SetTextColor(hdc, 0x00E1D5CB)
                        user32.DrawTextW(
                            hdc,
                            f"{detail_txt} ({pct_val}%)",
                            -1,
                            ctypes.byref(wintypes.RECT(22, 56, width - 22, 82)),
                            0x8024,
                        )
                        if old_font:
                            gdi32.SelectObject(hdc, old_font)

                        bar_left, bar_top, bar_right, bar_bottom = 22, 94, width - 22, 108
                        user32.FillRect(hdc, ctypes.byref(wintypes.RECT(bar_left, bar_top, bar_right, bar_bottom)), track_brush)
                        fill_w = max(6, int(((bar_right - bar_left) * pct_val) / 100))
                        user32.FillRect(
                            hdc,
                            ctypes.byref(wintypes.RECT(bar_left, bar_top, min(bar_right, bar_left + fill_w), bar_bottom)),
                            fill_brush,
                        )
                    finally:
                        for g_obj in (font_head, font_sub, bg_brush, accent_brush, track_brush, fill_brush):
                            if g_obj:
                                gdi32.DeleteObject(g_obj)
                        user32.EndPaint(hwnd, ctypes.byref(ps))
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = WNDPROC(_wndproc)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.style = 0x0003
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(32512))
        wc.lpszClassName = class_name

        if not user32.RegisterClassExW(ctypes.byref(wc)):
            self._ready.set()
            return

        try:
            screen_w = user32.GetSystemMetrics(0) or 1280
            screen_h = user32.GetSystemMetrics(1) or 720
            pos_x = max(0, (screen_w - width) // 2)
            pos_y = max(0, (screen_h - height) // 2)
            hwnd = user32.CreateWindowExW(
                0x00000088,
                class_name,
                "USB Soft Manager Updater",
                0x90800000,
                pos_x,
                pos_y,
                width,
                height,
                None,
                None,
                hinst,
                None,
            )
            self._hwnd = hwnd
            if not hwnd:
                self._ready.set()
                return
            if self._closed:
                user32.DestroyWindow(hwnd)
                self._ready.set()
                return
            user32.ShowWindow(hwnd, 5)
            user32.UpdateWindow(hwnd)
            self._ready.set()

            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            self._hwnd = None
            self._ready.set()
            try:
                user32.UnregisterClassW(class_name, hinst)
            except Exception:
                pass


def compute_sha256(file_path: Path) -> str:
    hasher = hashlib.sha256()
    with open(file_path, "rb") as fp:
        while chunk := fp.read(CHUNK_BYTES):
            hasher.update(chunk)
    return hasher.hexdigest().lower()


def _parse_ver_tuple(v_str: str) -> Tuple[int, ...]:
    if not v_str or not isinstance(v_str, str):
        return (0,)
    clean = re.sub(r"[^\d.]", "", v_str.strip())
    if not clean:
        return (0,)
    try:
        return tuple(int(p) for p in clean.split(".") if p) or (0,)
    except ValueError:
        return (0,)


def _is_version_greater(candidate_ver: str, current_ver: str) -> bool:
    t1 = list(_parse_ver_tuple(candidate_ver))
    t2 = list(_parse_ver_tuple(current_ver))
    max_len = max(len(t1), len(t2))
    t1.extend([0] * (max_len - len(t1)))
    t2.extend([0] * (max_len - len(t2)))
    return tuple(t1) > tuple(t2)


def _is_safe_rel_path(path_str: str) -> bool:
    if not path_str or not isinstance(path_str, str) or "\0" in path_str:
        return False
    norm = path_str.strip().replace("\\", "/")
    if not norm or norm.startswith("/") or (len(norm) > 1 and norm[1] == ":"):
        return False
    return ".." not in norm.split("/")


def parse_wait_for_pid_args(argv: List[str]) -> Tuple[Optional[int], List[str]]:
    """Extract --wait-for-pid <pid> (or --wait-for-pid=<pid>) and return remaining args."""
    wait_pid: Optional[int] = None
    filtered: List[str] = []
    idx = 0
    while idx < len(argv):
        arg = argv[idx]
        if arg == "--wait-for-pid" and idx + 1 < len(argv):
            raw_pid = argv[idx + 1].strip()
            if raw_pid.isdigit():
                wait_pid = int(raw_pid)
            idx += 2
            continue
        if arg.startswith("--wait-for-pid="):
            raw_pid = arg.split("=", 1)[1].strip()
            if raw_pid.isdigit():
                wait_pid = int(raw_pid)
            idx += 1
            continue
        filtered.append(arg)
        idx += 1
    return wait_pid, filtered


def wait_for_process_exit(pid: int, timeout_sec: float = 15.0) -> bool:
    """Wait deterministically for parent process PID to exit."""
    if pid <= 0 or pid == os.getpid():
        return True
    if sys.platform == "win32":
        try:
            from ctypes import wintypes

            SYNCHRONIZE = 0x00100000
            WAIT_OBJECT_0 = 0x00000000
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            kernel32.WaitForSingleObject.restype = wintypes.DWORD
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            handle = kernel32.OpenProcess(SYNCHRONIZE, False, int(pid))
            if not handle:
                return True
            try:
                res = kernel32.WaitForSingleObject(handle, int(max(0.0, timeout_sec) * 1000))
                return res == WAIT_OBJECT_0
            finally:
                kernel32.CloseHandle(handle)
        except Exception as exc:
            logger.debug("Win32 WaitForSingleObject fallback: %s", exc)

    deadline = time.monotonic() + max(0.0, timeout_sec)
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            return True
        time.sleep(0.1)
    return False


def _log_launcher_warning(install_root: Path, msg: str) -> None:
    logger.warning(msg)
    try:
        log_dir = install_root / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        with open(log_dir / "launcher_error.log", "a", encoding="utf-8") as fp:
            fp.write(f"[{datetime.datetime.now().isoformat()}] {msg}\n")
    except Exception:
        pass


def _cleanup_stale_launcher_files(install_root: Path) -> None:
    for pattern in (f"{LAUNCHER_EXE_NAME}.old*", f"{LAUNCHER_EXE_NAME}.new"):
        for cand in install_root.glob(pattern):
            try:
                if cand.is_file():
                    cand.unlink(missing_ok=True)
            except OSError:
                pass


def _write_launcher_update_status(
    install_root: Path,
    *,
    ok: bool,
    target_version: str,
    active_version: str,
    error: str = "",
    mode: str = "",
) -> None:
    try:
        updates_dir = install_root / ".updates"
        updates_dir.mkdir(parents=True, exist_ok=True)
        status_path = updates_dir / "last_launcher_status.json"
        tmp_path = updates_dir / f"last_launcher_status.{os.getpid()}.tmp"
        payload = {
            "ok": bool(ok),
            "target_version": str(target_version or ""),
            "active_version": str(active_version or ""),
            "error": str(error or "").strip()[:240],
            "mode": str(mode or ""),
            "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat() + "Z",
        }
        tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_path.replace(status_path)
    except OSError:
        pass


def _read_latest_catalog(source_location: str) -> Optional[Dict[str, Any]]:
    loc = str(source_location or "").strip()
    if not loc:
        return None
    try:
        if loc.startswith(("http://", "https://")):
            url = loc.rstrip("/") + "/latest.json"
            with urllib.request.urlopen(url, timeout=5) as resp:
                if getattr(resp, "status", 200) != 200:
                    return None
                raw_data = json.loads(resp.read().decode("utf-8"))
        else:
            cat_file = Path(loc) / "latest.json"
            if not cat_file.is_file():
                return None
            raw_data = json.loads(cat_file.read_text(encoding="utf-8"))
    except Exception:
        return None

    if not isinstance(raw_data, dict):
        return None
    version = str(raw_data.get("version") or "").strip()
    pkg_name = str(raw_data.get("package") or raw_data.get("package_name") or "").strip()
    pkg_sha = str(raw_data.get("sha256") or raw_data.get("package_sha256") or "").strip().lower()
    pkg_size = raw_data.get("size") or raw_data.get("package_size") or 0
    if (
        not version
        or not pkg_name
        or not _is_safe_rel_path(pkg_name)
        or len(pkg_sha) != 64
        or not re.match(r"^[0-9a-f]{64}$", pkg_sha)
        or not isinstance(pkg_size, int)
        or pkg_size <= 0
    ):
        return None
    return {
        "version": version,
        "package": pkg_name,
        "sha256": pkg_sha,
        "size": pkg_size,
        "deltas": raw_data.get("deltas") if isinstance(raw_data.get("deltas"), dict) else {},
        "source_location": loc,
    }


def _discover_fallback_source_locations(install_root: Path, primary_src: str, active_ver: str) -> List[str]:
    locs: List[str] = []
    seen: set[str] = set()

    def _add(val: str) -> None:
        cleaned = str(val or "").strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            locs.append(cleaned)

    _add(primary_src)
    for cfg_path in (
        install_root / "update_sources.json",
        install_root / "apps" / active_ver / "update_sources.json",
        install_root / "update_sources.default.json",
    ):
        if not cfg_path.is_file():
            continue
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            for src in cfg.get("sources") or []:
                if isinstance(src, dict) and src.get("enabled", True):
                    _add(str(src.get("location") or ""))
        except Exception:
            continue
    return locs


def _download_verified_from_source(
    src_loc: str,
    pkg_name: str,
    expected_sha: str,
    expected_size: int,
    dest_dir: Path,
) -> Path:
    if not _is_safe_rel_path(pkg_name):
        raise RuntimeError(f"Unsafe package path: {pkg_name}")
    loc = str(src_loc or "").strip()
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / pkg_name
    exp_sha = str(expected_sha or "").strip().lower()
    if dest.is_file() and (expected_size <= 0 or dest.stat().st_size == expected_size):
        if not exp_sha or compute_sha256(dest) == exp_sha:
            return dest

    part = dest.with_suffix(dest.suffix + ".part")
    part.unlink(missing_ok=True)
    try:
        if loc.startswith(("http://", "https://")):
            url = loc.rstrip("/") + "/" + pkg_name
            with urllib.request.urlopen(url, timeout=30) as r, open(part, "wb") as out_f:
                shutil.copyfileobj(r, out_f, CHUNK_BYTES)
        else:
            shutil.copy2(Path(loc) / pkg_name, part)
        if expected_size > 0 and part.stat().st_size != expected_size:
            raise RuntimeError(f"Downloaded size mismatch for {pkg_name}")
        if exp_sha and compute_sha256(part) != exp_sha:
            raise RuntimeError(f"Downloaded SHA-256 mismatch for {pkg_name}")
        part.replace(dest)
        return dest
    except Exception:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _sync_bundled_launcher(
    install_root: Path,
    app_dir: Path,
    *,
    create_if_missing: bool = False,
) -> bool:
    """Atomically upgrade root USBSoftManager_Launcher.exe from apps/<ver>/launcher/."""
    bundled = app_dir / "launcher" / LAUNCHER_EXE_NAME
    root_exe = install_root / LAUNCHER_EXE_NAME
    if not bundled.is_file():
        return False
    if not root_exe.is_file() and not create_if_missing:
        return False

    bundled_sha = compute_sha256(bundled)
    if root_exe.is_file() and compute_sha256(root_exe) == bundled_sha:
        return False

    tmp_new = install_root / f"{LAUNCHER_EXE_NAME}.new"
    backup_old = install_root / f"{LAUNCHER_EXE_NAME}.old"
    if backup_old.exists():
        try:
            backup_old.unlink()
        except OSError:
            backup_old = install_root / f"{LAUNCHER_EXE_NAME}.old.{os.getpid()}"

    moved_old = False
    try:
        shutil.copy2(bundled, tmp_new)
        if compute_sha256(tmp_new) != bundled_sha:
            raise RuntimeError("Launcher staging SHA-256 verification failed.")
        if root_exe.exists():
            os.replace(str(root_exe), str(backup_old))
            moved_old = True
        os.replace(str(tmp_new), str(root_exe))
        if compute_sha256(root_exe) != bundled_sha:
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


def _install_archive_atomically(
    install_root: Path,
    pkg_path: Path,
    expected_sha256: str,
    expected_size: int,
    active_ver: str,
    *,
    on_progress: Optional[Callable[[str, int], None]] = None,
) -> bool:
    def _report(detail: str, pct: int) -> None:
        if on_progress is not None:
            try:
                on_progress(detail, pct)
            except Exception:
                pass

    if not pkg_path.is_file():
        raise FileNotFoundError(f"Cached package missing: {pkg_path}")
    _report("Đang kiểm tra toàn vẹn gói cập nhật...", 5)
    if expected_size > 0 and pkg_path.stat().st_size != expected_size:
        raise RuntimeError(f"Package size mismatch for {pkg_path.name}")
    if expected_sha256 and compute_sha256(pkg_path) != expected_sha256.lower():
        raise RuntimeError(f"Package SHA-256 mismatch for {pkg_path.name}")

    apps_dir = install_root / "apps"
    staging_root = install_root / ".staging"
    is_delta = False
    delta_base = ""
    delta_files_set: set[str] = set()

    with zipfile.ZipFile(pkg_path, "r") as zf:
        infos = zf.infolist()
        if len(infos) > MAX_EXTRACTED_FILES:
            raise RuntimeError("Archive exceeds maximum file entry count.")
        total_uncompressed = 0
        for inf in infos:
            if not _is_safe_rel_path(inf.filename):
                raise RuntimeError(f"Unsafe archive entry: {inf.filename}")
            if (inf.external_attr >> 16) & 0o120000 == 0o120000:
                raise RuntimeError(f"Symlink forbidden in archive: {inf.filename}")
            total_uncompressed += inf.file_size
            if total_uncompressed > MAX_EXTRACTED_BYTES:
                raise RuntimeError("Archive exceeds uncompressed size ceiling.")

        names = zf.namelist()
        if "manifest.json" not in names:
            raise RuntimeError("Missing manifest.json in update package.")
        manifest_data = json.loads(zf.read("manifest.json").decode("utf-8"))
        target_ver = str(manifest_data.get("version") or "").strip()
        if not target_ver or not _is_version_greater(target_ver, active_ver):
            return False

        manifest_files = manifest_data.get("files")
        if not isinstance(manifest_files, dict):
            raise RuntimeError("Invalid manifest files map.")
        manifest_keys = {k.replace("\\", "/"): v for k, v in manifest_files.items()}
        entrypoint = str(manifest_data.get("entrypoint") or APP_EXE_NAME)
        if not _is_safe_rel_path(entrypoint):
            raise RuntimeError(f"Unsafe entrypoint: {entrypoint}")

        if "delta_meta.json" in names:
            is_delta = True
            d_meta = json.loads(zf.read("delta_meta.json").decode("utf-8"))
            if not isinstance(d_meta, dict) or d_meta.get("package_type") != "delta":
                raise RuntimeError("Invalid delta_meta.json.")
            delta_base = str(d_meta.get("base_version") or "").strip()
            raw_df = d_meta.get("delta_files")
            if not delta_base or not isinstance(raw_df, list):
                raise RuntimeError("Delta metadata missing base_version or delta_files.")
            for df in raw_df:
                if not isinstance(df, str) or not _is_safe_rel_path(df):
                    raise RuntimeError(f"Unsafe delta file path: {df}")
                norm_df = df.replace("\\", "/")
                if norm_df not in manifest_keys:
                    raise RuntimeError(f"Delta file not in target manifest: {norm_df}")
                delta_files_set.add(norm_df)

        staged_dir = staging_root / target_ver
        if staged_dir.exists():
            shutil.rmtree(staged_dir, ignore_errors=True)
        staged_dir.mkdir(parents=True, exist_ok=True)
        staged_dir_resolved = staged_dir.resolve()

        try:
            if is_delta:
                base_dir = (apps_dir / delta_base).resolve()
                if not (base_dir / "manifest.json").is_file():
                    raise RuntimeError(f"Base version {delta_base} missing at {base_dir}")
                unchanged_keys = [k for k in manifest_keys if k not in delta_files_set]
                total_unchanged = max(1, len(unchanged_keys))
                _report(f"Đang liên kết nhanh {len(unchanged_keys)} tệp nền...", 15)
                for idx_u, rel_k in enumerate(unchanged_keys, start=1):
                    src_p = (base_dir / rel_k).resolve()
                    src_p.relative_to(base_dir)
                    if not src_p.is_file():
                        raise RuntimeError(f"Missing unchanged base file: {rel_k}")
                    dst_p = (staged_dir / rel_k).resolve()
                    dst_p.relative_to(staged_dir_resolved)
                    _link_or_copy(src_p, dst_p)
                    if idx_u % 250 == 0 or idx_u == total_unchanged:
                        pct = 15 + int((idx_u * 30) / total_unchanged)
                        _report(f"Đang liên kết tệp nền ({idx_u}/{total_unchanged})...", pct)

            total_infos = max(1, len(infos))
            _report("Đang giải nén các tệp thay đổi...", 45)
            for idx_i, inf in enumerate(infos, start=1):
                rel_clean = inf.filename.replace("\\", "/")
                dest_p = (staged_dir / rel_clean).resolve()
                dest_p.relative_to(staged_dir_resolved)
                if inf.is_dir():
                    dest_p.mkdir(parents=True, exist_ok=True)
                    continue
                dest_p.parent.mkdir(parents=True, exist_ok=True)
                # Always unlink before opening so NTFS hardlinked base files are never overwritten in place
                dest_p.unlink(missing_ok=True)
                with zf.open(inf, "r") as s_fp, open(dest_p, "wb") as d_fp:
                    while chunk := s_fp.read(CHUNK_BYTES):
                        d_fp.write(chunk)
                if idx_i % 100 == 0 or idx_i == total_infos:
                    pct = 45 + int((idx_i * 15) / total_infos)
                    _report(f"Đang giải nén ({idx_i}/{total_infos})...", pct)

            if is_delta:
                (staged_dir / "delta_meta.json").unlink(missing_ok=True)

            actual_rels = {
                p.relative_to(staged_dir).as_posix()
                for p in staged_dir.rglob("*")
                if p.is_file() and p.name != "manifest.json"
            }
            if actual_rels != set(manifest_keys.keys()):
                raise RuntimeError("Staged file set does not match manifest inventory.")
            total_manifest = max(1, len(manifest_keys))
            _report("Đang kiểm tra mã băm SHA-256...", 60)
            for idx_m, (rel_k, spec) in enumerate(manifest_keys.items(), start=1):
                f_p = staged_dir / rel_k
                exp_sz = int(spec.get("size", -1))
                exp_sha = str(spec.get("sha256") or "").lower()
                if f_p.stat().st_size != exp_sz or compute_sha256(f_p) != exp_sha:
                    raise RuntimeError(f"Integrity mismatch on staged file: {rel_k}")
                if idx_m % 200 == 0 or idx_m == total_manifest:
                    pct = 60 + int((idx_m * 32) / total_manifest)
                    _report(f"Đang xác thực toàn vẹn ({idx_m}/{total_manifest})...", pct)

            manifest_sha = compute_sha256(staged_dir / "manifest.json")
            final_app_dir = apps_dir / target_ver
            apps_dir.mkdir(parents=True, exist_ok=True)
            if final_app_dir.exists():
                shutil.rmtree(final_app_dir, ignore_errors=True)
            _report("Đang kích hoạt phiên bản mới...", 95)
            try:
                os.replace(str(staged_dir), str(final_app_dir))
            except OSError:
                shutil.move(str(staged_dir), str(final_app_dir))
        except Exception:
            shutil.rmtree(staged_dir, ignore_errors=True)
            raise

    curr_json = install_root / "current.json"
    prev_json = install_root / "previous.json"
    if curr_json.is_file():
        tmp_prev = prev_json.with_suffix(".tmp")
        shutil.copy2(curr_json, tmp_prev)
        tmp_prev.replace(prev_json)

    new_pointer = {
        "active_version": target_ver,
        "entrypoint": f"apps/{target_ver}/{entrypoint}",
        "manifest_sha256": manifest_sha,
        "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat() + "Z",
    }
    tmp_curr = curr_json.with_suffix(".tmp")
    tmp_curr.write_text(json.dumps(new_pointer, indent=2), encoding="utf-8")
    tmp_curr.replace(curr_json)

    try:
        _sync_bundled_launcher(
            install_root,
            final_app_dir,
            create_if_missing=getattr(sys, "frozen", False),
        )
    except Exception as sync_exc:
        _log_launcher_warning(install_root, f"Launcher binary self-sync skipped safely: {sync_exc}")

    _report(f"Hoàn tất cập nhật v{target_ver}! Đang mở ứng dụng...", 100)
    return True


def apply_pending_update_if_ready(
    install_root: Path,
    *,
    _lock_already_held: bool = False,
) -> bool:
    """Apply .updates/pending_update.json on startup with Fail-Closed fallback."""
    marker_path = install_root / ".updates" / "pending_update.json"
    if not marker_path.is_file():
        return False

    lock: Optional[_UpdateInstanceLock] = None
    if not _lock_already_held:
        lock = _acquire_update_lock(install_root)
        if lock is None:
            logger.info("Update lock held by another instance; skipping duplicate apply.")
            return False

    splash: Optional[_UpdateProgressSplash] = None
    target_ver = ""
    active_ver = "0.0.0"
    try:
        pending = json.loads(marker_path.read_text(encoding="utf-8"))
        if not isinstance(pending, dict):
            marker_path.unlink(missing_ok=True)
            return False

        curr_json = install_root / "current.json"
        if curr_json.is_file():
            active_ver = str(json.loads(curr_json.read_text(encoding="utf-8")).get("active_version") or "0.0.0")

        target_ver = str(pending.get("version") or "").strip()
        if not target_ver or not _is_version_greater(target_ver, active_ver):
            marker_path.unlink(missing_ok=True)
            return False

        splash = _UpdateProgressSplash(target_ver)
        splash.start()

        pkg_path = Path(str(pending.get("package_path") or ""))
        pkg_sha = str(pending.get("package_sha256") or "")
        pkg_size = int(pending.get("package_size") or 0)
        src_loc = str(pending.get("source_location") or "").strip()
        downloads_dir = install_root / ".updates" / "downloads"

        # 1. Direct 1-hop jump to latest.json delta when pending marker is behind latest
        if src_loc:
            latest_cat = _read_latest_catalog(src_loc)
            if latest_cat and _is_version_greater(latest_cat["version"], target_ver):
                delta_map = latest_cat.get("deltas") or {}
                direct_delta = delta_map.get(active_ver) if isinstance(delta_map, dict) else None
                if isinstance(direct_delta, dict):
                    d_name = str(direct_delta.get("package") or direct_delta.get("package_name") or "").strip()
                    d_sha = str(direct_delta.get("sha256") or direct_delta.get("package_sha256") or "").strip().lower()
                    d_size = int(direct_delta.get("size") or direct_delta.get("package_size") or 0)
                    if (
                        d_name
                        and _is_safe_rel_path(d_name)
                        and len(d_sha) == 64
                        and re.match(r"^[0-9a-f]{64}$", d_sha)
                        and d_size > 0
                    ):
                        try:
                            splash.update(f"Đang tải bản mới nhất v{latest_cat['version']}...", 8)
                            latest_delta_pkg = _download_verified_from_source(
                                latest_cat["source_location"], d_name, d_sha, d_size, downloads_dir
                            )
                            ok = _install_archive_atomically(
                                install_root,
                                latest_delta_pkg,
                                d_sha,
                                d_size,
                                active_ver,
                                on_progress=splash.update,
                            )
                            marker_path.unlink(missing_ok=True)
                            if ok:
                                _write_launcher_update_status(
                                    install_root,
                                    ok=True,
                                    target_version=latest_cat["version"],
                                    active_version=latest_cat["version"],
                                    mode="direct_latest_delta",
                                )
                            return ok
                        except Exception as jump_exc:
                            _log_launcher_warning(
                                install_root,
                                f"Direct jump to v{latest_cat['version']} skipped ({jump_exc}); trying v{target_ver}",
                            )

        try:
            ok = _install_archive_atomically(
                install_root,
                pkg_path,
                pkg_sha,
                pkg_size,
                active_ver,
                on_progress=splash.update,
            )
            marker_path.unlink(missing_ok=True)
            if ok:
                _write_launcher_update_status(
                    install_root,
                    ok=True,
                    target_version=target_ver,
                    active_version=target_ver,
                    mode="pending_primary",
                )
            return ok
        except Exception as primary_exc:
            fb_name = str(pending.get("fallback_package_name") or "").strip()
            fb_sha = str(pending.get("fallback_package_sha256") or "").strip()
            fb_size = int(pending.get("fallback_package_size") or 0)
            if pending.get("is_delta") and fb_name and fb_sha and fb_size > 0 and src_loc and _is_safe_rel_path(fb_name):
                _log_launcher_warning(
                    install_root,
                    f"Delta v{target_ver} failed ({primary_exc}); trying full fallback {fb_name}",
                )
                splash.update("Đang tải gói đầy đủ dự phòng...", 10)
                try:
                    fb_dest = _download_verified_from_source(src_loc, fb_name, fb_sha, fb_size, downloads_dir)
                    ok = _install_archive_atomically(
                        install_root,
                        fb_dest,
                        fb_sha,
                        fb_size,
                        active_ver,
                        on_progress=splash.update,
                    )
                    marker_path.unlink(missing_ok=True)
                    if ok:
                        _write_launcher_update_status(
                            install_root,
                            ok=True,
                            target_version=target_ver,
                            active_version=target_ver,
                            mode="pending_full_fallback",
                        )
                    return ok
                except Exception as fb1_exc:
                    _log_launcher_warning(
                        install_root,
                        f"Pending full fallback {fb_name} failed ({fb1_exc}); probing latest.json",
                    )

            last_fb_err: Optional[Exception] = None
            for cand_src in _discover_fallback_source_locations(install_root, src_loc, active_ver):
                latest_cat = _read_latest_catalog(cand_src)
                if not latest_cat or not _is_version_greater(latest_cat["version"], active_ver):
                    continue
                try:
                    splash.update(f"Đang tải gói đầy đủ mới nhất v{latest_cat['version']}...", 10)
                    latest_full = _download_verified_from_source(
                        latest_cat["source_location"],
                        latest_cat["package"],
                        latest_cat["sha256"],
                        latest_cat["size"],
                        downloads_dir,
                    )
                    ok = _install_archive_atomically(
                        install_root,
                        latest_full,
                        latest_cat["sha256"],
                        latest_cat["size"],
                        active_ver,
                        on_progress=splash.update,
                    )
                    marker_path.unlink(missing_ok=True)
                    if ok:
                        _write_launcher_update_status(
                            install_root,
                            ok=True,
                            target_version=latest_cat["version"],
                            active_version=latest_cat["version"],
                            mode="latest_full_fallback",
                        )
                    return ok
                except Exception as fb2_exc:
                    last_fb_err = fb2_exc
                    _log_launcher_warning(
                        install_root,
                        f"Latest full fallback from {cand_src} failed ({fb2_exc})",
                    )

            if last_fb_err is not None and not (pending.get("is_delta") and fb_name):
                raise last_fb_err
            raise primary_exc
    except Exception as exc:
        _log_launcher_warning(install_root, f"Pending update skipped cleanly: {exc}")
        _write_launcher_update_status(
            install_root,
            ok=False,
            target_version=target_ver,
            active_version=active_ver,
            error=str(exc),
            mode="failed",
        )
        try:
            marker_path.unlink(missing_ok=True)
        except OSError:
            pass
        return False
    finally:
        if splash is not None:
            splash.close()
        if lock is not None:
            lock.release()


class LauncherResolver:
    """Resolves active application pointer from current.json and checks manifest SHA-256."""

    def __init__(self, install_root: Path) -> None:
        self.install_root = Path(install_root).resolve()
        self.current_json_path = self.install_root / "current.json"

    def resolve(self) -> Tuple[Path, str]:
        if not self.current_json_path.is_file():
            raise RuntimeError(f"Missing pointer file 'current.json' in {self.install_root}")
        pointer_data = json.loads(self.current_json_path.read_text(encoding="utf-8"))
        active_version = str(pointer_data.get("active_version") or "").strip()
        entrypoint_rel = str(pointer_data.get("entrypoint") or "").strip()
        expected_manifest_sha = str(pointer_data.get("manifest_sha256") or "").lower()
        if not active_version or not entrypoint_rel:
            raise RuntimeError("current.json missing 'active_version' or 'entrypoint'")

        app_dir = self.install_root / "apps" / active_version
        manifest_path = app_dir / "manifest.json"
        if not manifest_path.is_file():
            raise RuntimeError(f"Active version manifest not found: {manifest_path}")
        if expected_manifest_sha:
            actual_manifest_sha = compute_sha256(manifest_path)
            if actual_manifest_sha != expected_manifest_sha:
                raise RuntimeError(
                    f"Integrity check failed: manifest SHA-256 mismatch!\n"
                    f"Expected: {expected_manifest_sha}\nActual: {actual_manifest_sha}"
                )

        entry_path = (self.install_root / entrypoint_rel).resolve()
        if not entry_path.is_file():
            alt_entry = (app_dir / entrypoint_rel).resolve()
            if alt_entry.is_file():
                entry_path = alt_entry
            else:
                raise RuntimeError(f"Entrypoint file does not exist: {entry_path}")
        return entry_path, active_version


def get_python_executable() -> str:
    if not getattr(sys, "frozen", False):
        return sys.executable
    return shutil.which("py") or shutil.which("python") or "py"


def main() -> int:
    if getattr(sys, "frozen", False):
        install_root = Path(sys.executable).resolve().parent
    else:
        install_root = Path(__file__).resolve().parent
        if install_root.name == "scripts":
            install_root = install_root.parent

    if "USB_SOFT_INSTALL_ROOT" in os.environ:
        install_root = Path(os.environ["USB_SOFT_INSTALL_ROOT"]).resolve()

    wait_pid, forward_args = parse_wait_for_pid_args(sys.argv[1:])
    if wait_pid is not None:
        logger.info("Waiting for previous instance PID %d to exit...", wait_pid)
        wait_for_process_exit(wait_pid, timeout_sec=15.0)

    _cleanup_stale_launcher_files(install_root)

    if "--health-check" in forward_args:
        resolver = LauncherResolver(install_root)
        try:
            entrypoint_path, active_ver = resolver.resolve()
        except Exception as exc:
            _log_launcher_warning(install_root, f"Launcher error: {exc}")
            print(f"[LAUNCHER ERROR] {exc}", file=sys.stderr)
            return 1

        python_bin = get_python_executable()
        cmd = (
            [python_bin, str(entrypoint_path), "--health-check"]
            if entrypoint_path.suffix.lower() == ".py"
            else [str(entrypoint_path), "--health-check"]
        )
        run_kwargs: Dict[str, Any] = {"cwd": str(install_root)}
        if sys.platform == "win32":
            run_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        res = subprocess.run(cmd, **run_kwargs)
        if res.returncode == 0:
            print(f"[OK] {LAUNCHER_EXE_NAME}: active version {active_ver} health check passed.")
            return 0
        print(f"[FAIL] {LAUNCHER_EXE_NAME}: health check returned code {res.returncode}", file=sys.stderr)
        return res.returncode

    update_lock = _acquire_update_lock(install_root)
    if update_lock is None:
        logger.info("Another %s instance is already updating/starting; exiting cleanly.", LAUNCHER_EXE_NAME)
        return 0

    try:
        apply_pending_update_if_ready(install_root, _lock_already_held=True)
        resolver = LauncherResolver(install_root)
        try:
            entrypoint_path, active_ver = resolver.resolve()
        except Exception as exc:
            _log_launcher_warning(install_root, f"Launcher error: {exc}")
            print(f"[LAUNCHER ERROR] {exc}", file=sys.stderr)
            return 1
    finally:
        # Always release mutex BEFORE launching the GUI child so in-app updates never deadlock
        update_lock.release()

    python_bin = get_python_executable()
    clean_args = [a for a in forward_args if a != "--wait"]
    cmd = (
        [python_bin, str(entrypoint_path)] + clean_args
        if entrypoint_path.suffix.lower() == ".py"
        else [str(entrypoint_path)] + clean_args
    )

    should_wait = ("--wait" in forward_args) or ("--foreground" in forward_args)
    env = os.environ.copy()
    env.setdefault("USB_SOFT_INSTALL_ROOT", str(install_root))
    kwargs: Dict[str, Any] = {"cwd": str(install_root), "env": env}
    if sys.platform == "win32" and "--foreground" not in forward_args:
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

    if should_wait:
        return subprocess.run(cmd, **kwargs).returncode

    if sys.platform == "win32":
        kwargs["creationflags"] = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        )
    subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        **kwargs,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
