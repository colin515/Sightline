"""Reliable Windows input driver using Win32 SendInput and UIA Background patterns."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
from collections.abc import Callable
from ctypes import wintypes

from sightline.models import Rect, UIElement
from sightline.win32.dpi import ensure_dpi_aware, get_virtual_screen_rect, normalize_to_sendinput_abs

# Tag placed in dwExtraInfo so our own hotkey/input listeners can recognize synthetic events.
SIGHTLINE_INPUT_TAG = 0x5164711E

# Win32 SendInput constants
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x01000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

WHEEL_DELTA = 120

# Canonical virtual key codes (layout-independent special keys + letters/digits)
VK_MAP: dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "menu": 0x12,
    "pause": 0x13,
    "capslock": 0x14,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pgup": 0x21,
    "pagedown": 0x22,
    "pgdn": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "printscreen": 0x2C,
    "insert": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "win": 0x5B,
    "lwin": 0x5B,
    "super": 0x5B,
    "cmd": 0x5B,
    "rwin": 0x5C,
    "apps": 0x5D,
    "volume_mute": 0xAD,
    "volume_down": 0xAE,
    "volume_up": 0xAF,
    "media_next": 0xB0,
    "media_prev": 0xB1,
    "media_stop": 0xB2,
    "media_play_pause": 0xB3,
    "plus": 0xBB,
    "equal": 0xBB,
    "=": 0xBB,
    "+": 0xBB,
    "minus": 0xBD,
    "-": 0xBD,
    "comma": 0xBC,
    ",": 0xBC,
    "period": 0xBE,
    ".": 0xBE,
    "slash": 0xBF,
    "/": 0xBF,
    "semicolon": 0xBA,
    ";": 0xBA,
    "bracketleft": 0xDB,
    "[": 0xDB,
    "bracketright": 0xDD,
    "]": 0xDD,
}

for _i in range(1, 25):
    VK_MAP[f"f{_i}"] = 0x6F + _i
for _ch in "abcdefghijklmnopqrstuvwxyz":
    VK_MAP[_ch] = ord(_ch.upper())
for _d in "0123456789":
    VK_MAP[_d] = ord(_d)

EXTENDED_VKS = {
    0x21,
    0x22,
    0x23,
    0x24,
    0x25,
    0x26,
    0x27,
    0x28,
    0x2D,
    0x2E,
    0x5B,
    0x5C,
    0x5D,
}

COMMON_WIN_APPS: dict[str, str] = {
    "notepad": "notepad.exe",
    "editor": "notepad.exe",
    "calculator": "calc.exe",
    "calc": "calc.exe",
    "rechner": "calc.exe",
    "taschenrechner": "calc.exe",
    "explorer": "explorer.exe",
    "file explorer": "explorer.exe",
    "datei-explorer": "explorer.exe",
    "datei explorer": "explorer.exe",
    "terminal": "wt.exe",
    "windows terminal": "wt.exe",
    "cmd": "cmd.exe",
    "command prompt": "cmd.exe",
    "eingabeaufforderung": "cmd.exe",
    "powershell": "powershell.exe",
    "paint": "mspaint.exe",
    "snipping tool": "SnippingTool.exe",
    "task manager": "taskmgr.exe",
    "task-manager": "taskmgr.exe",
    "settings": "ms-settings:",
    "einstellungen": "ms-settings:",
    "chrome": "chrome.exe",
    "google chrome": "chrome.exe",
    "edge": "msedge.exe",
    "microsoft edge": "msedge.exe",
    "firefox": "firefox.exe",
    "brave": "brave.exe",
    "vscode": "code",
    "vs code": "code",
    "visual studio code": "code",
    "spotify": "spotify.exe",
    "discord": "discord.exe",
    "outlook": "outlook.exe",
    "word": "winword.exe",
    "excel": "excel.exe",
}

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_uint16),
        ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_uint32),
        ("wParamL", ctypes.c_uint16),
        ("wParamH", ctypes.c_uint16),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("union", _INPUT_UNION)]


def resolve_vk(key: str) -> int:
    """Resolve a canonical key name (case-insensitive) to a Win32 virtual key code."""
    norm = key.strip().lower()
    if norm in VK_MAP:
        return VK_MAP[norm]
    if sys.platform == "win32" and len(norm) == 1:
        user32 = ctypes.windll.user32
        user32.GetKeyboardLayout.argtypes = [wintypes.DWORD]
        user32.GetKeyboardLayout.restype = ctypes.c_void_p
        user32.VkKeyScanExW.argtypes = [ctypes.c_wchar, ctypes.c_void_p]
        user32.VkKeyScanExW.restype = ctypes.c_short
        hkl = user32.GetKeyboardLayout(0)
        vk_and_shift = int(user32.VkKeyScanExW(ctypes.c_wchar(norm), hkl))
        if vk_and_shift != -1:
            return int(vk_and_shift & 0xFF)
    raise ValueError(f"Unknown key name: {key!r}")


class Win32InputDriver:
    """Production Windows input driver built on Win32 SendInput and UIA native patterns.

    Improvements over Freefall:
    - Calibrated 45 ms double-click interval (reliable across Explorer, Chrome, Electron).
    - Exact notch scrolling (`amount * WHEEL_DELTA`, zero 3x overscroll bug).
    - Fast cancellable Unicode typing with automatic 64-bit-safe clipboard paste
      (with save/restore) for long strings >= 80 characters.
    - Layout-aware VK resolution + physical modifier-release guard after PTT.
    - UIPI (elevated Admin window) partial-SendInput detection.
    - Background UIA InvokePattern/TogglePattern/ValuePattern without moving the cursor.
    """

    def __init__(
        self,
        double_click_gap_s: float = 0.045,
        char_delay_s: float = 0.006,
        clipboard_threshold: int = 80,
        virtual_rect: Rect | None = None,
        enable_native: bool | None = None,
    ) -> None:
        self.double_click_gap_s = max(0.0, double_click_gap_s)
        self.char_delay_s = char_delay_s
        self.clipboard_threshold = clipboard_threshold
        self._virtual_rect_override = virtual_rect
        self._native_enabled = (sys.platform == "win32") if enable_native is None else enable_native
        self.last_uipi_blocked: bool = False
        if self._native_enabled and sys.platform == "win32":
            ensure_dpi_aware()

    def _virtual_rect(self) -> Rect:
        if self._virtual_rect_override is not None:
            return self._virtual_rect_override
        return get_virtual_screen_rect()

    def _send_inputs(self, items: list[INPUT]) -> int:
        if not self._native_enabled or not items:
            return len(items)
        if sys.platform != "win32":
            return len(items)
        arr = (INPUT * len(items))(*items)
        user32 = ctypes.windll.user32
        user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        user32.SendInput.restype = wintypes.UINT
        sent = int(user32.SendInput(len(items), arr, ctypes.sizeof(INPUT)))
        if sent < len(items):
            self.last_uipi_blocked = True
        else:
            self.last_uipi_blocked = False
        return sent

    def _make_mouse_event(self, dx: int, dy: int, flags: int, mouse_data: int = 0) -> INPUT:
        inp = INPUT()
        inp.type = INPUT_MOUSE
        inp.union.mi = MOUSEINPUT(
            dx=dx,
            dy=dy,
            mouseData=mouse_data & 0xFFFFFFFF,
            dwFlags=flags,
            time=0,
            dwExtraInfo=SIGHTLINE_INPUT_TAG,
        )
        return inp

    def _make_key_event(self, vk: int = 0, scan: int = 0, flags: int = 0) -> INPUT:
        inp = INPUT()
        inp.type = INPUT_KEYBOARD
        inp.union.ki = KEYBDINPUT(
            wVk=vk,
            wScan=scan,
            dwFlags=flags,
            time=0,
            dwExtraInfo=SIGHTLINE_INPUT_TAG,
        )
        return inp

    def _wait_for_modifiers_released(self, max_wait_s: float = 0.18) -> None:
        """Wait briefly if Ctrl/Alt/Shift is still physically held (e.g., right after Ctrl+Space PTT).

        Prevents an instant `scroll down` from triggering Ctrl+Wheel zoom, or `double_click` / `type`
        from firing Ctrl+Click / Ctrl+A.
        """
        if not self._native_enabled or sys.platform != "win32":
            return
        user32 = ctypes.windll.user32
        user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        user32.GetAsyncKeyState.restype = ctypes.c_short
        mod_vks = (0x11, 0x12, 0x10, 0x5B, 0x5C)  # VK_CONTROL, VK_MENU, VK_SHIFT, VK_LWIN, VK_RWIN
        deadline = time.monotonic() + max_wait_s
        while time.monotonic() < deadline:
            if not any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in mod_vks):
                return
            time.sleep(0.015)

    def move_cursor(self, x: int, y: int) -> None:
        """Move the cursor to exact physical virtual-desktop coordinates."""
        if not self._native_enabled:
            return
        nx, ny = normalize_to_sendinput_abs(x, y, self._virtual_rect())
        ev = self._make_mouse_event(
            nx,
            ny,
            MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
        )
        self._send_inputs([ev])

    def click(self, x: int, y: int, button: str = "left") -> None:
        """Move to (x, y) and perform a crisp single mouse click."""
        if not self._native_enabled:
            return
        self._wait_for_modifiers_released(max_wait_s=0.12)
        btn = button.lower()
        down_flag, up_flag = {
            "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
            "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
            "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
        }.get(btn, (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP))

        nx, ny = normalize_to_sendinput_abs(x, y, self._virtual_rect())
        move_flags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
        self._send_inputs([self._make_mouse_event(nx, ny, move_flags)])
        time.sleep(0.012)
        self._send_inputs(
            [
                self._make_mouse_event(0, 0, down_flag),
                self._make_mouse_event(0, 0, up_flag),
            ]
        )

    def double_click(self, x: int, y: int) -> None:
        """Perform a calibrated Windows double-click with reliable inter-click gap."""
        if not self._native_enabled:
            return
        self._wait_for_modifiers_released(max_wait_s=0.12)
        nx, ny = normalize_to_sendinput_abs(x, y, self._virtual_rect())
        move_flags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
        self._send_inputs([self._make_mouse_event(nx, ny, move_flags)])
        time.sleep(0.012)
        self._send_inputs(
            [
                self._make_mouse_event(0, 0, MOUSEEVENTF_LEFTDOWN),
                self._make_mouse_event(0, 0, MOUSEEVENTF_LEFTUP),
            ]
        )
        gap = self.double_click_gap_s
        if sys.platform == "win32":
            get_interval = ctypes.windll.user32.GetDoubleClickTime
            get_interval.argtypes = []
            get_interval.restype = wintypes.UINT
            gap = min(gap, get_interval() / 2000)
        time.sleep(gap)
        self._send_inputs(
            [
                self._make_mouse_event(0, 0, MOUSEEVENTF_LEFTDOWN),
                self._make_mouse_event(0, 0, MOUSEEVENTF_LEFTUP),
            ]
        )

    def _clipboard_paste(self, text: str) -> bool:
        """Temporarily save clipboard text, paste via Ctrl+V, and restore previous clipboard.

        Explicitly configures 64-bit ctypes signatures (`c_void_p`/`c_size_t`) on Win32 Global*
        and Clipboard APIs so HGLOBAL handles and locked pointers are never truncated on x64 Windows.
        """
        if not self._native_enabled or sys.platform != "win32":
            return False
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        CF_UNICODETEXT = 13
        GMEM_MOVEABLE = 0x0002

        user32.OpenClipboard.argtypes = [wintypes.HWND]
        user32.OpenClipboard.restype = wintypes.BOOL
        user32.CloseClipboard.argtypes = []
        user32.CloseClipboard.restype = wintypes.BOOL
        user32.EmptyClipboard.argtypes = []
        user32.EmptyClipboard.restype = wintypes.BOOL
        user32.GetClipboardData.argtypes = [wintypes.UINT]
        user32.GetClipboardData.restype = ctypes.c_void_p
        user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
        user32.SetClipboardData.restype = ctypes.c_void_p

        kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalUnlock.restype = wintypes.BOOL
        kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
        kernel32.GlobalFree.restype = ctypes.c_void_p

        def _open_clipboard_retry(attempts: int = 4, delay_s: float = 0.015) -> bool:
            for attempt in range(attempts):
                if user32.OpenClipboard(0):
                    return True
                if attempt + 1 < attempts:
                    time.sleep(delay_s)
            return False

        def _get_clip() -> str | None:
            if not _open_clipboard_retry():
                return None
            try:
                handle = user32.GetClipboardData(CF_UNICODETEXT)
                if not handle:
                    return None
                ptr = kernel32.GlobalLock(handle)
                if not ptr:
                    return None
                try:
                    return ctypes.wstring_at(ptr)
                finally:
                    kernel32.GlobalUnlock(handle)
            finally:
                user32.CloseClipboard()

        def _set_clip(value: str) -> bool:
            if not _open_clipboard_retry():
                return False
            try:
                user32.EmptyClipboard()
                encoded = (value + "\x00").encode("utf-16-le")
                hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
                if not hmem:
                    return False
                ptr = kernel32.GlobalLock(hmem)
                if not ptr:
                    kernel32.GlobalFree(hmem)
                    return False
                ctypes.memmove(ptr, encoded, len(encoded))
                kernel32.GlobalUnlock(hmem)
                if not user32.SetClipboardData(CF_UNICODETEXT, hmem):
                    kernel32.GlobalFree(hmem)
                    return False
                return True
            finally:
                user32.CloseClipboard()

        previous = _get_clip()
        if not _set_clip(text):
            return False
        time.sleep(0.015)
        self.hotkey(["ctrl", "v"])
        time.sleep(0.06)
        if previous is not None:
            _set_clip(previous)
        return True

    def type_text(
        self,
        text: str,
        submit: bool = False,
        cancel_check: Callable[[], bool] | None = None,
    ) -> None:
        """Type full Unicode text cleanly, supporting German/accented/UTF-16 characters and submit."""
        if not self._native_enabled:
            return
        self._wait_for_modifiers_released(max_wait_s=0.12)

        if (
            len(text) >= self.clipboard_threshold
            and "\n" not in text
            and not (cancel_check and cancel_check())
            and self._clipboard_paste(text)
        ):
            if submit and not (cancel_check and cancel_check()):
                time.sleep(0.025)
                if not (cancel_check and cancel_check()):
                    self.hotkey(["enter"])
            return

        # Character-by-character UTF-16 SendInput with kill-switch polling
        for ch in text:
            if cancel_check and cancel_check():
                return
            if ch == "\r":
                continue
            if ch == "\n":
                self.hotkey(["enter"])
                time.sleep(0.015)
                continue
            if ch == "\t":
                self.hotkey(["tab"])
                time.sleep(0.015)
                continue
            utf16 = ch.encode("utf-16-le")
            units = [int.from_bytes(utf16[i : i + 2], "little") for i in range(0, len(utf16), 2)]
            events: list[INPUT] = []
            for unit in units:
                events.append(self._make_key_event(vk=0, scan=unit, flags=KEYEVENTF_UNICODE))
                events.append(
                    self._make_key_event(
                        vk=0, scan=unit, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP
                    )
                )
            if self._send_inputs(events) != len(events):
                self.last_uipi_blocked = True
                return
            if self.char_delay_s > 0:
                time.sleep(self.char_delay_s)

        if submit and not (cancel_check and cancel_check()):
            time.sleep(0.025)
            if not (cancel_check and cancel_check()):
                self.hotkey(["enter"])

    def hotkey(self, keys: list[str]) -> None:
        """Press a key chord (e.g., ['ctrl', 'shift', 't']) and release in reverse order."""
        if not self._native_enabled or not keys:
            return
        self._wait_for_modifiers_released(max_wait_s=0.10)
        vks = [resolve_vk(k) for k in keys]
        down_events: list[INPUT] = []
        up_events: list[INPUT] = []
        for vk in vks:
            ext = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0
            down_events.append(self._make_key_event(vk=vk, flags=ext))
        for vk in reversed(vks):
            ext = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0
            up_events.append(self._make_key_event(vk=vk, flags=ext | KEYEVENTF_KEYUP))
        self._send_inputs(down_events)
        time.sleep(0.02)
        self._send_inputs(up_events)

    def scroll(self, direction: str, amount: int) -> None:
        """Scroll accurately by `amount` wheel notches in the requested direction."""
        if not self._native_enabled:
            return
        self._wait_for_modifiers_released(max_wait_s=0.22)
        notches = max(1, min(30, int(amount)))
        d = direction.lower()
        if d == "up":
            flag, delta = MOUSEEVENTF_WHEEL, notches * WHEEL_DELTA
        elif d == "down":
            flag, delta = MOUSEEVENTF_WHEEL, -notches * WHEEL_DELTA
        elif d == "right":
            flag, delta = MOUSEEVENTF_HWHEEL, notches * WHEEL_DELTA
        elif d == "left":
            flag, delta = MOUSEEVENTF_HWHEEL, -notches * WHEEL_DELTA
        else:
            raise ValueError(f"Unsupported scroll direction: {direction!r}")
        self._send_inputs([self._make_mouse_event(0, 0, flag, mouse_data=delta)])

    def focus_window(self, query: str) -> bool:
        """Bring an open window matching `query` to the foreground, or launch known app."""
        if not self._native_enabled or sys.platform != "win32":
            return False
        needle = query.strip().lower()
        if not needle:
            return False

        user32 = ctypes.windll.user32
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.IsIconic.restype = wintypes.BOOL
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL

        target_exe = COMMON_WIN_APPS.get(needle, "").lower()
        if not target_exe.endswith(".exe"):
            target_exe = f"{needle}.exe" if needle.isalnum() else ""

        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        kernel32 = ctypes.windll.kernel32
        open_proc = kernel32.OpenProcess
        open_proc.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        open_proc.restype = wintypes.HANDLE
        query_name = kernel32.QueryFullProcessImageNameW
        query_name.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        query_name.restype = wintypes.BOOL
        close_handle = kernel32.CloseHandle
        close_handle.argtypes = [wintypes.HANDLE]
        close_handle.restype = wintypes.BOOL

        def _exe_for_hwnd(hwnd: int) -> str:
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if not pid.value:
                return ""
            hproc = open_proc(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not hproc:
                return ""
            try:
                pbuf = ctypes.create_unicode_buffer(512)
                psize = wintypes.DWORD(512)
                if query_name(hproc, 0, pbuf, ctypes.byref(psize)):
                    return pbuf.value.rsplit("\\", 1)[-1].lower()
            except Exception:
                return ""
            finally:
                close_handle(hproc)
            return ""

        matched_hwnd: list[int] = []
        proc_matched_hwnd: list[int] = []

        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _enum_cb(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.lower()
            if title == "sightline overlay":
                return True
            if needle in title:
                matched_hwnd.append(hwnd)
                return False
            if target_exe and not proc_matched_hwnd and _exe_for_hwnd(hwnd) == target_exe:
                proc_matched_hwnd.append(hwnd)
            return True

        cb = WNDENUMPROC(_enum_cb)
        user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
        user32.EnumWindows.restype = wintypes.BOOL
        user32.EnumWindows(cb, 0)
        chosen = matched_hwnd[0] if matched_hwnd else (proc_matched_hwnd[0] if proc_matched_hwnd else None)
        if chosen is not None:
            hwnd = chosen
            SW_RESTORE = 9
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, SW_RESTORE)
            if not user32.SetForegroundWindow(hwnd):
                # Brief synthetic Alt tap satisfies Windows' foreground lock rule cleanly
                self._send_inputs(
                    [
                        self._make_key_event(vk=0x12, flags=0),
                        self._make_key_event(vk=0x12, flags=KEYEVENTF_KEYUP),
                    ]
                )
                user32.SetForegroundWindow(hwnd)
            return True

        # Fallback: launch well-known safe Windows app (os.startfile resolves App Paths & URI schemes cleanly)
        if needle in COMMON_WIN_APPS:
            target = COMMON_WIN_APPS[needle]
            try:
                startfile = getattr(os, "startfile", None)
                if callable(startfile):
                    startfile(target)
                    return True
            except OSError:
                pass
            try:
                if target.endswith(":"):
                    subprocess.Popen(
                        ["cmd", "/c", "start", "", target],
                        shell=False,
                        creationflags=0x08000000,  # CREATE_NO_WINDOW
                    )
                else:
                    subprocess.Popen(
                        [target],
                        shell=False,
                        creationflags=0x08000000 if sys.platform == "win32" else 0,
                    )
                return True
            except OSError:
                return False
        return False

    def background_invoke(self, element: UIElement) -> bool:
        """Invoke a UIA element without hijacking the physical mouse cursor."""
        if not self._native_enabled or sys.platform != "win32":
            return False
        try:
            import uiautomation as auto  # type: ignore[import-untyped]

            with auto.UIAutomationInitializerInThread():
                ctrl = auto.ControlFromPoint(element.rect.center_x, element.rect.center_y)
                if ctrl is None:
                    return False
                if element.runtime_id and tuple(ctrl.GetRuntimeId() or ()) != element.runtime_id:
                    return False
                if element.supports_invoke:
                    pat = ctrl.GetPattern(auto.PatternId.InvokePattern)
                    if pat is not None:
                        pat.Invoke()
                        return True
                if element.supports_toggle:
                    pat = ctrl.GetPattern(auto.PatternId.TogglePattern)
                    if pat is not None:
                        pat.Toggle()
                        return True
                if element.supports_select:
                    pat = ctrl.GetPattern(auto.PatternId.SelectionItemPattern)
                    if pat is not None:
                        pat.Select()
                        return True
                # Fallback: LegacyIAccessible default action
                legacy = ctrl.GetPattern(auto.PatternId.LegacyIAccessiblePattern)
                if legacy is not None:
                    legacy.DoDefaultAction()
                    return True
        except Exception:
            return False
        return False

    def background_set_value(
        self,
        element: UIElement,
        text: str,
        submit: bool = False,
    ) -> bool:
        """Set a UIA ValuePattern control in the background without stealing cursor focus."""
        if not self._native_enabled or sys.platform != "win32":
            return False
        try:
            import uiautomation as auto  # type: ignore[import-untyped]

            if submit:
                return False  # Require a separate UIA submit button.
            with auto.UIAutomationInitializerInThread():
                ctrl = auto.ControlFromPoint(element.rect.center_x, element.rect.center_y)
                if ctrl is None:
                    return False
                if element.runtime_id and tuple(ctrl.GetRuntimeId() or ()) != element.runtime_id:
                    return False
                pat = ctrl.GetPattern(auto.PatternId.ValuePattern)
                if pat is not None and not pat.IsReadOnly:
                    pat.SetValue(text)
                    return True
        except Exception:
            return False
        return False
