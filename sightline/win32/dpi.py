"""Windows DPI awareness and multi-monitor physical virtual-screen geometry."""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

from sightline.models import MonitorInfo, Rect

_DPI_MODE: str | None = None


def ensure_dpi_aware() -> str:
    """Enable Per-Monitor V2 DPI awareness on Windows without crashing if already set.

    Returns a short string describing the active DPI mode.
    """
    global _DPI_MODE
    if sys.platform != "win32":
        _DPI_MODE = "non_windows"
        return _DPI_MODE
    if _DPI_MODE is not None:
        return _DPI_MODE

    user32 = ctypes.windll.user32
    try:
        get_ctx = user32.GetThreadDpiAwarenessContext
        get_ctx.restype = ctypes.c_void_p
        eq_ctx = user32.AreDpiAwarenessContextsEqual
        eq_ctx.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        eq_ctx.restype = wintypes.BOOL
        cur = get_ctx()
        if eq_ctx(cur, ctypes.c_void_p(-4)):
            _DPI_MODE = "per_monitor_v2"
            return _DPI_MODE
    except (AttributeError, OSError):
        pass

    try:
        fn = user32.SetProcessDpiAwarenessContext
        fn.argtypes = [ctypes.c_void_p]
        fn.restype = wintypes.BOOL
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = (DPI_AWARENESS_CONTEXT)-4
        if fn(ctypes.c_void_p(-4)):
            _DPI_MODE = "per_monitor_v2"
            return _DPI_MODE
    except (AttributeError, OSError):
        pass

    try:
        shcore = ctypes.windll.shcore
        fn2 = shcore.SetProcessDpiAwareness
        fn2.argtypes = [ctypes.c_int]
        fn2.restype = ctypes.c_long
        # PROCESS_PER_MONITOR_DPI_AWARE = 2; E_ACCESSDENIED (0x80070005) means already set.
        hr = fn2(2)
        if hr in (0, -2147024891):
            _DPI_MODE = "per_monitor_v1"
            return _DPI_MODE
    except (AttributeError, OSError):
        pass

    try:
        user32.SetProcessDPIAware()
        _DPI_MODE = "system_aware"
        return _DPI_MODE
    except (AttributeError, OSError):
        _DPI_MODE = "unaware"
        return _DPI_MODE


def get_virtual_screen_rect(monitors: list[MonitorInfo] | None = None) -> Rect:
    """Return the bounding rectangle of the entire virtual desktop in physical pixels."""
    if monitors:
        min_x = min(m.rect.x for m in monitors)
        min_y = min(m.rect.y for m in monitors)
        max_r = max(m.rect.right for m in monitors)
        max_b = max(m.rect.bottom for m in monitors)
        return Rect(x=min_x, y=min_y, width=max(1, max_r - min_x), height=max(1, max_b - min_y))

    if sys.platform == "win32":
        ensure_dpi_aware()
        user32 = ctypes.windll.user32
        left = int(user32.GetSystemMetrics(76))  # SM_XVIRTUALSCREEN
        top = int(user32.GetSystemMetrics(77))  # SM_YVIRTUALSCREEN
        width = int(user32.GetSystemMetrics(78))  # SM_CXVIRTUALSCREEN
        height = int(user32.GetSystemMetrics(79))  # SM_CYVIRTUALSCREEN
        if width > 0 and height > 0:
            return Rect(x=left, y=top, width=width, height=height)

    return Rect(x=0, y=0, width=2560, height=1440)


def normalize_to_sendinput_abs(x: int, y: int, virtual_rect: Rect) -> tuple[int, int]:
    """Map physical virtual-desktop pixel coordinates to Win32 SendInput 0..65535 range.

    Handles multi-monitor setups including negative left/top coordinates cleanly.
    """
    span_x = max(1, virtual_rect.width - 1)
    span_y = max(1, virtual_rect.height - 1)
    clamped_x = max(virtual_rect.x, min(virtual_rect.right - 1, x))
    clamped_y = max(virtual_rect.y, min(virtual_rect.bottom - 1, y))
    nx = round((clamped_x - virtual_rect.x) * 65535 / span_x)
    ny = round((clamped_y - virtual_rect.y) * 65535 / span_y)
    return (max(0, min(65535, nx)), max(0, min(65535, ny)))


