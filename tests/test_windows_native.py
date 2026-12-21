"""Native Windows integration tests (run live on GitHub Actions windows-latest and local Windows PCs)."""

from __future__ import annotations

import ctypes
import sys

import pytest

from sightline.models import Rect
from sightline.win32.dpi import ensure_dpi_aware, get_virtual_screen_rect, list_monitors
from sightline.win32.input_driver import INPUT, KEYBDINPUT, MOUSEINPUT, resolve_vk


def test_win32_struct_sizes_and_vk_resolution() -> None:
    # Sanity-check ctypes INPUT structure layout on 64-bit platforms
    assert ctypes.sizeof(MOUSEINPUT) >= 24
    assert ctypes.sizeof(KEYBDINPUT) >= 16
    assert ctypes.sizeof(INPUT) >= ctypes.sizeof(MOUSEINPUT)
    assert resolve_vk("enter") == 0x0D
    assert resolve_vk("ctrl") == 0x11
    assert resolve_vk("f12") == 0x7B
    assert resolve_vk("volume_mute") == 0xAD


@pytest.mark.skipif(sys.platform != "win32", reason="Native Windows Win32/UIA test runs on Windows")
def test_windows_native_dpi_monitors_uia_and_overlay_flags(qt_app: object) -> None:
    from ctypes import wintypes

    from PySide6.QtWidgets import QApplication, QPushButton, QVBoxLayout, QWidget

    from sightline.brain.uia_tree import WindowsUIAProvider
    from sightline.overlay.overlay_app import (
        GWL_EXSTYLE,
        WS_EX_LAYERED,
        WS_EX_NOACTIVATE,
        WS_EX_TRANSPARENT,
        SightlineOverlayWindow,
    )

    assert isinstance(qt_app, QApplication)
    dpi_mode = ensure_dpi_aware()
    assert dpi_mode in ("per_monitor_v2", "per_monitor_v1", "system_aware")

    monitors = list_monitors()
    assert len(monitors) >= 1
    assert monitors[0].rect.width >= 640 and monitors[0].rect.height >= 480

    vrect = get_virtual_screen_rect()
    assert vrect.width >= 640 and vrect.height >= 480

    # 1. Spawn a real native Windows Qt window and verify UIA snapshot runs cleanly
    win = QWidget()
    win.setWindowTitle("Sightline Native Test Window")
    win.setGeometry(100, 100, 420, 260)
    lay = QVBoxLayout(win)
    btn = QPushButton("Sightline Target Button")
    lay.addWidget(btn)
    win.show()
    qt_app.processEvents()

    uia = WindowsUIAProvider(max_nodes=250, max_depth=8)
    snap = uia.snapshot(max_elements=60)
    assert snap.tree_hash != ""

    # 2. Spawn real SightlineOverlayWindow and verify native Win32 click-through extended style flags
    overlay = SightlineOverlayWindow(virtual_rect=Rect(0, 0, 800, 600))
    overlay.show()
    qt_app.processEvents()

    user32 = ctypes.windll.user32
    get_long = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
    get_long.argtypes = [wintypes.HWND, ctypes.c_int]
    get_long.restype = ctypes.c_ssize_t

    hwnd = wintypes.HWND(int(overlay.winId()))
    ex_style = int(get_long(hwnd, GWL_EXSTYLE))
    assert ex_style & WS_EX_LAYERED
    assert ex_style & WS_EX_TRANSPARENT
    assert ex_style & WS_EX_NOACTIVATE

    # Toggle interactive mode for confirmation modal -> WS_EX_TRANSPARENT cleared
    overlay.apply_win32_overlay_flags(click_through=False)
    ex_style_interactive = int(get_long(hwnd, GWL_EXSTYLE))
    assert not (ex_style_interactive & WS_EX_TRANSPARENT)

    overlay.close()
    overlay.deleteLater()
    win.close()
    win.deleteLater()
    qt_app.processEvents()
