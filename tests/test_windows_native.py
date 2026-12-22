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


@pytest.mark.parametrize(
    ("key_name", "expected_vk"),
    [
        ("escape", 0x1B),
        ("tab", 0x09),
        ("backspace", 0x08),
        ("delete", 0x2E),
        ("win", 0x5B),
        ("f1", 0x70),
        ("f24", 0x87),
        ("media_play_pause", 0xB3),
        ("a", ord("A")),
        ("9", ord("9")),
    ],
)
def test_resolve_vk_canonical_keys(key_name: str, expected_vk: int) -> None:
    assert resolve_vk(key_name) == expected_vk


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

    # 3. Verify Win32InputDriver.focus_window skips 'Sightline Overlay' and focuses real test window
    from sightline.win32.input_driver import Win32InputDriver

    driver = Win32InputDriver(enable_native=True)
    assert driver.focus_window("Sightline Overlay") is False
    assert driver.focus_window("Sightline Native Test Window") is True

    overlay.close()
    overlay.deleteLater()
    win.close()
    win.deleteLater()
    qt_app.processEvents()


def test_single_instance_lock_contention_idempotency_and_release(tmp_path: object) -> None:
    import uuid
    from pathlib import Path

    from sightline.win32.instance_lock import SingleInstanceLock

    assert isinstance(tmp_path, Path)
    mutex_name = f"Local\\Sightline_Test_{uuid.uuid4().hex[:10]}"
    lock1 = SingleInstanceLock(name=mutex_name, lock_dir=tmp_path)
    lock2 = SingleInstanceLock(name=mutex_name, lock_dir=tmp_path)
    try:
        assert lock1.acquire() is True
        assert lock1.acquired is True
        # Re-acquiring same lock instance is idempotent
        assert lock1.acquire() is True
        # Second instance is cleanly blocked while lock1 holds the mutex/flock
        assert lock2.acquire() is False
        assert lock2.acquired is False
        # Releasing lock1 allows lock2 to acquire immediately
        lock1.release()
        assert lock1.acquired is False
        assert lock2.acquire() is True
        assert lock2.acquired is True
    finally:
        lock1.release()
        lock2.release()


def test_diff_verifier_catches_unsubmitted_german_search_field_and_password_typing() -> None:
    from sightline.brain.diff_verifier import DiffVerifier
    from sightline.models import ActionCommand, MonitorInfo, ScreenFrame, UIElement, UISnapshot

    mon = MonitorInfo(0, "Primary", Rect(0, 0, 2560, 1440), is_primary=True)
    frame_a = ScreenFrame(1, 0.0, mon, 1280, 720, b"", bytes([10] * 5760), True, 0.0)
    frame_b = ScreenFrame(2, 0.1, mon, 1280, 720, b"", bytes([10] * 5760), False, 0.0)

    # 1. German search bar "Suche" typed without submit=true triggers recovery note
    el_before = UIElement(1, "search", "Suche", Rect(400, 100, 500, 44), value="", focused=True)
    el_after = UIElement(1, "search", "Suche", Rect(400, 100, 500, 44), value="Wetter Zürich", focused=True)
    snap_before = UISnapshot(elements=(el_before,), foreground_window="Browser", focused_element_id=1, tree_hash="h1")
    snap_after = UISnapshot(elements=(el_after,), foreground_window="Browser", focused_element_id=1, tree_hash="h2")

    v = DiffVerifier().verify(
        ActionCommand("type", {"text": "Wetter Zürich", "submit": False, "target_id": 1}, 'type "Wetter Zürich"'),
        frame_a,
        frame_b,
        snap_before,
        snap_after,
        target_point_physical=(650, 122),
        target_element_before=el_before,
    )
    assert v.verified is True
    assert "was not submitted yet" in v.suggested_recovery

    # 2. Non-mutating command always verifies immediately
    v_non = DiffVerifier().verify(
        ActionCommand("draw_box", {"element_id": 1}, "draw_box #1"),
        frame_a,
        frame_b,
        snap_before,
        snap_before,
    )
    assert v_non.verified is True

    # 3. Password field typing verifies cleanly even when UIA masks value
    pw_before = UIElement(2, "edit", "Password", Rect(400, 200, 300, 44), value="", is_password=True, focused=True)
    pw_snap = UISnapshot(elements=(pw_before,), foreground_window="Login", focused_element_id=2, tree_hash="p1")
    v_pw = DiffVerifier().verify(
        ActionCommand("type", {"text": "secret", "submit": False, "target_id": 2}, 'type "secret"'),
        frame_a,
        frame_b,
        pw_snap,
        pw_snap,
        target_point_physical=(550, 222),
        target_element_before=pw_before,
    )
    assert v_pw.verified is True