def list_monitors() -> list[MonitorInfo]:
    """Enumerate all connected monitors with exact physical bounds and per-monitor DPI."""
    if sys.platform != "win32":
        return [
            MonitorInfo(
                index=0,
                name="Primary",
                rect=Rect(0, 0, 2560, 1440),
                dpi_x=96,
                dpi_y=96,
                is_primary=True,
            )
        ]

    ensure_dpi_aware()
    user32 = ctypes.windll.user32
    shcore = getattr(ctypes.windll, "shcore", None)

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", wintypes.RECT),
            ("rcWork", wintypes.RECT),
            ("dwFlags", wintypes.DWORD),
            ("szDevice", wintypes.WCHAR * 32),
        ]

    monitors: list[MonitorInfo] = []
    MONITORENUMPROC = ctypes.WINFUNCTYPE(
        wintypes.BOOL,
        wintypes.HMONITOR,
        wintypes.HDC,
        ctypes.POINTER(wintypes.RECT),
        wintypes.LPARAM,
    )

    get_monitor_info = user32.GetMonitorInfoW
    get_monitor_info.argtypes = [wintypes.HMONITOR, ctypes.c_void_p]
    get_monitor_info.restype = wintypes.BOOL

    get_dpi_for_monitor = getattr(shcore, "GetDpiForMonitor", None) if shcore is not None else None
    if get_dpi_for_monitor is not None:
        get_dpi_for_monitor.argtypes = [
            wintypes.HMONITOR,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_uint),
            ctypes.POINTER(ctypes.c_uint),
        ]
        get_dpi_for_monitor.restype = ctypes.c_long

    def _callback(
        hmonitor: int,
        _hdc: int,
        _lprect: object,
        _lparam: int,
    ) -> bool:
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if not get_monitor_info(hmonitor, ctypes.byref(info)):
            return True
        dpi_x = ctypes.c_uint(96)
        dpi_y = ctypes.c_uint(96)
        if get_dpi_for_monitor is not None:
            try:
                # MDT_EFFECTIVE_DPI = 0
                get_dpi_for_monitor(hmonitor, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y))
            except (AttributeError, OSError):
                pass
        rc = info.rcMonitor
        rect = Rect(
            x=int(rc.left),
            y=int(rc.top),
            width=max(1, int(rc.right - rc.left)),
            height=max(1, int(rc.bottom - rc.top)),
        )
        monitors.append(
            MonitorInfo(
                index=len(monitors),
                name=info.szDevice or f"Monitor {len(monitors) + 1}",
                rect=rect,
                dpi_x=int(dpi_x.value) or 96,
                dpi_y=int(dpi_y.value) or 96,
                is_primary=bool(info.dwFlags & 1),
            )
        )
        return True

    cb = MONITORENUMPROC(_callback)
    enum_monitors = user32.EnumDisplayMonitors
    enum_monitors.argtypes = [wintypes.HDC, ctypes.c_void_p, MONITORENUMPROC, wintypes.LPARAM]
    enum_monitors.restype = wintypes.BOOL
    enum_monitors(None, None, cb, 0)

    if not monitors:
        vrect = get_virtual_screen_rect()
        monitors.append(MonitorInfo(index=0, name="Primary", rect=vrect, is_primary=True))

    # Put primary monitor first at index 0 while preserving stable ordering for others.
    monitors.sort(key=lambda m: (not m.is_primary, m.rect.x, m.rect.y))
    return [
        MonitorInfo(
            index=idx,
            name=m.name,
            rect=m.rect,
            dpi_x=m.dpi_x,
            dpi_y=m.dpi_y,
            is_primary=m.is_primary,
        )
        for idx, m in enumerate(monitors)
    ]
