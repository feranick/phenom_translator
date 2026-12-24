"""ui_win.py — Windows UI Automation + Win32 SendInput driver for Phenom User Interface 1.10.6-rel.

Only imported on Windows inside the desktop-session bridge (`ui_bridge.py`). Uses:
  - `comtypes` + `UIAutomationCore.dll` for cached subtree snapshots (reading state and live bounding rects) and fast
    targeted `FindFirst` polls during acquisition/autofocus (full tree walks slow to 5-7 s while acquiring; targeted
    lookups stay sub-second).
  - 64-bit safe `ctypes` Win32 `SendInput` for keyboard shortcuts (`Esc`, `O`, `Enter`, `Arrow`, `Ctrl+Arrow`) and
    UIA-rect-centered mouse clicks (with `WindowFromPoint` PID verification and cursor save/restore).

Zero hardcoded pixel coordinates: every click target comes from the live UIA `BoundingRectangle` of a stable Qt
AutomationId or QML class prefix, verified on BRKRSPC-SEM2 (2026-12-21, W0-W5).
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import math
import os
import re
import threading
import time
from pathlib import Path

from . import fei_tiff, ui_map

# ---- Win32 constants & 64-bit safe SendInput structs ---------------------------------------------------------------
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002

VK_RETURN = 0x0D
VK_CONTROL = 0x11
VK_ESCAPE = 0x1B
VK_LEFT = 0x25
VK_UP = 0x26
VK_RIGHT = 0x27
VK_DOWN = 0x28
VK_O = 0x4F
SW_RESTORE = 9
GA_ROOT = 2
GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002
ES_CONTINUOUS = 0x80000000
DESKTOP_READOBJECTS = 0x0001
UOI_NAME = 2
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TOKEN_ELEVATION = 20
ERROR_ACCESS_DENIED = 5
_ARROW_VK = {"left": VK_LEFT, "right": VK_RIGHT, "up": VK_UP, "down": VK_DOWN}


_DPI_INIT = False
_DPI_FN = None


def _ensure_thread_dpi_aware() -> None:
    """Put the calling thread in Per-Monitor-V2 DPI awareness so UIA rects and SetCursorPos share physical pixels.

    Crucial when `ui-bridge` runs on worker threads inside `phnt session` (`pythonw.exe` + Tk): Tk owns the main
    thread's DPI context, while per-thread DPI awareness aligns UIA BoundingRectangle, SetCursorPos, and
    WindowFromPoint on the bridge threads without disturbing Tk's scaling.
    """
    global _DPI_INIT, _DPI_FN
    try:
        if not _DPI_INIT:
            u32 = ctypes.WinDLL("user32", use_last_error=True)
            fn = getattr(u32, "SetThreadDpiAwarenessContext", None)
            if fn is not None:
                fn.argtypes = [ctypes.c_void_p]
                fn.restype = ctypes.c_void_p
            _DPI_FN = fn
            _DPI_INIT = True
        if _DPI_FN is None:
            return
        if not _DPI_FN(ctypes.c_void_p(-4)):  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
            _DPI_FN(ctypes.c_void_p(-3))      # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE
    except Exception:  # noqa: BLE001
        pass

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_uint16),
        ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_uint32),
        ("wParamL", ctypes.c_uint16),
        ("wParamH", ctypes.c_uint16),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("u", _INPUT_UNION)]


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]


class AbortError(RuntimeError):
    """Raised when an operation was stopped via the bridge abort flag."""


class Win32Input:
    """Thin ctypes wrapper for window discovery, focus, keyboard SendInput, and UIA-rect mouse clicks."""

    def __init__(self):
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        self.kernel32.GetCurrentThreadId.argtypes = []
        self.kernel32.GetCurrentThreadId.restype = wt.DWORD
        self.kernel32.GetCurrentProcess.argtypes = []
        self.kernel32.GetCurrentProcess.restype = wt.HANDLE
        self.kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        self.kernel32.OpenProcess.restype = wt.HANDLE
        self.kernel32.CloseHandle.argtypes = [wt.HANDLE]
        self.kernel32.CloseHandle.restype = wt.BOOL
        self.kernel32.GetTickCount.argtypes = []
        self.kernel32.GetTickCount.restype = wt.DWORD
        self.kernel32.SetThreadExecutionState.argtypes = [wt.DWORD]
        self.kernel32.SetThreadExecutionState.restype = wt.DWORD
        self.advapi32.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
        self.advapi32.OpenProcessToken.restype = wt.BOOL
        self.advapi32.GetTokenInformation.argtypes = [
            wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD),
        ]
        self.advapi32.GetTokenInformation.restype = wt.BOOL
        self.user32.SendInput.argtypes = [ctypes.c_uint, ctypes.POINTER(_INPUT), ctypes.c_int]
        self.user32.SendInput.restype = ctypes.c_uint
        self.user32.GetLastInputInfo.argtypes = [ctypes.POINTER(_LASTINPUTINFO)]
        self.user32.GetLastInputInfo.restype = wt.BOOL
        self.user32.OpenInputDesktop.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        self.user32.OpenInputDesktop.restype = wt.HANDLE
        self.user32.CloseDesktop.argtypes = [wt.HANDLE]
        self.user32.CloseDesktop.restype = wt.BOOL
        self.user32.GetUserObjectInformationW.argtypes = [
            wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD),
        ]
        self.user32.GetUserObjectInformationW.restype = wt.BOOL
        self._last_target_pid: int | None = None
        self.user32.MapVirtualKeyW.argtypes = [ctypes.c_uint, ctypes.c_uint]
        self.user32.MapVirtualKeyW.restype = ctypes.c_uint
        self.user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
        self.user32.SetCursorPos.restype = wt.BOOL
        self.user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
        self.user32.GetCursorPos.restype = wt.BOOL
        self.user32.WindowFromPoint.argtypes = [wt.POINT]
        self.user32.WindowFromPoint.restype = wt.HWND
        self.user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
        self.user32.GetWindowThreadProcessId.restype = wt.DWORD
        self.user32.GetForegroundWindow.argtypes = []
        self.user32.GetForegroundWindow.restype = wt.HWND
        self.user32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
        self.user32.AttachThreadInput.restype = wt.BOOL
        self.user32.BringWindowToTop.argtypes = [wt.HWND]
        self.user32.BringWindowToTop.restype = wt.BOOL
        self.user32.SetForegroundWindow.argtypes = [wt.HWND]
        self.user32.SetForegroundWindow.restype = wt.BOOL
        self.user32.IsIconic.argtypes = [wt.HWND]
        self.user32.IsIconic.restype = wt.BOOL
        self.user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
        self.user32.ShowWindow.restype = wt.BOOL
        self.user32.GetAncestor.argtypes = [wt.HWND, ctypes.c_uint]
        self.user32.GetAncestor.restype = wt.HWND
        self.user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
        self.user32.GetWindowLongW.restype = ctypes.c_long
        self.user32.SetWindowPos.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint,
        ]
        self.user32.SetWindowPos.restype = wt.BOOL
        self.user32.GetWindowTextLengthW.argtypes = [wt.HWND]
        self.user32.GetWindowTextLengthW.restype = ctypes.c_int
        self.user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
        self.user32.GetWindowTextW.restype = ctypes.c_int
        self.user32.IsWindowVisible.argtypes = [wt.HWND]
        self.user32.IsWindowVisible.restype = wt.BOOL
        self.user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
        self.user32.GetWindowRect.restype = wt.BOOL
        self._win_cache: dict[tuple[str, str], dict] = {}

    def window_rect(self, hwnd: int) -> list[int] | None:
        try:
            r = wt.RECT()
            if self.user32.GetWindowRect(hwnd, ctypes.byref(r)) and r.right > r.left and r.bottom > r.top:
                return [int(r.left), int(r.top), int(r.right - r.left), int(r.bottom - r.top)]
        except Exception:  # noqa: BLE001
            pass
        return None

    def _window_title(self, hwnd: int) -> str:
        try:
            n = int(self.user32.GetWindowTextLengthW(hwnd))
            if n <= 0:
                return ""
            buf = ctypes.create_unicode_buffer(n + 1)
            self.user32.GetWindowTextW(hwnd, buf, n + 1)
            return buf.value
        except Exception:  # noqa: BLE001
            return ""

    def find_window(self, process_name: str = "PhenomUserInterface", title_match: str = "Phenom") -> dict | None:
        key = (process_name.lower(), title_match.lower())
        cache = getattr(self, "_win_cache", None)
        if cache is not None and key in cache:
            hit = cache[key]
            hwnd = hit["hwnd"]
            if self.user32.IsWindowVisible(hwnd):
                pid = wt.DWORD(0)
                self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if int(pid.value) == hit["pid"]:
                    return {**hit, "minimized": bool(self.user32.IsIconic(hwnd))}
            cache.pop(key, None)

        import psutil

        procs: dict[int, dict] = {}
        for p in psutil.process_iter(["pid", "name"]):
            try:
                nm = p.info.get("name") or ""
                if process_name.lower() in nm.lower():
                    procs[p.info["pid"]] = {"pid": p.info["pid"], "name": nm}
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        if not procs:
            return None

        found: list[dict] = []
        enum_cb = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

        def cb(hwnd, _lp):
            if not self.user32.IsWindowVisible(hwnd):
                return True
            pid = wt.DWORD(0)
            self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value not in procs:
                return True
            n = self.user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(n + 1)
            self.user32.GetWindowTextW(hwnd, buf, n + 1)
            title = buf.value
            if title_match and title_match.lower() not in title.lower() and not title:
                return True
            found.append({
                "hwnd": int(hwnd),
                "pid": int(pid.value),
                "title": title,
                "process": procs[pid.value]["name"],
                "minimized": bool(self.user32.IsIconic(hwnd)),
            })
            return True

        self.user32.EnumWindows(enum_cb(cb), 0)
        if not found:
            return None
        chosen = found[0]
        for w in found:
            if title_match.lower() in w["title"].lower():
                chosen = w
                break
        if cache is not None:
            cache[key] = dict(chosen)
        self._last_target_pid = int(chosen["pid"])
        return chosen

    def is_desktop_locked(self) -> tuple[bool, str]:
        """Whether the active Windows input desktop is locked (Winlogon), showing a screensaver, or disconnected RDP."""
        try:
            h = self.user32.OpenInputDesktop(0, False, DESKTOP_READOBJECTS)
        except Exception:  # noqa: BLE001
            return False, "Unknown"
        if not h:
            return True, "locked"
        try:
            buf = ctypes.create_unicode_buffer(128)
            needed = wt.DWORD(0)
            ok = bool(self.user32.GetUserObjectInformationW(h, UOI_NAME, buf, ctypes.sizeof(buf), ctypes.byref(needed)))
            name = buf.value.strip() if ok else ""
            if name and name.lower() != "default":
                return True, name
            return False, name or "Default"
        except Exception:  # noqa: BLE001
            return False, "Default"
        finally:
            try:
                self.user32.CloseDesktop(h)
            except Exception:  # noqa: BLE001
                pass

    def _token_elevated(self, pid: int | None = None) -> tuple[bool | None, int]:
        """Return (elevated_or_None, win32_error) for the current process (pid=None) or target pid."""
        hproc = None
        close_proc = False
        htok = wt.HANDLE()
        try:
            if pid is None:
                hproc = self.kernel32.GetCurrentProcess()
            else:
                hproc = self.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
                if not hproc:
                    return None, int(ctypes.get_last_error())
                close_proc = True
            if not self.advapi32.OpenProcessToken(hproc, TOKEN_QUERY, ctypes.byref(htok)):
                return None, int(ctypes.get_last_error())
            elev = wt.DWORD(0)
            ret = wt.DWORD(0)
            if not self.advapi32.GetTokenInformation(
                htok, TOKEN_ELEVATION, ctypes.byref(elev), ctypes.sizeof(elev), ctypes.byref(ret)
            ):
                return None, int(ctypes.get_last_error())
            return bool(elev.value), 0
        except Exception:  # noqa: BLE001
            return None, 0
        finally:
            if getattr(htok, "value", None):
                try:
                    self.kernel32.CloseHandle(htok)
                except Exception:  # noqa: BLE001
                    pass
            if close_proc and hproc:
                try:
                    self.kernel32.CloseHandle(hproc)
                except Exception:  # noqa: BLE001
                    pass

    def uipi_mismatch(self, target_pid: int | None) -> bool:
        """True when PhenomUserInterface runs elevated (Administrator) while the bridge is non-elevated (UIPI blocks SendInput)."""
        if not target_pid:
            return False
        self_elev, _ = self._token_elevated(None)
        if self_elev is not False:
            return False
        tgt_elev, err = self._token_elevated(int(target_pid))
        return bool(tgt_elev is True or err == ERROR_ACCESS_DENIED)

    def diagnose_access_denied(self, target_pid: int | None = None) -> str:
        """Explain a Win32 error 5 (ERROR_ACCESS_DENIED) from SendInput / SetCursorPos in plain actionable words."""
        locked, desk = self.is_desktop_locked()
        if locked:
            detail = f" ({desk})" if desk and desk.lower() != "locked" else ""
            return (
                f"the Windows desktop on the Pure PC is locked, showing a screensaver, or in a disconnected RDP "
                f"session{detail} — unlock the Pure PC desktop and retry"
            )
        pid = target_pid if target_pid is not None else getattr(self, "_last_target_pid", None)
        if pid and self.uipi_mismatch(pid):
            return (
                "PhenomUserInterface is running elevated (Administrator) while the phnt bridge is not (UIPI blocks "
                "SendInput) — restart both at the same privilege level"
            )
        return (
            "access denied — check that the Pure PC desktop is unlocked and PhenomUserInterface is not running "
            "elevated (Administrator)"
        )

    def set_execution_state(self, flags: int) -> int:
        try:
            return int(self.kernel32.SetThreadExecutionState(int(flags)))
        except Exception:  # noqa: BLE001
            return 0

    def idle_seconds(self) -> float | None:
        try:
            lii = _LASTINPUTINFO()
            lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
            if not self.user32.GetLastInputInfo(ctypes.byref(lii)):
                return None
            now_ms = int(self.kernel32.GetTickCount())
            elapsed_ms = (now_ms - int(lii.dwTime)) & 0xFFFFFFFF
            return elapsed_ms / 1000.0
        except Exception:  # noqa: BLE001
            return None

    def nudge_idle(self) -> bool:
        """Send a 0-pixel relative MOUSEEVENTF_MOVE (cursor stays untouched, resets Windows idle-lock timer)."""
        try:
            inp = _INPUT()
            inp.type = INPUT_MOUSE
            inp.u.mi.dx = 0
            inp.u.mi.dy = 0
            inp.u.mi.dwFlags = MOUSEEVENTF_MOVE
            return int(self.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))) == 1
        except Exception:  # noqa: BLE001
            return False

    def focus_window(self, hwnd: int) -> bool:
        if self.user32.IsIconic(hwnd):
            self.user32.ShowWindow(hwnd, SW_RESTORE)
            time.sleep(0.15)
        if self.user32.GetForegroundWindow() == hwnd:
            return True
        ok = bool(self.user32.SetForegroundWindow(hwnd))
        if not ok or self.user32.GetForegroundWindow() != hwnd:
            fg = self.user32.GetForegroundWindow()
            cur_tid = self.kernel32.GetCurrentThreadId()
            fg_tid = self.user32.GetWindowThreadProcessId(fg, None) if fg else 0
            attached = False
            try:
                if fg_tid and fg_tid != cur_tid:
                    attached = bool(self.user32.AttachThreadInput(fg_tid, cur_tid, True))
                self.user32.BringWindowToTop(hwnd)
                ok = bool(self.user32.SetForegroundWindow(hwnd))
            finally:
                if attached:
                    self.user32.AttachThreadInput(fg_tid, cur_tid, False)
        time.sleep(0.2)
        return ok or (self.user32.GetForegroundWindow() == hwnd)

    def _key_input(self, vk: int, key_up: bool = False, extended: bool = False) -> _INPUT:
        inp = _INPUT()
        inp.type = INPUT_KEYBOARD
        inp.u.ki.wVk = vk
        inp.u.ki.wScan = self.user32.MapVirtualKeyW(vk, 0) & 0xFFFF
        flags = 0
        if extended:
            flags |= KEYEVENTF_EXTENDEDKEY
        if key_up:
            flags |= KEYEVENTF_KEYUP
        inp.u.ki.dwFlags = flags
        return inp

    def send_key(self, vk: int, extended: bool = False, *, target_pid: int | None = None) -> int:
        arr = (_INPUT * 2)(self._key_input(vk, False, extended), self._key_input(vk, True, extended))
        sent = int(self.user32.SendInput(2, arr, ctypes.sizeof(_INPUT)))
        if sent != 2:
            err = ctypes.get_last_error()
            why = f": {self.diagnose_access_denied(target_pid)}" if err == ERROR_ACCESS_DENIED else ""
            raise RuntimeError(f"SendInput key 0x{vk:x} returned {sent}/2 (win32 error {err}){why}")
        return sent

    def send_ctrl_key(self, vk: int, extended: bool = False, *, target_pid: int | None = None) -> int:
        arr = (_INPUT * 4)(
            self._key_input(VK_CONTROL, False, False),
            self._key_input(vk, False, extended),
            self._key_input(vk, True, extended),
            self._key_input(VK_CONTROL, True, False),
        )
        sent = int(self.user32.SendInput(4, arr, ctypes.sizeof(_INPUT)))
        if sent != 4:
            err = ctypes.get_last_error()
            why = f": {self.diagnose_access_denied(target_pid)}" if err == ERROR_ACCESS_DENIED else ""
            raise RuntimeError(f"SendInput Ctrl+0x{vk:x} returned {sent}/4 (win32 error {err}){why}")
        return sent

    def _prepare_point(self, x: int, y: int, *, expected_pid: int | None = None,
                       target_hwnd: int | None = None, action: str = "click") -> dict:
        _ensure_thread_dpi_aware()
        if expected_pid is not None:
            self._last_target_pid = int(expected_pid)
        prev = wt.POINT()
        had_prev = bool(self.user32.GetCursorPos(ctypes.byref(prev)))
        lowered: tuple[int, bool] | None = None
        try:
            def _probe_point() -> tuple[wt.POINT, int, int]:
                ok_set = bool(self.user32.SetCursorPos(int(x), int(y)))
                if not ok_set:
                    err = ctypes.get_last_error()
                    if err == ERROR_ACCESS_DENIED:
                        raise RuntimeError(
                            f"SetCursorPos({x},{y}) failed (win32 error {err}): "
                            f"{self.diagnose_access_denied(expected_pid)}"
                        )
                time.sleep(0.015)
                c = wt.POINT()
                self.user32.GetCursorPos(ctypes.byref(c))
                h = self.user32.WindowFromPoint(c)
                p = wt.DWORD(0)
                if h:
                    self.user32.GetWindowThreadProcessId(h, ctypes.byref(p))
                return c, int(h or 0), int(p.value)

            cur, hpt, pt_pid = _probe_point()
            # If our own `phnt session` window (which defaults to "Always on top") covers the button,
            # temporarily lower it during this interaction and restore its topmost state right after.
            if expected_pid is not None and pt_pid != int(expected_pid) and pt_pid == os.getpid() and hpt:
                hroot = int(self.user32.GetAncestor(hpt, GA_ROOT) or hpt)
                was_top = bool(int(self.user32.GetWindowLongW(hroot, GWL_EXSTYLE)) & WS_EX_TOPMOST)
                self.user32.SetWindowPos(
                    ctypes.c_void_p(hroot),
                    ctypes.c_void_p(-2 if was_top else 1),  # HWND_NOTOPMOST or HWND_BOTTOM
                    0, 0, 0, 0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
                )
                lowered = (hroot, was_top)
                if target_hwnd:
                    self.focus_window(target_hwnd)
                    self.user32.BringWindowToTop(target_hwnd)
                time.sleep(0.08)
                cur, hpt, pt_pid = _probe_point()

            if expected_pid is not None and pt_pid != int(expected_pid):
                hroot = int(self.user32.GetAncestor(hpt, GA_ROOT) or hpt) if hpt else 0
                cov = self._window_title(hroot) if hroot else ""
                raise RuntimeError(
                    f"cannot {action} Phenom UI at ({x},{y}): point is covered by window {cov!r} (pid={pt_pid}, "
                    f"expected pid={expected_pid}); move or unpin covering windows and retry"
                )
            return {
                "prev": (int(prev.x), int(prev.y)) if had_prev else None,
                "lowered": lowered,
                "cur": cur,
                "pt_pid": int(pt_pid),
            }
        except Exception:
            self._restore_point({"prev": (int(prev.x), int(prev.y)) if had_prev else None, "lowered": lowered})
            raise

    def _restore_point(self, state: dict | None, *, restore_cursor: bool = True) -> None:
        if not state:
            return
        prev = state.get("prev")
        if restore_cursor and prev is not None:
            time.sleep(0.01)
            self.user32.SetCursorPos(int(prev[0]), int(prev[1]))
        lowered = state.get("lowered")
        if lowered is not None and lowered[1]:
            time.sleep(0.05)
            self.user32.SetWindowPos(
                ctypes.c_void_p(lowered[0]),
                ctypes.c_void_p(-1),  # HWND_TOPMOST
                0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            )

    def hover_screen(self, x: int, y: int, *, expected_pid: int | None = None,
                     target_hwnd: int | None = None) -> dict:
        """Move cursor onto `(x, y)` (with a 2 px nudge + MOUSEEVENTF_MOVE so Qt starts its ToolTip timer).
        Call `release_hover(state)` in a `finally:` block to restore the cursor and any lowered topmost window."""
        st = self._prepare_point(x, y, expected_pid=expected_pid, target_hwnd=target_hwnd, action="hover")
        try:
            jx = max(0, int(x) - 2) if int(x) >= 2 else int(x) + 2
            self.user32.SetCursorPos(jx, int(y))
            time.sleep(0.04)
            self.user32.SetCursorPos(int(x), int(y))
            inp = _INPUT()
            inp.type = INPUT_MOUSE
            inp.u.mi.dwFlags = MOUSEEVENTF_MOVE
            if int(self.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))) != 1:
                err = ctypes.get_last_error()
                if err == ERROR_ACCESS_DENIED:
                    raise RuntimeError(
                        f"SendInput mouse hover at ({x},{y}) failed (win32 error {err}): "
                        f"{self.diagnose_access_denied(expected_pid)}"
                    )
            return st
        except Exception:
            self._restore_point(st)
            raise

    def release_hover(self, state: dict | None) -> None:
        self._restore_point(state, restore_cursor=True)

    def click_screen(self, x: int, y: int, *, expected_pid: int | None = None,
                     target_hwnd: int | None = None, button: str = "left",
                     restore_cursor: bool = True) -> dict:
        st = self._prepare_point(x, y, expected_pid=expected_pid, target_hwnd=target_hwnd, action="click")
        try:
            cur, pt_pid = st["cur"], st["pt_pid"]

            def _mouse(flags: int) -> int:
                inp = _INPUT()
                inp.type = INPUT_MOUSE
                inp.u.mi.dwFlags = flags
                return int(self.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT)))

            down_f, up_f = (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP) if button == "right" else (
                MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP
            )
            s1 = _mouse(MOUSEEVENTF_MOVE)
            time.sleep(0.01)
            s2 = _mouse(down_f)
            time.sleep(0.03)
            s3 = _mouse(up_f)
            total = s1 + s2 + s3
            err = ctypes.get_last_error() if total != 3 else 0
            info = {
                "x": int(x), "y": int(y), "actual_x": int(cur.x), "actual_y": int(cur.y),
                "point_pid": int(pt_pid), "sent": total, "win32_err": err, "button": button,
                "prev_cursor": st.get("prev"),
            }
            if expected_pid is not None:
                info["target_pid"] = int(expected_pid)
                info["hit_target"] = int(pt_pid) == int(expected_pid)
            if total != 3:
                why = f": {self.diagnose_access_denied(expected_pid)}" if err == ERROR_ACCESS_DENIED else ""
                raise RuntimeError(f"SendInput mouse {button}-click at ({x},{y}) returned {total}/3 (win32 error {err}){why}")
            return info
        finally:
            self._restore_point(st, restore_cursor=restore_cursor)


class DesktopKeepAwake:
    """Keep the Windows desktop awake and unlocked while the Pure UI bridge is serving.

    Runs on a dedicated daemon thread because `ES_CONTINUOUS` is thread-scoped:
      1. `SetThreadExecutionState(ES_CONTINUOUS | ES_DISPLAY_REQUIRED | ES_SYSTEM_REQUIRED)` prevents display sleep,
         system sleep, and screensaver activation (released cleanly on `stop()` with `ES_CONTINUOUS`).
      2. When unlocked and idle for >= `idle_nudge_s`, sends a 0-pixel relative `MOUSEEVENTF_MOVE` (`dx=0, dy=0`) so
         Windows' `GetLastInputInfo()` inactivity timer (including domain GPO idle-lock) never expires while a session
         is open. Opt out with `PHNT_KEEP_AWAKE=0`.
    """

    def __init__(self, win: Win32Input, *, every_s: float = 30.0, idle_nudge_s: float = 25.0):
        self.win = win
        self.every_s = max(1.0, float(every_s))
        self.idle_nudge_s = max(0.0, float(idle_nudge_s))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @staticmethod
    def enabled() -> bool:
        return os.environ.get("PHNT_KEEP_AWAKE", "1").strip().lower() not in ("0", "false", "no", "off")

    def tick(self) -> None:
        self.win.set_execution_state(ES_CONTINUOUS | ES_DISPLAY_REQUIRED | ES_SYSTEM_REQUIRED)
        locked, _ = self.win.is_desktop_locked()
        if locked:
            return
        idle = self.win.idle_seconds()
        if idle is None or idle >= self.idle_nudge_s:
            self.win.nudge_idle()

    def pulse(self) -> None:
        if not self.enabled():
            return
        self.win.set_execution_state(ES_DISPLAY_REQUIRED | ES_SYSTEM_REQUIRED)
        locked, _ = self.win.is_desktop_locked()
        if not locked:
            idle = self.win.idle_seconds()
            if idle is None or idle >= self.idle_nudge_s:
                self.win.nudge_idle()

    def _run(self) -> None:
        try:
            while not self._stop.is_set():
                try:
                    self.tick()
                except Exception:  # noqa: BLE001
                    pass
                self._stop.wait(self.every_s)
        finally:
            try:
                self.win.set_execution_state(ES_CONTINUOUS)
            except Exception:  # noqa: BLE001
                pass

    def start(self) -> bool:
        if not self.enabled():
            return False
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return True
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="phnt-keep-awake", daemon=True)
            self._thread.start()
            return True

    def stop(self, timeout: float = 2.0) -> None:
        with self._lock:
            t = self._thread
            self._stop.set()
        if t is not None and t.is_alive():
            t.join(timeout=timeout)
        with self._lock:
            self._thread = None


# ---- COM UI Automation reader ---------------------------------------------------------------------------------------
_TOGGLE_STR = {0: "Off", 1: "On", 2: "Indeterminate"}
_UIA_MOD_LOCK = threading.Lock()


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:  # noqa: BLE001
        return default


def _prim(v):
    """Strip COM sentinel objects (e.g. UIA ReservedNotSupportedValue) to plain JSON-safe primitives."""
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    if isinstance(v, (tuple, list)):
        return [_prim(x) for x in v]
    return None


class UIAReader:
    """Cached UIA subtree reader + fast targeted lookups for PhenomUserInterface (comtypes)."""

    def __init__(self):
        import comtypes
        import comtypes.client

        _ensure_thread_dpi_aware()
        try:
            comtypes.CoInitializeEx()
        except OSError:
            pass  # thread already initialized COM in another apartment mode; works as is
        with _UIA_MOD_LOCK:
            comtypes.client.GetModule("UIAutomationCore.dll")
            from comtypes.gen import UIAutomationClient as U

        self.U = U
        self.auto = comtypes.client.CreateObject(U.CUIAutomation, interface=U.IUIAutomation)
        self.ctypes = {
            getattr(U, n): n[4:-13]
            for n in dir(U)
            if n.startswith("UIA_") and n.endswith("ControlTypeId")
        }
        self.P = {
            n[4:-10]: getattr(U, n)
            for n in dir(U)
            if n.startswith("UIA_") and n.endswith("PropertyId")
        }
        self.cr = self.auto.CreateCacheRequest()
        props = [
            "Name", "AutomationId", "ControlType", "ClassName", "IsOffscreen",
            "BoundingRectangle", "ValueValue", "ToggleToggleState",
            "RangeValueValue",
            "IsValuePatternAvailable", "IsTogglePatternAvailable",
            "IsRangeValuePatternAvailable",
        ]
        for p in props:
            if p in self.P:
                _safe(lambda pid=self.P[p]: self.cr.AddProperty(pid))
        self.cr.TreeScope = U.TreeScope_Subtree
        self.cr.TreeFilter = self.auto.ControlViewCondition
        self.shallow_cr = self.auto.CreateCacheRequest()
        for p in ("Name", "AutomationId", "ControlType", "ClassName", "IsEnabled", "IsOffscreen", "BoundingRectangle"):
            if p in self.P:
                _safe(lambda pid=self.P[p]: self.shallow_cr.AddProperty(pid))
        self.shallow_cr.TreeScope = U.TreeScope_Element | U.TreeScope_Children
        self.shallow_cr.TreeFilter = self.auto.ControlViewCondition

    def _node_dict(self, el, ancestry: str) -> dict:
        g = lambda n: _prim(_safe(lambda: el.GetCachedPropertyValue(self.P[n])))
        ct_raw = g("ControlType")
        ct = self.ctypes.get(ct_raw, str(ct_raw or ""))
        cls = str(g("ClassName") or "")
        cls_base = ui_map.strip_qml(cls)
        aid = str(g("AutomationId") or "")
        name = str(g("Name") or "")
        rect_arr = None
        r = _safe(lambda: el.CachedBoundingRectangle)
        if r is not None and r.right > r.left and r.bottom > r.top:
            rect_arr = [int(r.left), int(r.top), int(r.right - r.left), int(r.bottom - r.top)]
        nd: dict = {
            "type": ct,
            "name": name,
            "id": aid,
            "class": cls,
            "class_base": cls_base,
            "offscreen": bool(g("IsOffscreen")),
            "rect": rect_arr,
            "ancestry": ancestry,
        }
        if ct == "Edit" and g("IsValuePatternAvailable"):
            v = g("ValueValue")
            nd["value"] = "" if v is None else str(v)
        elif ct in ("CheckBox", "Button", "RadioButton") and g("IsTogglePatternAvailable"):
            tv = g("ToggleToggleState")
            nd["toggle"] = _TOGGLE_STR.get(tv, str(tv)) if tv is not None else None
        elif ct == "Slider" and g("IsRangeValuePatternAvailable"):
            nd["range"] = {"value": g("RangeValueValue")}
        return nd

    def snapshot(self, hwnd: int, max_nodes: int = 2000) -> tuple[list[dict], list]:
        """Single cross-process cached read of the Phenom UI tree. Returns `(nodes, elements)`."""
        root = self.auto.ElementFromHandleBuildCache(hwnd, self.cr)
        if not root:
            raise RuntimeError(f"ElementFromHandleBuildCache returned NULL for hwnd {hwnd}")
        nodes: list[dict] = []
        elems: list = []
        stack = [(root, "")]
        while stack and len(nodes) < max_nodes:
            el, anc = stack.pop()
            nd = self._node_dict(el, anc)
            nodes.append(nd)
            elems.append(el)
            seg = f"{nd['type']}.{nd['class_base']}" + (f"#{nd['id']}" if nd["id"] else "")
            next_anc = f"{anc}/{seg}" if anc else seg
            kids = _safe(lambda e=el: e.GetCachedChildren())
            n = _safe(lambda k=kids: k.Length, 0) if kids else 0
            for i in range(n - 1, -1, -1):
                kid = _safe(lambda k=kids, idx=i: k.GetElement(idx))
                if kid:
                    stack.append((kid, next_anc))
        return nodes, elems

    def set_value_and_focus(self, el, text: str) -> None:
        vp = el.GetCurrentPattern(self.U.UIA_ValuePatternId).QueryInterface(self.U.IUIAutomationValuePattern)
        vp.SetValue(str(text))

    def focus_element(self, el) -> None:
        el.SetFocus()

    def find_cancel_rect(self, hwnd: int) -> list[int] | None:
        """Fallback targeted FindFirst for a visible Cancel button (called only on STOP if not in shallow panes)."""
        root = self.auto.ElementFromHandle(hwnd)
        if not root:
            return None
        cond_cancel = self.auto.CreatePropertyCondition(self.P["Name"], "Cancel")
        el_cancel = _safe(lambda: root.FindFirst(self.U.TreeScope_Descendants, cond_cancel))
        if el_cancel:
            off = bool(_safe(lambda: el_cancel.CurrentIsOffscreen, True))
            r = _safe(lambda: el_cancel.CurrentBoundingRectangle)
            if not off and r is not None and r.right > r.left and r.bottom > r.top:
                return [int(r.left), int(r.top), int(r.right - r.left), int(r.bottom - r.top)]
        return None

    def fast_busy_poll(self, hwnd: int) -> dict:
        """Fast shallow poll while Phenom UI is busy (acquiring / autofocus).

        Avoids walking the full 93-node tree (which slows to 5-7 s mid-acquire on Qt5) by inspecting ONLY the
        direct children of appWindow and the direct children of TimedProgressIndicator, PhenomBusyIndicator, and
        LiveToolbar (verified on BRKRSPC-SEM2 W5: Cancel sits directly under the busy/progress indicator pane).
        """
        top = self.auto.ElementFromHandleBuildCache(hwnd, self.shallow_cr)
        panes = _safe(lambda: top.GetCachedChildren()) if top else None
        acquire_visible = False
        acquire_rect = None
        toolbar_classes: set = set()
        busy_kind = None
        countdown = None
        cancel_rect = None
        n_panes = _safe(lambda: panes.Length, 0) if panes else 0
        for i in range(n_panes):
            pane = _safe(lambda idx=i: panes.GetElement(idx))
            if not pane:
                continue
            cls = ui_map.strip_qml(_prim(_safe(lambda p=pane: p.GetCachedPropertyValue(self.P["ClassName"]), "")))
            off = bool(_prim(_safe(lambda p=pane: p.GetCachedPropertyValue(self.P["IsOffscreen"]), False)))
            if off:
                continue
            if cls in ("TimedProgressIndicator", "PhenomBusyIndicator"):
                busy_kind = "acquiring" if cls == "TimedProgressIndicator" else (busy_kind or "autofocus")
                sub = _safe(lambda p=pane: p.BuildUpdatedCache(self.shallow_cr))
                ch = _safe(lambda s=sub: s.GetCachedChildren()) if sub else None
                n_ch = _safe(lambda c=ch: c.Length, 0) if ch else 0
                for j in range(n_ch):
                    el = _safe(lambda c=ch, idx=j: c.GetElement(idx))
                    if not el:
                        continue
                    t = ui_map.norm_space(_prim(_safe(lambda c=el: c.GetCachedPropertyValue(self.P["Name"]), "")))
                    if cls == "TimedProgressIndicator" and re.fullmatch(r"\d+:\d{2}", t):
                        countdown = t
                    elif t.lower() in ("cancel", "stop", "abort"):
                        coff = bool(_prim(_safe(lambda c=el: c.GetCachedPropertyValue(self.P["IsOffscreen"]), True)))
                        r = _safe(lambda c=el: c.CachedBoundingRectangle)
                        if not coff and r is not None and r.right > r.left and r.bottom > r.top:
                            cancel_rect = [int(r.left), int(r.top), int(r.right - r.left), int(r.bottom - r.top)]
            elif cls == "LiveToolbar":
                sub = _safe(lambda p=pane: p.BuildUpdatedCache(self.shallow_cr))
                ch = _safe(lambda s=sub: s.GetCachedChildren()) if sub else None
                n_ch = _safe(lambda c=ch: c.Length, 0) if ch else 0
                for j in range(n_ch):
                    el = _safe(lambda c=ch, idx=j: c.GetElement(idx))
                    if not el:
                        continue
                    bc = ui_map.strip_qml(_prim(_safe(lambda c=el: c.GetCachedPropertyValue(self.P["ClassName"]), "")))
                    boff = bool(_prim(_safe(lambda c=el: c.GetCachedPropertyValue(self.P["IsOffscreen"]), True)))
                    ben = bool(_prim(_safe(lambda c=el: c.GetCachedPropertyValue(self.P["IsEnabled"]), False)))
                    toolbar_classes.add(bc)
                    if bc == "AcquireButton" and not boff and ben:
                        acquire_visible = True
                        ar = _safe(lambda c=el: c.CachedBoundingRectangle)
                        if ar is not None and ar.right > ar.left and ar.bottom > ar.top:
                            acquire_rect = [int(ar.left), int(ar.top), int(ar.right - ar.left), int(ar.bottom - ar.top)]

        # The rectangle only for SEM's toolbar (2026.12.22.10): LiveNavCam's LiveToolbar has a visible, enabled
        # AcquireButton too (next to MoveToSemButton / NavCamFocusButton), and a click there would take a NavCam
        # picture while acquire_sem waits for a SEM TIFF. acquire_visible (the busy test) is unchanged.
        if acquire_rect is not None and not ui_map.sem_toolbar(toolbar_classes):
            acquire_rect = None
        return {
            "busy": busy_kind,
            "acquire_visible": acquire_visible,
            "acquire_rect": acquire_rect,
            "toolbar": sorted(toolbar_classes),
            "cancel_rect": cancel_rect,
            "countdown": countdown,
        }


# ---- High-level Pure UI backend -------------------------------------------------------------------------------------
_GALLERY_IMAGE_EXTS = (".tif", ".tiff", ".png", ".jpg", ".jpeg")


def _list_gallery_images(folder: Path, exts: tuple[str, ...] = _GALLERY_IMAGE_EXTS) -> dict[str, tuple[int, int]]:
    out: dict[str, tuple[int, int]] = {}
    try:
        with os.scandir(folder) as it:
            for e in it:
                low = e.name.lower()
                if not any(low.endswith(ext) for ext in exts):
                    continue
                try:
                    if not e.is_file():
                        continue
                    st = e.stat()
                    out[e.path] = (st.st_mtime_ns, st.st_size)
                except OSError:
                    continue
    except OSError:
        return out
    return out


def _list_tiffs(folder: Path) -> dict[str, tuple[int, int]]:
    return _list_gallery_images(folder, exts=(".tif", ".tiff"))


class WinPureBackend:
    """Drives PhenomUserInterface 1.10.6-rel on Windows from the interactive desktop session."""

    mode = "ui"

    def __init__(self, gallery_dir: str | Path, *, process_name: str = "PhenomUserInterface"):
        self.gallery_dir = Path(gallery_dir)
        self.process_name = process_name
        self.win = Win32Input()
        # IUIAutomation COM pointers belong to the thread apartment that created them:
        # keep one UIAReader per thread (Bridge runs watch and verb handlers on separate threads).
        self._uia_local = threading.local()
        # Stage U2 position tracker: dead-reckoned from keyboard steps and closed-loop anchored to <FeiImage>
        self._pos_m: list[float] = [0.0, 0.0]
        self._has_fei_anchor: bool = False
        self._fei_offset_m: list[float] | None = None
        self._last_fei_pos_m: list[float] | None = None
        self._last_beam_shift_m: list[float] | None = None
        self._last_fei_size_px: list[int] | None = None
        # Cached (wd_m, max_hfw_m, min_mag) learned when a zoom-out hits Phenom UI's WD-dependent min-Mag floor
        self._wd_hfw_ceiling: tuple[float, float, float] | None = None
        # Cached (sw, sh, hy, cy) learned when Topological imaging dial click hits closed-loop on this window layout
        self._dial_cy_cache: tuple[int, int, int, float] | None = None
        # Short-lived UI snapshot & AcquireButton rect cache to avoid redundant back-to-back UIA tree walks
        self._last_snap: tuple[dict, list[dict], list, float] | None = None
        self._last_state: dict | None = None
        self._last_state_at: float = float("-inf")
        self._acquire_btn_cache: tuple[int, list[int] | None, list[int]] | None = None
        self._keep_awake = DesktopKeepAwake(self.win)

    def start_keep_awake(self) -> bool:
        return self._keep_awake.start()

    def stop_keep_awake(self) -> None:
        self._keep_awake.stop()

    def keep_awake(self) -> None:
        self._keep_awake.pulse()

    def _desktop_locked(self) -> bool:
        fn = getattr(self.win, "is_desktop_locked", None)
        if fn is None:
            return False
        try:
            return bool(fn()[0])
        except Exception:  # noqa: BLE001
            return False

    TRUST_STATE_S = 10.0   # set_presets(trust_cached=True): this backend's own reading, at most this old

    def _invalidate_snap(self, *, drop_acquire_btn: bool = False) -> None:
        self._last_snap = None
        if drop_acquire_btn:
            self._acquire_btn_cache = None

    def _snap_fresh(self, max_age_s: float = 0.0) -> tuple[dict, list[dict], list]:
        if max_age_s > 0.0:
            cached = getattr(self, "_last_snap", None)
            if cached is not None and (time.monotonic() - cached[3]) <= max_age_s:
                return cached[0], cached[1], cached[2]
        w, nodes, elems = self._snapshot()
        self._last_snap = (w, nodes, elems, time.monotonic())
        return w, nodes, elems

    def cached_state(self) -> dict | None:
        st = getattr(self, "_last_state", None)
        if not isinstance(st, dict):
            return None
        out = dict(st)
        out["stage_m"] = list(getattr(self, "_pos_m", [0.0, 0.0]))
        out["stage_mode"] = "FeiImage" if getattr(self, "_has_fei_anchor", False) else "KeySteps"
        bs = getattr(self, "_last_beam_shift_m", None)
        if bs is not None:
            out["beam_shift_m"] = list(bs)
        fsz = getattr(self, "_last_fei_size_px", None)
        if fsz is not None:
            out["fei_size_px"] = list(fsz)
        return out

    def _reset_stage(self) -> None:
        self._pos_m = [0.0, 0.0]
        self._has_fei_anchor = False
        self._fei_offset_m = None

    def sync_stage(self) -> None:
        """Promote relative stage coordinates to <FeiImage> <samplePosition> frame between requests (no mid-run jump)."""
        if not self._has_fei_anchor and self._fei_offset_m is not None:
            self._pos_m = [
                round(self._pos_m[0] + self._fei_offset_m[0], 9),
                round(self._pos_m[1] + self._fei_offset_m[1], 9),
            ]
            self._fei_offset_m = None
            self._has_fei_anchor = True

    def _update_stage_from_fei(self, meta: dict | None) -> None:
        if not meta:
            return
        ch = meta.get("crop_hint")
        if isinstance(ch, (list, tuple)) and len(ch) == 4 and int(ch[2]) > 0 and int(ch[3]) > 0:
            self._last_fei_size_px = [int(ch[2]), int(ch[3])]
        bs = meta.get("beam_shift_m")
        if isinstance(bs, (list, tuple)) and len(bs) == 2:
            self._last_beam_shift_m = [float(bs[0]), float(bs[1])]
        pos = meta.get("stage_m")
        if not (isinstance(pos, (list, tuple)) and len(pos) == 2):
            return
        fx, fy = float(pos[0]), float(pos[1])
        self._last_fei_pos_m = [fx, fy]
        if self._has_fei_anchor:
            # Closed-loop update when within 2 mm (guards against manual sample reload jumps mid-run)
            if math.hypot(fx - self._pos_m[0], fy - self._pos_m[1]) < 0.002:
                self._pos_m = [fx, fy]
        elif self._fei_offset_m is None:
            # First TIFF of sequence: store offset without jumping self._pos_m during an active request
            self._fei_offset_m = [fx - self._pos_m[0], fy - self._pos_m[1]]
        else:
            mx, my = fx - self._fei_offset_m[0], fy - self._fei_offset_m[1]
            if math.hypot(mx - self._pos_m[0], my - self._pos_m[1]) < 0.002:
                self._pos_m = [mx, my]

    def _get_uia(self) -> UIAReader:
        r = getattr(self._uia_local, "reader", None)
        if r is None:
            r = UIAReader()
            self._uia_local.reader = r
        return r

    def _window(self) -> dict:
        w = self.win.find_window(self.process_name)
        if not w:
            raise RuntimeError(f"{self.process_name} window not found in this desktop session")
        return w

    def info(self) -> dict:
        w = self.win.find_window(self.process_name)
        locked = self._desktop_locked()
        if not w:
            return {"running": False, "reachable": False, "why": f"{self.process_name} is not open in this desktop session",
                    "gallery_dir": str(self.gallery_dir), **({"desktop_locked": True} if locked else {})}
        return {"running": True, "reachable": True, "pid": w["pid"], "title": w["title"],
                "minimized": w["minimized"], "gallery_dir": str(self.gallery_dir), "desktop_locked": locked}

    def _snapshot(self) -> tuple[dict, list[dict], list]:
        w = self._window()
        nodes, elems = self._get_uia().snapshot(w["hwnd"])
        return w, nodes, elems

    def _parse_state(self, w: dict, nodes: list[dict]) -> dict:
        st = ui_map.parse_snapshot(nodes)
        if st.get("instrument_mode") == "StandbyOrUnloaded":
            self._reset_stage()
            self._invalidate_snap(drop_acquire_btn=True)
        st["window_title"] = w.get("title", "")
        st["pid"] = w["pid"]
        st["gallery_dir"] = str(self.gallery_dir)
        st["desktop_locked"] = self._desktop_locked()
        st["stage_m"] = list(self._pos_m)
        st["stage_mode"] = "FeiImage" if self._has_fei_anchor else "KeySteps"
        if self._last_beam_shift_m is not None:
            st["beam_shift_m"] = list(self._last_beam_shift_m)
        if self._last_fei_size_px is not None:
            st["fei_size_px"] = list(self._last_fei_size_px)
        self._last_state = dict(st)
        self._last_state_at = time.monotonic()
        return st

    def read_state(self) -> dict:
        w, nodes, _ = self._snap_fresh(0.0)
        return self._parse_state(w, nodes)

    def _click_node(self, w: dict, node: dict, *, allow_offscreen_rect: bool = False,
                    button: str = "left", restore_cursor: bool = True) -> dict:
        rect = node.get("rect")
        if not rect or len(rect) < 4:
            raise RuntimeError(f"UI control {node.get('id') or node.get('class_base')} has no bounding rect")
        if node.get("offscreen") and not (allow_offscreen_rect and rect[0] >= 0 and rect[1] >= 0):
            raise RuntimeError(f"UI control {node.get('id') or node.get('class_base')} is offscreen")
        cx = int(rect[0] + rect[2] // 2)
        cy = int(rect[1] + rect[3] // 2)
        self._invalidate_snap()
        self.win.focus_window(w["hwnd"])
        kw: dict = {"expected_pid": w["pid"], "target_hwnd": w["hwnd"]}
        if button != "left":
            kw["button"] = button
        if not restore_cursor:
            kw["restore_cursor"] = False
        return self.win.click_screen(cx, cy, **kw)

    def _hover_tooltip(self, w: dict, node: dict, *, wait_s: float = 2.5) -> str | None:
        """Hover over `node` without clicking and return the visible Qt Quick ToolTip text (or None)."""
        rect = node.get("rect")
        if not rect or len(rect) < 4:
            raise RuntimeError(f"UI control {node.get('id') or node.get('class_base')} has no bounding rect")
        cx = int(rect[0] + rect[2] // 2)
        cy = int(rect[1] + rect[3] // 2)
        self.win.focus_window(w["hwnd"])
        h = self.win.hover_screen(cx, cy, expected_pid=w["pid"], target_hwnd=w["hwnd"])
        try:
            t0 = time.monotonic()
            while time.monotonic() - t0 < wait_s:
                time.sleep(0.25)
                nodes, _ = self._get_uia().snapshot(w["hwnd"])
                tip = ui_map.find_tooltip(nodes)
                if tip:
                    return tip
            return None
        finally:
            self.win.release_hover(h)

    def _find_toolbar_button(self, class_prefix: str, *, use_cache: bool = False,
                             reuse_max_s: float = 0.0) -> tuple[dict, dict, list[dict]]:
        """Focus Phenom UI first so occluded/auto-hidden LiveToolbar buttons come onscreen, then locate button."""
        w = self._window()
        if use_cache and class_prefix == "AcquireButton":
            # 2026.12.22.8: not a remembered position (2026.12.22.7 clicked one checked only against the window's
            # rectangle: after a switch to NavCam made at the PC, or a toolbar laid out anew in a window of the same
            # size, that click lands on another button). The LiveToolbar's own children, read now in one shallow
            # call (fast_busy_poll), give the AcquireButton's rectangle only when it is there, visible and enabled.
            was_fg = hasattr(self.win, "user32") and self.win.user32.GetForegroundWindow() == w["hwnd"]
            self.win.focus_window(w["hwnd"])
            if not was_fg:
                time.sleep(0.1)
            try:
                poll = self._get_uia().fast_busy_poll(w["hwnd"])
            except Exception:  # noqa: BLE001 - the full snapshot below
                poll = {}
            r = poll.get("acquire_rect") if isinstance(poll, dict) else None
            if r and len(r) == 4 and r[2] > 0 and r[3] > 0 and not poll.get("busy"):
                return w, {"class_base": "AcquireButton", "rect": list(r), "offscreen": False, "from_poll": True}, []
        if reuse_max_s > 0.0:
            cached = getattr(self, "_last_snap", None)
            if cached is not None and (time.monotonic() - cached[3]) <= reuse_max_s and cached[0]["hwnd"] == w["hwnd"]:
                nodes = cached[1]
                btn = ui_map.find_button(nodes, class_prefix, visible_only=True)
                if btn is None:
                    cand = ui_map.find_button(nodes, class_prefix, visible_only=False)
                    if cand is not None and cand.get("rect") and cand["rect"][0] >= 0 and cand["rect"][1] >= 0:
                        btn = cand
                if btn is not None:
                    self.win.focus_window(w["hwnd"])
                    return w, btn, nodes
        was_fg = hasattr(self.win, "user32") and self.win.user32.GetForegroundWindow() == w["hwnd"]
        self.win.focus_window(w["hwnd"])
        if not was_fg:
            time.sleep(0.15)
        nodes, elems = self._get_uia().snapshot(w["hwnd"])
        self._last_snap = (w, nodes, elems, time.monotonic())
        btn = ui_map.find_button(nodes, class_prefix, visible_only=True)
        if btn is None:
            cand = ui_map.find_button(nodes, class_prefix, visible_only=False)
            if cand is not None and cand.get("rect") and cand["rect"][0] >= 0 and cand["rect"][1] >= 0:
                btn = cand
        if btn is None:
            st = ui_map.parse_snapshot(nodes)
            raise RuntimeError(f"{class_prefix} not visible (current state: {st['instrument_mode']}/{st['operational_mode']})")
        return w, btn, nodes

    def _set_drawer(self, want_open: bool) -> dict:
        w, nodes, _ = self._snap_fresh(1.0)
        st = ui_map.parse_snapshot(nodes)
        if bool(st.get("drawer_open")) == want_open:
            return st
        if not want_open:
            # Esc closes OperationalSettings directly on Phenom UI 1.10.6-rel; sending Esc then 'O'
            # closes and immediately reopens it. Try Esc first, falling back to plain 'O' only if still open.
            for key, wait_s in ((VK_ESCAPE, 0.7), (VK_O, 0.9)):
                self._invalidate_snap()
                self.win.focus_window(w["hwnd"])
                self.win.send_key(key)
                time.sleep(wait_s)
                _, nodes, _ = self._snap_fresh(0.0)
                st = ui_map.parse_snapshot(nodes)
                if not st.get("drawer_open"):
                    return st
            raise RuntimeError("could not close OperationalSettings drawer")
        for _ in range(2):
            self._invalidate_snap()
            self.win.focus_window(w["hwnd"])
            self.win.send_key(VK_ESCAPE)
            time.sleep(0.1)
            self.win.send_key(VK_O)
            time.sleep(0.9)
            _, nodes, _ = self._snap_fresh(0.0)
            st = ui_map.parse_snapshot(nodes)
            if bool(st.get("drawer_open")):
                return st
        raise RuntimeError("could not open OperationalSettings drawer with 'O'")

    def _set_side_panel(self, want_open: bool) -> dict:
        w, nodes, _ = self._snap_fresh(1.0)
        sp = ui_map.find_side_panel(nodes)
        if bool(sp["side_open"]) == want_open:
            return sp
        if not sp["toggle_xy"]:
            raise RuntimeError("SidePanel / ProbarPanel not found (is Phenom in SEM live view?)")
        for _ in range(2):
            tx, ty = sp["toggle_xy"]
            self._invalidate_snap()
            self.win.focus_window(w["hwnd"])
            self.win.click_screen(tx, ty, expected_pid=w["pid"], target_hwnd=w["hwnd"])
            time.sleep(0.65)
            w, nodes, _ = self._snap_fresh(0.0)
            sp = ui_map.find_side_panel(nodes)
            if bool(sp["side_open"]) == want_open:
                return sp
        raise RuntimeError(f"could not {'open' if want_open else 'close'} right-hand SidePanel")

    def set_topo_dial(self, angle_deg: float, strength: float = 1.0) -> dict:
        """Set the Phenom Pure's BSD Topological imaging dial to `(angle_deg, strength 0..1)`.

        Uses 0 deg = NorthSouth, 270 deg = EastWest, 45 deg = default BSD Topo, verifying the resulting angle
        closed-loop against the live Databar `Det.` text (`BSD <angle>°`). Automatically handles tall/fullscreen
        window vertical placement and collapsed `Topological imaging` sections on tall screens.
        """
        k = min(1.0, max(0.0, float(strength)))
        if k <= 0.02:
            return self.set_presets(detector="All")
        want_deg = float(angle_deg) % 360.0
        st0 = self.read_state()
        if st0["instrument_mode"] != "Operational" or st0["operational_mode"] != "LiveSem":
            raise RuntimeError(f"cannot set topo dial in {st0['instrument_mode']} / {st0['operational_mode']}")
        # Close OperationalSettings first so it never overlaps SidePanel or the '<'/'>' chevron
        if st0.get("drawer_open"):
            st0 = self._set_drawer(False)
        # Switch to BSD Topo BEFORE opening SidePanel so OperationalSettings never overlaps SidePanel
        if (st0.get("detector") or "") not in ("Topo", "EastWest", "NorthSouth"):
            st0 = self.set_presets(detector="Topo")

        was_side_open = bool(st0.get("side_panel_open"))
        sp = self._set_side_panel(True)
        try:
            # Safety fallback if 'Topological imaging' still wasn't visible yet
            if sp["topo_header"] is None:
                self.set_presets(detector="Topo")
                _, nodes, _ = self._snapshot()
                sp = ui_map.find_side_panel(nodes)
                if not sp["side_open"]:
                    sp = self._set_side_panel(True)
            if sp["topo_header"] is None:
                raise RuntimeError("Topological imaging section not found in SidePanel")
            def _click_topo_expand(sp_d: dict) -> bool:
                w_, _, _ = self._snap_fresh(1.0)
                if sp_d.get("topo_expand_btn") is not None:
                    self._click_node(w_, sp_d["topo_expand_btn"], allow_offscreen_rect=True)
                    return True
                if sp_d.get("topo_toggle_xy") is not None:
                    ex, ey = sp_d["topo_toggle_xy"]
                    self._invalidate_snap()
                    self.win.focus_window(w_["hwnd"])
                    self.win.click_screen(ex, ey, expected_pid=w_["pid"], target_hwnd=w_["hwnd"])
                    return True
                return False

            toggled_expand = False
            if not sp["dial_expanded"]:
                for _ in range(2):
                    if not _click_topo_expand(sp):
                        raise RuntimeError("Topological imaging expand button not found in SidePanel")
                    toggled_expand = True
                    time.sleep(0.6)
                    _, nodes_e, _ = self._snap_fresh(0.0)
                    sp = ui_map.find_side_panel(nodes_e)
                    if sp["dial_expanded"]:
                        break

            def _ang_err(got: float | None) -> float:
                if got is None:
                    return 999.0
                return ((float(got) - want_deg + 180.0) % 360.0) - 180.0

            def _candidate_geoms(base: dict, side_rect: list[int] | None) -> list[dict]:
                sw = int(round(float(base.get("sw") or (side_rect[2] if side_rect else 400))))
                sh = int(round(float(side_rect[3]))) if side_rect else 0
                hy = int(round(float(base.get("hy") or 0)))
                hdr_pad = float(base.get("hdr_pad") or max(32.0, 0.08 * sw))
                avail_h = float(base.get("avail_h") or 0.0)
                r_rim = float(base["r_rim"])
                side_bot = float(base.get("side_bot") or (hy + hdr_pad + avail_h))
                lo_cy = hy + hdr_pad + r_rim + 0.01 * sw
                hi_cy = max(lo_cy, side_bot - r_rim - 0.03 * sw)
                dedup_px = max(18.0, 0.045 * sw)

                raw_cys: list[float] = []
                cache = getattr(self, "_dial_cy_cache", None)
                if cache is not None and cache[0] == sw and cache[1] == sh and abs(cache[2] - hy) <= max(6, int(0.02 * sw)):
                    raw_cys.append(float(cache[3]))
                raw_cys.append(float(base["cy"]))
                if avail_h > 0.65 * sw:
                    # Tall/fullscreen window: cover vertically centered, lower-aligned, and header-tight dial placements
                    raw_cys.append(min(hi_cy, max(lo_cy, (hy + hdr_pad) + avail_h / 2.0)))
                    raw_cys.append(min(hi_cy, max(lo_cy, side_bot - 0.396 * avail_h)))
                    raw_cys.append(min(hi_cy, lo_cy + 0.04 * sw))

                out: list[dict] = []
                for cy_c in raw_cys:
                    if all(abs(cy_c - float(prev["cy"])) >= dedup_px for prev in out):
                        out.append({**base, "cy": round(cy_c, 2)})
                return out

            prev_ang = st0.get("topo_angle_deg")
            st = st0
            last_xy: tuple[int, int] | None = None
            tested_cys: list[float] = []
            geom: dict | None = None

            def _probe_once() -> tuple[bool, bool, dict]:
                nonlocal st, last_xy, geom
                w, nodes, _ = self._snap_fresh(1.0)
                sp_now = ui_map.find_side_panel(nodes)
                geom = ui_map.topo_dial_geometry(nodes)
                if geom is None:
                    raise RuntimeError("Topological imaging dial geometry unavailable after expanding section")
                sw = int(round(float(geom.get("sw") or (sp_now["side_rect"][2] if sp_now["side_rect"] else 400))))
                sh = int(round(float(sp_now["side_rect"][3]))) if sp_now["side_rect"] else 0
                hy = int(round(float(geom.get("hy") or 0)))
                any_moved = False
                for idx_g, g in enumerate(_candidate_geoms(geom, sp_now["side_rect"])):
                    tested_cys.append(float(g["cy"]))
                    click_deg = want_deg
                    click_k = k if idx_g == 0 else max(0.78, k * 0.88)
                    max_tries = 2
                    for attempt in range(max_tries):
                        tx, ty = ui_map.topo_dial_click_xy(g, click_deg, click_k)
                        last_xy = (tx, ty)
                        self._invalidate_snap()
                        self.win.focus_window(w["hwnd"])
                        self.win.click_screen(tx, ty, expected_pid=w["pid"], target_hwnd=w["hwnd"])
                        time.sleep(0.6)
                        st = self.read_state()
                        got_ang = st.get("topo_angle_deg")
                        err = _ang_err(got_ang)
                        moved_here = got_ang is not None and got_ang != prev_ang
                        if moved_here:
                            any_moved = True
                        if abs(err) <= 8.0:
                            # If we landed via an inward fallback strength, polish to full requested strength once
                            if click_k < k - 0.05:
                                tx2, ty2 = ui_map.topo_dial_click_xy(g, click_deg, k)
                                last_xy = (tx2, ty2)
                                self._invalidate_snap()
                                self.win.focus_window(w["hwnd"])
                                self.win.click_screen(tx2, ty2, expected_pid=w["pid"], target_hwnd=w["hwnd"])
                                time.sleep(0.55)
                                st2 = self.read_state()
                                if abs(_ang_err(st2.get("topo_angle_deg"))) <= 8.0:
                                    st = st2
                            self._dial_cy_cache = (sw, sh, hy, float(g["cy"]))
                            return True, True, sp_now
                        if attempt == 0:
                            if moved_here and abs(err) <= 45.0:
                                # Small angular offset from layout rounding: refine angle closed-loop
                                click_deg = (click_deg - err) % 360.0
                                click_k = k
                            elif idx_g == 0:
                                # Click may have grazed outer rim: step slightly inward at same angle
                                click_deg = want_deg
                                click_k = max(0.75, k * 0.82)
                            else:
                                break
                return False, any_moved, sp_now

            ok, any_moved, sp_cur = _probe_once()
            # On tall/fullscreen screens, a collapsed 'Topological imaging' section can still have
            # (side_bot - hy) >= 0.40 * sw. If no click moved the angle at all, toggle its expand chevron and retry.
            auto_toggled = False
            if not ok and not any_moved and not toggled_expand and (
                sp_cur.get("topo_expand_btn") is not None or sp_cur.get("topo_toggle_xy") is not None
            ):
                _click_topo_expand(sp_cur)
                auto_toggled = True
                time.sleep(0.6)
                ok, any_moved, sp_cur = _probe_once()
                if not ok and not any_moved:
                    # Restore the chevron state before reporting failure
                    try:
                        _click_topo_expand(sp_cur)
                    except Exception:  # noqa: BLE001
                        pass

            err = _ang_err(st.get("topo_angle_deg"))
            if not ok and abs(err) > 10.0:
                raise RuntimeError(
                    f"Pure UI topo dial did not reach {want_deg:.0f}° (read Det.={st.get('detector_text')!r}, "
                    f"angle={st.get('topo_angle_deg')}, side={sp_cur.get('side_rect')}, "
                    f"hdr={(sp_cur.get('topo_header') or {}).get('rect')}, geom={geom}, "
                    f"last_xy={last_xy}, tested_cys={tested_cys}, auto_toggled={auto_toggled})"
                )
            return st
        finally:
            if not was_side_open:
                try:
                    self._set_side_panel(False)
                except Exception:  # noqa: BLE001
                    pass

    def set_presets(self, *, kv: float | None = None, spot: float | str | None = None,
                    detector: str | None = None, averaging: int | str | None = None,
                    size_px=None, trust_cached: bool = False) -> dict:
        cached = getattr(self, "_last_state", None) if trust_cached else None
        age = time.monotonic() - float(getattr(self, "_last_state_at", float("-inf")))
        if (
            isinstance(cached, dict)
            and age <= self.TRUST_STATE_S          # 2026.12.22.8: a reading this old at most (none: no limit before)
            and cached.get("instrument_mode") == "Operational"
            and cached.get("operational_mode") == "LiveSem"
            and not cached.get("busy")
        ):
            st0 = dict(cached)
        else:
            st0 = self.read_state()
        if st0["instrument_mode"] != "Operational" or st0["operational_mode"] != "LiveSem":
            raise RuntimeError(f"cannot change presets in {st0['instrument_mode']} / {st0['operational_mode']}")

        targets: list[tuple[str, str, float]] = []  # (kind, automation_id, settle_s)
        want_kv = None
        want_spot = None
        want_det = None
        want_dial_deg: tuple[float, float] | None = None
        want_avg = None
        want_size = None
        if kv is not None:
            want_kv, aid = ui_map.resolve_kv_preset(kv)
            if st0.get("kv") is None or abs(float(st0["kv"]) - want_kv) > 0.25:
                targets.append(("kv", aid, 1.5))
        if spot is not None:
            want_spot, _, aid = ui_map.resolve_spot_preset(spot)
            if (st0.get("spot_preset") or "").lower() != want_spot.lower():
                targets.append(("spot", aid, 0.8))
        if detector is not None:
            want_det, aid = ui_map.resolve_detector_preset(detector)
            if want_det in ui_map.TOPO_DETECTOR_ANGLES:
                deg = ui_map.TOPO_DETECTOR_ANGLES[want_det]
                if (st0.get("detector") or "").lower() != want_det.lower():
                    want_dial_deg = (deg, 1.0)
                want_det = None  # applied via SidePanel Topo dial after closing OperationalSettings
            elif want_det == "Topo" and (st0.get("detector") or "") in ("EastWest", "NorthSouth"):
                # detectorModeButton(Topo) is already On at 0°/270°: restore 45° cleanly via the dial
                want_dial_deg = (45.0, 0.65)
                want_det = None
            elif (st0.get("detector") or "").lower() != want_det.lower():
                targets.append(("detector", aid, 0.8))
        if averaging is not None:
            want_avg, _, aid = ui_map.resolve_averaging_preset(averaging)
            if (st0.get("averaging") or "").lower() != want_avg.lower():
                targets.append(("averaging", aid, 0.4))
        if size_px is not None:
            sz, aid = ui_map.resolve_acquire_size(size_px, choices=(st0.get("presets") or {}).get("acquire_size_choices"))
            want_size = list(sz)
            if list(st0.get("acquire_size_px") or []) != want_size:
                targets.append(("size_px", aid, 0.4))

        if not targets and want_dial_deg is None:
            return st0

        st = st0
        was_side_open = bool(st0.get("side_panel_open"))
        if targets:
            def _kind_matched(s_: dict, kind: str) -> bool:
                if kind == "kv":
                    return want_kv is None or (s_.get("kv") is not None and abs(float(s_["kv"]) - want_kv) <= 0.35)
                if kind == "spot":
                    return want_spot is None or (s_.get("spot_preset") or "").lower() == want_spot.lower()
                if kind == "detector":
                    if want_det is None:
                        return True
                    got_det = (s_.get("detector") or "").lower()
                    if want_det == "Topo":
                        return got_det in ("topo", "eastwest", "northsouth")
                    return got_det == want_det.lower()
                if kind == "averaging":
                    return want_avg is None or (s_.get("averaging") or "").lower() == want_avg.lower()
                if kind == "size_px":
                    return want_size is None or list(s_.get("acquire_size_px") or []) == want_size
                return True

            def _matched(s_: dict) -> bool:
                if s_.get("busy"):
                    return False
                return all(_kind_matched(s_, k_) for k_ in ("kv", "spot", "detector", "averaging", "size_px"))

            def _apply_targets(pending: list[tuple[str, str, float]], cur_st: dict) -> None:
                # Close SidePanel first if open so OperationalSettings never overlaps it
                if was_side_open:
                    try:
                        self._set_side_panel(False)
                    except Exception:  # noqa: BLE001
                        pass
                was_open = bool(cur_st.get("drawer_open"))
                self._set_drawer(True)
                try:
                    for _kind, aid, settle in pending:
                        for attempt in range(2):
                            w, nodes, _ = self._snap_fresh(1.0)
                            nd = ui_map.find_preset(nodes, aid)
                            if nd is None:
                                raise RuntimeError(f"preset control {aid!r} not found in OperationalSettings")
                            if nd.get("toggle") == "On":
                                break
                            self._click_node(w, nd, allow_offscreen_rect=True)
                            time.sleep(settle)
                            _, nodes2, _ = self._snap_fresh(0.0)
                            nd2 = ui_map.find_preset(nodes2, aid)
                            if nd2 is not None and nd2.get("toggle") == "On":
                                break
                            if attempt == 0:
                                time.sleep(0.4)
                finally:
                    if not was_open:
                        try:
                            self._set_drawer(False)
                        except Exception:  # noqa: BLE001
                            pass

            _apply_targets(targets, st0)

            # Poll until every changed preset reads back on the databar/settings; if a click was ignored
            # (e.g. right after NavCam->SEM transition), re-apply unmatched targets once mid-poll.
            wait_s = 35.0 if want_kv is not None else (15.0 if (want_spot is not None or want_det is not None) else 6.0)
            retry_after_s = min(8.0, wait_s * 0.4)
            retried = False
            t0 = time.monotonic()
            st = self.read_state()
            while not _matched(st) and time.monotonic() - t0 < wait_s:
                if not retried and not st.get("busy") and (time.monotonic() - t0) >= retry_after_s:
                    missing = [t for t in targets if not _kind_matched(st, t[0])]
                    if missing:
                        retried = True
                        _apply_targets(missing, st)
                        st = self.read_state()
                        continue
                time.sleep(0.5)
                st = self.read_state()
            if not _matched(st):
                raise RuntimeError(
                    f"Pure UI preset did not take effect within {wait_s:.0f} s "
                    f"(wanted kv={want_kv}, spot={want_spot}, det={want_det}, avg={want_avg}, size={want_size}; "
                    f"read kv={st.get('kv')}, spot={st.get('spot_preset')}, det={st.get('detector')}, "
                    f"avg={st.get('averaging')}, size={st.get('acquire_size_px')})"
                )
        if want_dial_deg is not None:
            st = self.set_topo_dial(want_dial_deg[0], want_dial_deg[1])
        if was_side_open:
            try:
                self._set_side_panel(True)
            except Exception:  # noqa: BLE001
                pass
        return st

    def _commit_databar_edit(self, field: str, val_str: str) -> dict:
        w, nodes, elems = self._snap_fresh(1.0)
        ed = ui_map.find_databar_edits(nodes)
        slot = ed.get(field)
        if slot is None:
            raise RuntimeError(f"Databar {field.upper()} Edit control not found (is Phenom in SEM live view?)")
        idx = nodes.index(slot["node"])
        el = elems[idx]
        uia = self._get_uia()
        self._invalidate_snap()
        uia.set_value_and_focus(el, val_str)
        time.sleep(0.15)
        self.win.focus_window(w["hwnd"])
        uia.focus_element(el)
        time.sleep(0.15)
        self.win.send_key(VK_RETURN)
        time.sleep(1.0)
        # Press Escape after Enter so any uncommitted/rejected string in the TextField reverts immediately to the
        # true live value rather than poisoning subsequent read_state() or move_stage() calls.
        self.win.send_key(VK_ESCAPE)
        time.sleep(0.2)
        return self.read_state()

    def set_label(self, label: str) -> dict:
        """Set the Databar sample label (filename prefix for Phenom UI TIFFs and burnt-in databar text)."""
        want = ui_map.sanitize_label(label)
        st0 = self.read_state()
        if not want or st0.get("operational_mode") not in ("LiveSem", "LiveNavCam"):
            return st0
        if ui_map.norm_space(st0.get("label")) == want:
            return st0
        return self._commit_databar_edit("label", want)

    def set_hfw(self, hfw_m: float) -> dict:
        target_m = float(hfw_m)
        st0 = self.read_state()
        cur_m = st0.get("hfw_m")
        cur_mag = st0.get("mag")
        cur_unit = (st0.get("fw_unit") or "µm").strip().lower()
        wd_now = st0.get("wd_m")
        ceil = getattr(self, "_wd_hfw_ceiling", None)
        if (
            ceil is not None
            and wd_now is not None
            and abs(float(wd_now) - ceil[0]) < 1.5e-4
            and target_m > ceil[1] * 1.005
        ):
            # Already measured the WD-limited max FW at this WD: clamp target directly instead of triggering
            # rejected Databar edits ("The magnification value entered results in a FW that is out of range").
            target_m = ceil[1]
            if cur_m and abs(cur_m - target_m) / max(target_m, 1e-9) < 0.015:
                return st0
        if cur_m and abs(cur_m - target_m) / max(target_m, 1e-9) < 0.005:
            return st0

        # Optical invariant: Mag. * FW is constant for the live viewport. When Phenom UI rejects an out-of-range
        # Databar edit (e.g. "2.500 mm" above the WD-limited max FW), it can leave the typed string sitting in
        # that Edit even after Enter+Esc while the paired field (Mag. or FW) stays unchanged. Cross-checking
        # Mag. * FW catches poisoned reads with certainty and immediately reverts the rejected Edit.
        k0 = (float(cur_m) * float(cur_mag)) if (cur_m and cur_mag and cur_m > 0 and cur_mag > 0) else None

        def _consistent(st: dict) -> bool:
            if k0 is None:
                return True
            m, g = st.get("hfw_m"), st.get("mag")
            if not (m and g and m > 0 and g > 0):
                return True
            return abs((float(m) * float(g)) / k0 - 1.0) <= 0.04

        def _paired_ok(field: str, cand: dict, known_st: dict) -> bool:
            if not _consistent(cand):
                return False
            m0, g0 = known_st.get("hfw_m"), known_st.get("mag")
            m1, g1 = cand.get("hfw_m"), cand.get("mag")
            if not (m0 and g0 and m1 and g1 and m0 > 0 and g0 > 0 and m1 > 0 and g1 > 0):
                return True
            dm = abs(float(m1) - float(m0)) / float(m0)
            dg = abs(float(g1) - float(g0)) / float(g0)
            # If the edited box changed by >=1% while its paired box did not move at all, the edit was rejected.
            if field == "fw" and dm >= 0.01 and dg < 0.005:
                return False
            if field == "mag" and dg >= 0.01 and dm < 0.005:
                return False
            return True

        def _close(st: dict) -> bool:
            got = st.get("hfw_m")
            return bool(got and _consistent(st) and abs(got - target_m) / max(target_m, 1e-9) <= 0.025)

        def _moved(st: dict, ref_m: float | None) -> bool:
            got = st.get("hfw_m")
            return bool(got and ref_m and _consistent(st) and abs(got - ref_m) / max(ref_m, 1e-9) >= 0.01)

        def _fmt_fw(unit_str: str, *, val_m: float = target_m, mm_decimals: int = 3) -> str:
            u = (unit_str or "µm").strip().lower()
            if "mm" in u:
                return f"{val_m * 1e3:.{mm_decimals}f}"
            if "nm" in u:
                return f"{round(val_m * 1e9):d}"
            val_um = val_m * 1e6
            return f"{val_um:.1f}" if val_um < 100 else f"{round(val_um):d}"

        def _try_edit(field: str, val_str: str, known_st: dict) -> tuple[dict, bool]:
            cand = self._commit_databar_edit(field, val_str)
            if not _paired_ok(field, cand, known_st):
                # Rejected edit poisoned the TextField while the paired Databar field stayed unchanged: revert it.
                try:
                    if field == "fw" and known_st.get("hfw_m"):
                        u_k = known_st.get("fw_unit") or cur_unit
                        rev = self._commit_databar_edit("fw", _fmt_fw(u_k, val_m=float(known_st["hfw_m"])))
                        if "mm" in u_k.lower() and not _consistent(rev):
                            self._commit_databar_edit("fw", _fmt_fw(u_k, val_m=float(known_st["hfw_m"]), mm_decimals=2))
                    elif field == "mag" and known_st.get("mag"):
                        self._commit_databar_edit("mag", f"{int(round(float(known_st['mag']))):d}")
                except Exception:  # noqa: BLE001
                    pass
                return known_st, False
            return cand, _moved(cand, known_st.get("hfw_m"))

        # Crossing upward from µm (< 1 mm) -> >= 1 mm: Phenom UI's µm Edit rejects >= 1000 µm when showing < 1 mm,
        # while Databar Mag. ('×') spans the full zoom range without unit switches. Hop via Mag. first, then polish FW.
        cross_up = ("mm" not in cur_unit) and bool(cur_m and cur_m < 990e-6) and (target_m >= 990e-6)
        st = st0
        if not cross_up:
            st, moved = _try_edit("fw", _fmt_fw(cur_unit), st)
            if _close(st):
                return st
            # Some Phenom UI mm fields reject 3 decimals ("1.200") while accepting 2 decimals ("1.20")
            if "mm" in cur_unit and not moved:
                st, _ = _try_edit("fw", _fmt_fw(cur_unit, mm_decimals=2), st)
                if _close(st):
                    return st

        got_m = st.get("hfw_m") or cur_m
        got_mag = st.get("mag") or cur_mag
        if got_m and got_mag and got_m > 0 and got_mag > 0:
            want_mag = max(1, int(round(float(got_mag) * (float(got_m) / target_m))))
            if (
                ceil is not None
                and wd_now is not None
                and abs(float(wd_now) - ceil[0]) < 1.5e-4
                and len(ceil) >= 3
                and ceil[2]
            ):
                want_mag = max(want_mag, int(math.ceil(float(ceil[2]))))
            st, moved = _try_edit("mag", f"{want_mag:d}", st)
            if _close(st):
                return st
            # When zooming OUT (want_mag < got_mag), Phenom UI rejects any Mag below its WD-dependent minimum
            # floor (leaving FW trapped zoomed-in, e.g. 105 µm when restoring 1262 µm at WD 7.6 mm).
            # Probe slightly above want_mag, check if already at the WD ceiling, then geometrically bracket upward.
            cur_mag_i = int(round(float(got_mag)))
            at_ceiling = False
            hit_floor = False
            if want_mag < cur_mag_i and not moved:
                hit_floor = True
                lo_rej = want_mag
                hi_ok = cur_mag_i
                first_probe = max(lo_rej + 1, int(math.ceil(want_mag * 1.03)))
                if first_probe < hi_ok:
                    st_p, _ = _try_edit("mag", f"{first_probe:d}", st)
                    got_p = st_p.get("hfw_m")
                    if got_p and got_p > got_m * 1.005:
                        st = st_p
                        hi_ok = int(round(float(st.get("mag") or first_probe)))
                        if _close(st):
                            return st
                    else:
                        lo_rej = first_probe
                # If neither want_mag nor first_probe widened FW, test 5% below current Mag to detect WD ceiling in 1 edit
                if hi_ok == cur_mag_i:
                    ceil_probe = cur_mag_i - max(3, int(round(cur_mag_i * 0.05)))
                    if ceil_probe > lo_rej:
                        st_c, _ = _try_edit("mag", f"{ceil_probe:d}", st)
                        got_c = st_c.get("hfw_m")
                        if got_c and got_c > got_m * 1.005:
                            st = st_c
                            hi_ok = int(round(float(st.get("mag") or ceil_probe)))
                            if _close(st):
                                return st
                        else:
                            at_ceiling = True
                if not at_ceiling:
                    for _ in range(6):
                        if hi_ok - lo_rej <= max(2, int(hi_ok * 0.03)):
                            break
                        mid = int(round(math.sqrt(lo_rej * hi_ok)))
                        if mid <= lo_rej or mid >= hi_ok:
                            break
                        ref_m = st.get("hfw_m") or got_m
                        st_p, _ = _try_edit("mag", f"{mid:d}", st)
                        got_p = st_p.get("hfw_m")
                        if got_p and got_p > ref_m * 1.005:
                            st = st_p
                            hi_ok = int(round(float(st.get("mag") or mid)))
                            if _close(st):
                                return st
                        else:
                            lo_rej = mid

            if not at_ceiling:
                new_unit = (st.get("fw_unit") or "µm").strip().lower()
                new_m = st.get("hfw_m")
                if not (("mm" not in new_unit) and bool(new_m and new_m < 990e-6) and (target_m >= 990e-6)):
                    st, moved_fw = _try_edit("fw", _fmt_fw(new_unit), st)
                    if "mm" in new_unit and not _close(st) and not moved_fw:
                        st, _ = _try_edit("fw", _fmt_fw(new_unit, mm_decimals=2), st)
            end_m = st.get("hfw_m")
            end_mag = st.get("mag")
            end_wd = st.get("wd_m") or wd_now
            if (at_ceiling or (hit_floor and end_m and end_m < target_m * 0.97)) and end_wd is not None and end_m:
                self._wd_hfw_ceiling = (float(end_wd), float(end_m), float(end_mag) if end_mag else 0.0)
        return st

    def auto_contrast(self, *, timeout_s: float = 6.0) -> dict:
        st0 = self.read_state()
        sl0 = st0.get("sliders") or {}
        prev = (sl0.get("contrast"), sl0.get("brightness"))
        if getattr(self, "_last_snap", None) is not None:
            w, btn, _ = self._find_toolbar_button("SemContrastBrightnessButton", reuse_max_s=1.0)
        else:
            w, btn, _ = self._find_toolbar_button("SemContrastBrightnessButton")
        self._click_node(w, btn, allow_offscreen_rect=True)
        t0 = time.monotonic()
        time.sleep(0.8)
        st = self.read_state()
        sl = st.get("sliders") or {}
        cur = (sl.get("contrast"), sl.get("brightness"))
        moved = (
            cur[0] is not None and prev[0] is not None
            and (
                abs(float(cur[0]) - float(prev[0])) > 0.002
                or (cur[1] is not None and prev[1] is not None and abs(float(cur[1]) - float(prev[1])) > 0.002)
            )
        )
        stable = 0
        while time.monotonic() - t0 < timeout_s:
            time.sleep(0.4)
            st = self.read_state()
            if st.get("busy"):
                stable = 0
                continue
            sl = st.get("sliders") or {}
            nxt = (sl.get("contrast"), sl.get("brightness"))
            if cur[0] is None or nxt[0] is None:
                if time.monotonic() - t0 >= 1.8:
                    break
                cur = nxt
                continue
            dc = abs(float(nxt[0]) - float(cur[0]))
            db = abs(float(nxt[1]) - float(cur[1])) if (nxt[1] is not None and cur[1] is not None) else 0.0
            if dc > 0.002 or db > 0.002:
                moved = True
                stable = 0
            else:
                stable += 1
                if (moved and stable >= 2) or (not moved and time.monotonic() - t0 >= 2.2 and stable >= 2):
                    break
            cur = nxt
        return st

    def autofocus(self, *, abort_check=None, publish=None, timeout_s: float = 35.0) -> dict:
        w, btn, _ = self._find_toolbar_button("SemFocusButton")
        self._click_node(w, btn, allow_offscreen_rect=True)
        uia = self._get_uia()
        t0 = time.monotonic()
        seen_busy = False
        quiet = 0
        while time.monotonic() - t0 < timeout_s:
            time.sleep(0.25)
            p = uia.fast_busy_poll(w["hwnd"])
            if abort_check and abort_check():
                r = p.get("cancel_rect") or uia.find_cancel_rect(w["hwnd"])
                if r:
                    self.win.focus_window(w["hwnd"])
                    try:
                        self.win.click_screen(r[0] + r[2] // 2, r[1] + r[3] // 2,
                                              expected_pid=w["pid"], target_hwnd=w["hwnd"])
                    except Exception:  # noqa: BLE001
                        self.win.send_key(VK_ESCAPE)
                else:
                    self.win.focus_window(w["hwnd"])
                    self.win.send_key(VK_ESCAPE)
                raise AbortError("autofocus cancelled")
            if p.get("busy") == "autofocus":
                seen_busy = True
                quiet = 0
                if publish:
                    publish({"instrument_mode": "Operational", "operational_mode": "LiveSem", "busy": "autofocus"})
            else:
                quiet += 1
                if seen_busy and quiet >= 3:
                    break
                if not seen_busy and time.monotonic() - t0 >= 5.0:
                    break
        return self.read_state()

    def acquire_sem(self, acq: dict, *, abort_check=None, publish=None, timeout_s: float = 150.0) -> dict:
        # Apply requested detector / size / averaging presets via OperationalSettings (skips snapshot if already set)
        self.set_presets(
            detector=acq.get("detector"),
            size_px=acq.get("size_px"),
            averaging=acq.get("frames"),
            trust_cached=True,
        )
        w, btn, _ = self._find_toolbar_button("AcquireButton", use_cache=True)
        used_btn_cache = bool(btn.get("from_poll"))

        before_tiffs = _list_tiffs(self.gallery_dir)
        t_wall = time.time()
        t0 = time.monotonic()
        self._click_node(w, btn, allow_offscreen_rect=True)

        uia = self._get_uia()
        seen_busy = False
        quiet = 0
        last_pub = 0.0
        retried_btn = False
        while time.monotonic() - t0 < timeout_s:
            time.sleep(0.15)
            p = uia.fast_busy_poll(w["hwnd"])
            if abort_check and abort_check():
                r = p.get("cancel_rect") or uia.find_cancel_rect(w["hwnd"])
                if r:
                    self.win.focus_window(w["hwnd"])
                    try:
                        self.win.click_screen(r[0] + r[2] // 2, r[1] + r[3] // 2,
                                              expected_pid=w["pid"], target_hwnd=w["hwnd"])
                    except Exception:  # noqa: BLE001
                        self.win.send_key(VK_ESCAPE)
                else:
                    self.win.focus_window(w["hwnd"])
                    self.win.send_key(VK_ESCAPE)
                # Wait briefly for AcquireButton to come back
                t_c = time.monotonic()
                while time.monotonic() - t_c < 15.0:
                    time.sleep(0.2)
                    if uia.fast_busy_poll(w["hwnd"]).get("acquire_visible"):
                        break
                raise AbortError("acquisition cancelled")
            busy_now = (p.get("busy") == "acquiring") or (not p.get("acquire_visible"))
            if busy_now:
                seen_busy = True
                quiet = 0
                now = time.monotonic()
                if publish and now - last_pub >= 1.0:
                    publish({
                        "instrument_mode": "Operational",
                        "operational_mode": "AcquireSemImage",
                        "busy": "acquiring",
                        "countdown": p.get("countdown"),
                    })
                    last_pub = now
            else:
                quiet += 1
                if seen_busy and quiet >= 2:
                    break
                if not seen_busy and used_btn_cache and not retried_btn and time.monotonic() - t0 >= 2.5:
                    # The click from the shallow read did not take (the toolbar still shows an enabled AcquireButton
                    # and no TIFF appeared): locate it by a full snapshot once and click again
                    if not any(
                        (k not in before_tiffs or before_tiffs[k] != v) and v[0] >= int((t_wall - 2.0) * 1e9)
                        for k, v in _list_tiffs(self.gallery_dir).items()
                    ):
                        retried_btn = True
                        self._invalidate_snap(drop_acquire_btn=True)
                        w, btn, _ = self._find_toolbar_button("AcquireButton", use_cache=False)
                        self._click_node(w, btn, allow_offscreen_rect=True)
                        quiet = 0
                        continue
                    break
                if not seen_busy and time.monotonic() - t0 >= 6.0:
                    break

        # Locate the newly written TIFF and wait for stable size (150 ms)
        found: Path | None = None
        scan_t0 = time.monotonic()
        while time.monotonic() - scan_t0 < 12.0:
            after = _list_tiffs(self.gallery_dir)
            new_paths = [
                (Path(k), mtime_ns)
                for k, (mtime_ns, sz) in after.items()
                if (k not in before_tiffs or before_tiffs[k] != (mtime_ns, sz)) and mtime_ns >= int((t_wall - 2.0) * 1e9)
            ]
            if new_paths:
                new_paths.sort(key=lambda pair: pair[1], reverse=True)
                cand = new_paths[0][0]
                sz1 = cand.stat().st_size
                time.sleep(0.15)
                sz2 = cand.stat().st_size
                if sz1 > 0 and sz1 == sz2:
                    found = cand
                    break
            time.sleep(0.2)
        if found is None:
            raise RuntimeError(f"Acquire finished but no new .tiff appeared in {self.gallery_dir}")
        meta: dict = {}
        try:
            meta = fei_tiff.read_fei_meta(found)
            self._update_stage_from_fei(meta)
        except Exception:  # noqa: BLE001
            pass
        return {
            "tiff_path": str(found),
            "seconds": round(time.monotonic() - t0, 2),
            "stage_m": list(self._pos_m),
            "fei_stage_m": list(self._last_fei_pos_m) if self._last_fei_pos_m else None,
            "meta": meta or None,
        }

    def acquire_navcam(self, *, abort_check=None, publish=None, timeout_s: float = 45.0) -> dict:
        """Capture an optical NavCam image via LiveNavCam's AcquireButton (full UIA lookup, never SEM fast cache)."""
        w, nodes, _ = self._snap_fresh(0.0)
        st0 = self._parse_state(w, nodes)
        if st0["instrument_mode"] != "Operational" or st0["operational_mode"] != "LiveNavCam":
            raise RuntimeError(
                f"cannot acquire NavCam image in {st0['instrument_mode']} / {st0['operational_mode']}"
            )
        if st0.get("drawer_open"):
            self._invalidate_snap()
            self.win.focus_window(w["hwnd"])
            self.win.send_key(VK_ESCAPE)
            time.sleep(0.2)

        w, btn, btn_nodes = self._find_toolbar_button("AcquireButton", use_cache=False)
        st_btn = ui_map.parse_snapshot(btn_nodes)
        if st_btn.get("operational_mode") != "LiveNavCam":
            raise RuntimeError(
                f"expected LiveNavCam before clicking AcquireButton, saw "
                f"{st_btn.get('instrument_mode')}/{st_btn.get('operational_mode')}"
            )

        before = _list_gallery_images(self.gallery_dir)
        t_wall = time.time()
        t0 = time.monotonic()
        self._click_node(w, btn, allow_offscreen_rect=True)

        uia = self._get_uia()
        seen_busy = False
        quiet = 0
        last_pub = 0.0
        found: Path | None = None
        idle_file_deadline = min(float(timeout_s), 15.0)

        def _scan_new() -> Path | None:
            after = _list_gallery_images(self.gallery_dir)
            new_paths = [
                (Path(k), mtime_ns)
                for k, (mtime_ns, sz) in after.items()
                if (k not in before or before[k] != (mtime_ns, sz)) and mtime_ns >= int((t_wall - 2.0) * 1e9)
            ]
            if not new_paths:
                return None
            new_paths.sort(key=lambda pair: pair[1], reverse=True)
            cand = new_paths[0][0]
            try:
                sz1 = cand.stat().st_size
                time.sleep(0.15)
                sz2 = cand.stat().st_size
            except OSError:
                return None
            return cand if (sz1 > 0 and sz1 == sz2) else None

        while time.monotonic() - t0 < timeout_s:
            time.sleep(0.15)
            p = uia.fast_busy_poll(w["hwnd"])
            if abort_check and abort_check():
                r = p.get("cancel_rect") or uia.find_cancel_rect(w["hwnd"])
                if r:
                    self.win.focus_window(w["hwnd"])
                    try:
                        self.win.click_screen(r[0] + r[2] // 2, r[1] + r[3] // 2,
                                              expected_pid=w["pid"], target_hwnd=w["hwnd"])
                    except Exception:  # noqa: BLE001
                        self.win.send_key(VK_ESCAPE)
                else:
                    self.win.focus_window(w["hwnd"])
                    self.win.send_key(VK_ESCAPE)
                raise AbortError("NavCam acquisition cancelled")
            busy_now = (p.get("busy") == "acquiring") or (not p.get("acquire_visible"))
            if busy_now:
                seen_busy = True
                quiet = 0
                now = time.monotonic()
                if publish and now - last_pub >= 1.0:
                    publish({
                        "instrument_mode": "Operational",
                        "operational_mode": "AcquireNavCamImage",
                        "busy": "acquiring",
                        "countdown": p.get("countdown"),
                    })
                    last_pub = now
                continue
            quiet += 1
            if (not seen_busy) or quiet >= 2:
                found = _scan_new()
                if found is not None:
                    break
            if seen_busy and quiet >= 2:
                break
            if not seen_busy and time.monotonic() - t0 >= idle_file_deadline:
                break

        if found is None and seen_busy:
            scan_t0 = time.monotonic()
            while time.monotonic() - scan_t0 < 10.0:
                found = _scan_new()
                if found is not None:
                    break
                time.sleep(0.2)
        if found is None:
            raise RuntimeError(f"NavCam acquire finished but no new image appeared in {self.gallery_dir}")

        meta: dict = {"device": "NavCam"}
        for src_k, dst_k in (("hfw_m", "hfw_m"), ("wd_m", "wd_m"), ("mag", "mag"), ("label", "databar_label")):
            if st_btn.get(src_k) is not None:
                meta[dst_k] = st_btn[src_k]
            elif st0.get(src_k) is not None:
                meta[dst_k] = st0[src_k]
        if found.suffix.lower() in (".tif", ".tiff"):
            try:
                fei_m = fei_tiff.read_fei_meta(found)
                if fei_m:
                    # Preserve Databar hfw_m/wd_m fallback if the NavCam TIFF lacks them; do NOT touch SEM _pos_m
                    meta = {**meta, **fei_m}
            except Exception:  # noqa: BLE001
                pass
        return {
            "image_path": str(found),
            "tiff_path": str(found),
            "seconds": round(time.monotonic() - t0, 2),
            "meta": meta or None,
        }

    def move_stage(self, x_m: float, y_m: float, *, y_aspect: float | None = None,
                   y_sign: int = ui_map.DEFAULT_Y_SIGN, settle_s: float = ui_map.DEFAULT_STEP_SETTLE_S,
                   hfw_range_um: tuple[float, float] = (3.0, 2500.0), allow_hfw_zoom: bool = True,
                   abort_check=None, publish=None, timeout_s: float = 120.0) -> dict:
        """Move the Pure's motorized stage to `(x_m, y_m)` using Win32 Arrow (50% FW) / Ctrl+Arrow (10% FW) keys."""
        t0 = time.monotonic()
        # Esc first, then the one reading (2026.12.22.8, restoring 2026.12.21.7's guard at no extra read): a Databar
        # Edit left with keyboard focus or an uncommitted string would take the Arrow keys as caret moves (the stage
        # stays, _pos_m counts the steps anyway) and could show a FW that is not the live one.
        w0 = self._window()
        self._invalidate_snap()
        self.win.focus_window(w0["hwnd"])
        self.win.send_key(VK_ESCAPE)
        time.sleep(0.1)
        st0 = self.read_state()
        if st0["instrument_mode"] != "Operational" or st0["operational_mode"] != "LiveSem":
            raise RuntimeError(f"cannot move stage in {st0['instrument_mode']} / {st0['operational_mode']}")
        orig_hfw_m = st0.get("hfw_m")
        if not orig_hfw_m or orig_hfw_m <= 0:
            raise RuntimeError("cannot move stage: live field width (FW) could not be read from the databar")
        eff_y_aspect = float(y_aspect) if y_aspect is not None else ui_map.viewport_y_aspect(st0)

        dx_um = (float(x_m) - self._pos_m[0]) * 1e6
        dy_um = (float(y_m) - self._pos_m[1]) * 1e6
        if math.hypot(dx_um, dy_um) < 0.5:
            return {
                "mode": "FeiImage" if self._has_fei_anchor else "KeySteps",
                "x_m": self._pos_m[0],
                "y_m": self._pos_m[1],
                "steps_sent": 0,
                "hfw_changed": False,
                "y_aspect": round(eff_y_aspect, 6),
                "seconds": 0.0,
            }

        if st0.get("drawer_open"):           # one Esc closes OperationalSettings; a second clears an Edit under it
            self._invalidate_snap()
            self.win.focus_window(w0["hwnd"])
            self.win.send_key(VK_ESCAPE)
            time.sleep(0.1)

        eff_hfw_range = (float(hfw_range_um[0]), float(hfw_range_um[1]))
        wd_now = st0.get("wd_m")
        ceil = getattr(self, "_wd_hfw_ceiling", None)
        if (
            ceil is not None
            and wd_now is not None
            and abs(float(wd_now) - ceil[0]) < 1.5e-4
        ):
            eff_hfw_range = (eff_hfw_range[0], min(eff_hfw_range[1], ceil[1] * 1e6))

        passes = ui_map.plan_move_passes(
            dx_um, dy_um, orig_hfw_m * 1e6,
            y_aspect=eff_y_aspect, y_sign=y_sign,
            hfw_range_um=eff_hfw_range, allow_hfw_zoom=allow_hfw_zoom,
        )
        steps_sent = 0
        hfw_changed = False
        cur_hfw_m = float(orig_hfw_m)
        last_pub = 0.0
        try:
            for p in passes:
                if abort_check and abort_check():
                    raise AbortError("stage move cancelled")
                if time.monotonic() - t0 > timeout_s:
                    raise RuntimeError(f"stage move timed out after {timeout_s:.0f} s")
                if p["hfw_um"] is not None:
                    st_fw = self.set_hfw(p["hfw_um"] * 1e-6)
                    cur_hfw_m = float(st_fw.get("hfw_m") or cur_hfw_m)
                    if abs(cur_hfw_m - orig_hfw_m) / max(orig_hfw_m, 1e-9) >= 0.005:
                        hfw_changed = True
                # Re-plan exact steps at the actual live databar FW (immune to WD-clamped HFW limits)
                rem_dx = (float(x_m) - self._pos_m[0]) * 1e6
                rem_dy = (float(y_m) - self._pos_m[1]) * 1e6
                steps, _ = ui_map._plan_at_hfw(rem_dx, rem_dy, cur_hfw_m * 1e6, y_aspect=eff_y_aspect, y_sign=y_sign)
                if not steps:
                    continue
                w = self._window()
                self._invalidate_snap()
                self.win.focus_window(w["hwnd"])
                self.win.send_key(VK_ESCAPE)        # before every pass (2026.12.22.8): no Edit takes the Arrows
                time.sleep(0.05)
                n_steps = len(steps)
                for idx_s, (direction, ctrl) in enumerate(steps):
                    if abort_check and abort_check():
                        raise AbortError("stage move cancelled")
                    if time.monotonic() - t0 > timeout_s:
                        raise RuntimeError(f"stage move timed out after {timeout_s:.0f} s")
                    vk = _ARROW_VK[direction]
                    if ctrl:
                        self.win.send_ctrl_key(vk, extended=True)
                    else:
                        self.win.send_key(vk, extended=True)
                    sdx, sdy = ui_map.step_delta_m(direction, ctrl, cur_hfw_m, y_aspect=eff_y_aspect, y_sign=y_sign)
                    self._pos_m[0] = round(self._pos_m[0] + sdx, 9)
                    self._pos_m[1] = round(self._pos_m[1] + sdy, 9)
                    steps_sent += 1
                    now_p = time.monotonic()
                    if publish and (idx_s == 0 or idx_s == n_steps - 1 or (now_p - last_pub) >= 0.5):
                        publish({
                            "instrument_mode": "Operational",
                            "operational_mode": "LiveSem",
                            "sem_mode": "Imaging",
                            "busy": "moving",
                            "stage_m": list(self._pos_m),
                        })
                        last_pub = now_p
                    if settle_s > 0:
                        step_um = math.hypot(sdx, sdy) * 1e6
                        # Coarse 50%-field Arrow moves travel 5x farther than 10% Ctrl+Arrow steps; waiting
                        # ~0.9+ s after coarse Arrow prevents Phenom UI from swallowing the next Ctrl+Arrow keystroke.
                        wait_step = (
                            (max(settle_s * 1.8, 0.90) + min(0.8, step_um / 2000.0))
                            if not ctrl
                            else max(settle_s, 0.55)
                        )
                        time.sleep(wait_step)
        finally:
            if hfw_changed:
                try:
                    st_r = self.set_hfw(orig_hfw_m)
                    got_r = st_r.get("hfw_m")
                    if got_r and abs(got_r - orig_hfw_m) / max(orig_hfw_m, 1e-9) > 0.15:
                        time.sleep(0.5)
                        self.set_hfw(orig_hfw_m)
                except Exception:  # noqa: BLE001
                    pass
        if isinstance(getattr(self, "_last_state", None), dict):
            self._last_state["stage_m"] = list(self._pos_m)
        return {
            "mode": "FeiImage" if self._has_fei_anchor else "KeySteps",
            "x_m": self._pos_m[0],
            "y_m": self._pos_m[1],
            "steps_sent": steps_sent,
            "hfw_changed": hfw_changed,
            "y_aspect": round(eff_y_aspect, 6),
            "seconds": round(time.monotonic() - t0, 2),
        }

    def select_sem(self, *, abort_check=None, publish=None, timeout_s: float = 100.0) -> dict:
        w, nodes, _ = self._snap_fresh(0.0)
        st = ui_map.parse_snapshot(nodes)
        if st["operational_mode"] == "LiveSem":
            return st
        self._reset_stage()
        self._invalidate_snap(drop_acquire_btn=True)
        w, btn, _ = self._find_toolbar_button("MoveToSemButton")
        self._click_node(w, btn, allow_offscreen_rect=True)
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout_s:
            if abort_check and abort_check():
                raise AbortError("select SEM cancelled")
            time.sleep(1.0)
            st = self.read_state()
            if publish:
                # Phenom UI briefly tears down LiveToolbar to (EjectButton, SettingsButton) with no Databar for
                # ~0.5-1.5 s both entering and exiting 'Moving to SEM' (BRKRSPC-SEM2 2026-12-23 run_20261223_005734_68cab3):
                # keep publishing Operational / SelectingSem + busy until LiveSem is ready so the watchdog never false-trips.
                im, om, busy = st["instrument_mode"], st["operational_mode"], st.get("busy")
                if im != "Operational" or om != "LiveSem":
                    im = "Operational"
                    om = om if om in ("SelectingSem", "LiveSem", "LiveNavCam") else "SelectingSem"
                    busy = busy or "moving_to_sem"
                publish({"instrument_mode": im, "operational_mode": om, "busy": busy})
            if st["operational_mode"] == "LiveSem" and not st.get("busy"):
                # Wait briefly for LiveSem databar controls (kV/FW) to populate after NavCam->SEM load transition
                t_ready = time.monotonic()
                while (st.get("hfw_m") is None or st.get("kv") is None) and time.monotonic() - t_ready < 8.0:
                    if abort_check and abort_check():
                        raise AbortError("select SEM cancelled")
                    if publish:
                        publish({"instrument_mode": "Operational", "operational_mode": "LiveSem", "busy": "moving_to_sem"})
                    time.sleep(0.5)
                    st = self.read_state()
                time.sleep(1.0)
                return self.read_state()
        raise RuntimeError(f"timed out waiting {timeout_s:.0f} s for MoveToSem to reach LiveSem")

    def activate(self, *, abort_check=None, publish=None, timeout_s: float = 240.0) -> dict:
        """Wake the Pure from full Standby -> LiveNavCam via the top-left button (verified 2026-12-22 on BRKRSPC-SEM2).

        Safety guard: refuses to click unless the UI is strictly in StandbyOrUnloaded AND hovering the top-left
        EjectButton produces Qt Quick's `ToolTip 'Start imaging'` (so an unloaded/door-open state is never clicked
        blindly, and LiveSem/LiveNavCam EjectButton is never clicked).
        """
        w, nodes, _ = self._snap_fresh(0.0)
        st = ui_map.parse_snapshot(nodes)
        if st["instrument_mode"] == "Operational":
            return st
        if st["instrument_mode"] != "StandbyOrUnloaded":
            raise RuntimeError(f"cannot wake Pure from {st['instrument_mode']} / {st['operational_mode']}")

        # Clear any open Settings popup before verifying the top-left button
        self.win.focus_window(w["hwnd"])
        self.win.send_key(VK_ESCAPE)
        time.sleep(0.15)
        w, nodes, _ = self._snap_fresh(0.0)
        st = ui_map.parse_snapshot(nodes)
        if st["instrument_mode"] == "Operational":
            return st
        if st["instrument_mode"] != "StandbyOrUnloaded" or ui_map.find_button(nodes, "SemEjectButton") is not None:
            raise RuntimeError(f"cannot wake Pure from {st['instrument_mode']} / {st['operational_mode']}")
        btn = ui_map.find_button(nodes, "EjectButton", visible_only=True) or ui_map.find_button(nodes, "EjectButton")
        if btn is None or not btn.get("rect"):
            raise RuntimeError("top-left Start imaging / EjectButton not found in Phenom UI")

        tip = self._hover_tooltip(w, btn, wait_s=2.5)
        if not ui_map.is_wake_tooltip(tip):
            raise RuntimeError(
                f"cannot wake Pure: hovering top-left button did not show 'Start imaging' or 'Move to NavCam' "
                f"(saw {tip!r}); check at the PC that a sample holder is loaded and the door is closed"
            )

        self._reset_stage()
        self._invalidate_snap(drop_acquire_btn=True)
        self._click_node(w, btn, allow_offscreen_rect=True)

        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout_s:
            if abort_check and abort_check():
                raise AbortError("wake cancelled")
            time.sleep(1.0)
            st = self.read_state()
            if publish:
                publish({
                    "instrument_mode": st["instrument_mode"],
                    "operational_mode": st["operational_mode"],
                    "busy": st.get("busy") or "waking",
                })
            if (
                st["instrument_mode"] == "Operational"
                and st["operational_mode"] in ("LiveNavCam", "LiveSem")
                and not st.get("busy")
            ):
                time.sleep(0.5)
                return self.read_state()
        raise RuntimeError(f"timed out waiting {timeout_s:.0f} s for Pure to wake from Standby")

    def select_navcam(self, *, abort_check=None, publish=None, timeout_s: float = 100.0) -> dict:
        """Switch LiveSem -> LiveNavCam by right-clicking SemEjectButton and clicking 'Move to NavCam'
        (verified 2026-12-22 on BRKRSPC-SEM2: left-clicking SemEjectButton unloads; right-clicking opens the
        'Move to NavCam' popup menu directly to its right). Never left-clicks SemEjectButton and never clicks blindly."""
        w, nodes, _ = self._snap_fresh(0.0)
        st = ui_map.parse_snapshot(nodes)
        if st["operational_mode"] == "LiveNavCam":
            return st
        if st["operational_mode"] != "LiveSem":
            raise RuntimeError(f"cannot switch to NavCam from {st['instrument_mode']} / {st['operational_mode']}")
        if st.get("drawer_open"):
            self._invalidate_snap()
            self.win.focus_window(w["hwnd"])
            self.win.send_key(VK_ESCAPE)
            time.sleep(0.2)

        target = None
        saved_prev = None
        try:
            for attempt in range(2):
                w, btn, _ = self._find_toolbar_button("SemEjectButton")
                eject_rect = list(btn["rect"])
                rc = self._click_node(w, btn, allow_offscreen_rect=True, button="right", restore_cursor=False)
                if saved_prev is None and isinstance(rc, dict):
                    saved_prev = rc.get("prev_cursor")
                t_menu = time.monotonic()
                while time.monotonic() - t_menu < 2.0:
                    time.sleep(0.15)
                    menu_nodes, _ = self._get_uia().snapshot(w["hwnd"])
                    target = ui_map.find_navcam_menu_target(menu_nodes, eject_rect)
                    if target is not None:
                        break
                if target is not None:
                    break
                # Immediately after NavCam -> SEM (within ~0.5 s), Phenom UI can take a moment to enable the
                # right-click menu on SemEjectButton (BRKRSPC-SEM2 2026-12-23 run_20261223_150223_cc6b96): retry once.
                self.win.focus_window(w["hwnd"])
                self.win.send_key(VK_ESCAPE)
                if attempt == 0:
                    time.sleep(1.5)
            if target is None:
                raise RuntimeError(
                    "right-clicking SemEjectButton did not open the 'Move to NavCam' menu; refusing to click blindly"
                )
            tx, ty, _src = target
            self._reset_stage()
            self._invalidate_snap(drop_acquire_btn=True)
            self.win.focus_window(w["hwnd"])
            self.win.click_screen(tx, ty, expected_pid=w["pid"], target_hwnd=w["hwnd"])
        finally:
            if saved_prev is not None and hasattr(self.win, "user32"):
                try:
                    self.win.user32.SetCursorPos(int(saved_prev[0]), int(saved_prev[1]))
                except Exception:  # noqa: BLE001
                    pass

        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout_s:
            if abort_check and abort_check():
                raise AbortError("select NavCam cancelled")
            time.sleep(1.0)
            st = self.read_state()
            if publish:
                # Same ~0.5-1.5 s LiveToolbar teardown gap both entering and exiting 'Moving to NavCam'
                # (BRKRSPC-SEM2 2026-12-23 run_20261223_005918_9db67d at 01:00:56): keep Operational / SelectingNavCam.
                im, om, busy = st["instrument_mode"], st["operational_mode"], st.get("busy")
                if im != "Operational" or om != "LiveNavCam":
                    im = "Operational"
                    om = om if om in ("SelectingNavCam", "LiveNavCam", "LiveSem") else "SelectingNavCam"
                    busy = busy or "moving_to_navcam"
                publish({"instrument_mode": im, "operational_mode": om, "busy": busy})
            if st["operational_mode"] == "LiveNavCam" and not st.get("busy"):
                time.sleep(0.5)
                return self.read_state()
        raise RuntimeError(f"timed out waiting {timeout_s:.0f} s for Move to NavCam to reach LiveNavCam")

    def standby(self, *, abort_check=None, publish=None, timeout_s: float = 90.0) -> dict:
        """Put the Pure into Standby via SettingsButton -> Phenom -> Status -> Button 'Standby'
        (verified UIA layout from BRKRSPC-SEM2 2026-12-22 23:43 standby_settings.json)."""
        w, nodes, _ = self._snap_fresh(0.0)
        st = ui_map.parse_snapshot(nodes)
        if st["instrument_mode"] == "StandbyOrUnloaded":
            return st
        if st.get("drawer_open"):
            self._invalidate_snap()
            self.win.focus_window(w["hwnd"])
            self.win.send_key(VK_ESCAPE)
            time.sleep(0.2)

        w, sbtn, _ = self._find_toolbar_button("SettingsButton")
        self._click_node(w, sbtn, allow_offscreen_rect=True)

        # Wait for Settings popup to open and expose Button 'Standby' (or navigate to Phenom -> Status tab)
        stby_btn = None
        set_nodes: list[dict] = []
        t_open = time.monotonic()
        while time.monotonic() - t_open < 3.0:
            time.sleep(0.2)
            set_nodes, _ = self._get_uia().snapshot(w["hwnd"])
            stby_btn = ui_map.find_named_button(set_nodes, "Standby")
            if stby_btn is not None:
                break
            if ui_map.find_named_button(set_nodes, "Close") is not None:
                break

        if stby_btn is None:
            for tab_name in ("Phenom", "Status"):
                tab = ui_map.find_named_text(set_nodes, tab_name)
                if tab is not None:
                    self._click_node(w, tab, allow_offscreen_rect=False)
                    time.sleep(0.25)
                    set_nodes, _ = self._get_uia().snapshot(w["hwnd"])
                    stby_btn = ui_map.find_named_button(set_nodes, "Standby")
                    if stby_btn is not None:
                        break

        if stby_btn is None:
            close_btn = ui_map.find_named_button(set_nodes, "Close")
            if close_btn is not None:
                self._click_node(w, close_btn, allow_offscreen_rect=False)
            else:
                self.win.focus_window(w["hwnd"])
                self.win.send_key(VK_ESCAPE)
            raise RuntimeError("Standby button not found in Phenom UI Settings -> Status")

        self._reset_stage()
        self._invalidate_snap(drop_acquire_btn=True)
        self._click_node(w, stby_btn, allow_offscreen_rect=False)

        # Handle an optional Yes/OK/Confirm popup if Phenom UI prompts before entering Standby
        time.sleep(0.6)
        post_nodes, _ = self._get_uia().snapshot(w["hwnd"])
        confirm_btn = ui_map.find_named_button(post_nodes, ("Yes", "OK", "Confirm"))
        if confirm_btn is not None:
            self._click_node(w, confirm_btn, allow_offscreen_rect=False)

        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout_s:
            if abort_check and abort_check():
                raise AbortError("standby cancelled")
            time.sleep(1.0)
            w_now, cur_nodes, _ = self._snap_fresh(0.0)
            st = self._parse_state(w_now, cur_nodes)
            if st["instrument_mode"] == "StandbyOrUnloaded":
                # Dismiss Settings popup if still open so the Standby screen is left clean
                close_btn = ui_map.find_named_button(cur_nodes, "Close")
                if close_btn is not None:
                    try:
                        self._click_node(w_now, close_btn, allow_offscreen_rect=False)
                        time.sleep(0.25)
                    except Exception:  # noqa: BLE001
                        pass
                return self.read_state()
            if publish:
                publish({
                    "instrument_mode": "Operational",
                    "operational_mode": st.get("operational_mode") or "Unavailable",
                    "busy": "going_standby",
                })
        raise RuntimeError(f"timed out waiting {timeout_s:.0f} s for Pure to enter Standby")
