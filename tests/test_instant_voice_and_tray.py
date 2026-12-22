"""Voice-transcript InstantRouter fuzzing and SightlineTrayApp interactive GUI tests."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from sightline.brain.instant import InstantRouter
from sightline.config import SightlineConfig
from sightline.models import OperationMode, OverlayState, Rect
from sightline.overlay.overlay_app import SightlineOverlayWindow
from sightline.ui.tray import SightlineTrayApp


@pytest.mark.parametrize(
    ("utterance", "expected_verb", "fg_proc"),
    [
        ("Uh, hey Sightline, scroll down please!", "scroll", "chrome.exe"),
        ("Um, next tab thanks.", "hotkey", "chrome.exe"),
        ("Okay, clear overlays!", "clear_overlays", "notepad.exe"),
        ("Ähm, bitte nach unten scrollen.", "scroll", "chrome.exe"),
        ("Äh, nächster Tab bitte!", "hotkey", "msedge.exe"),
        ("Sightline, stop!", "done", "chrome.exe"),
        ("Also, zoom in.", "hotkey", "chrome.exe"),
        ("Bitte zurück.", "hotkey", "chrome.exe"),
        ("Öffne Chrome", "focus", "explorer.exe"),
        ("Starte Spotify bitte!", "focus", "explorer.exe"),
        ("Vollbild", "hotkey", "chrome.exe"),
        ("Bildschirmfoto", "hotkey", "explorer.exe"),
        ("Zwischenablage", "hotkey", "notepad.exe"),
        ("Vergrössern", "hotkey", "chrome.exe"),
        ("Wechsle zu Tab 3", "hotkey", "chrome.exe"),
        ("Drücke Ctrl+Shift+T", "hotkey", "chrome.exe"),
    ],
)
def test_instant_router_handles_natural_en_and_de_voice_fillers(
    utterance: str, expected_verb: str, fg_proc: str
) -> None:
    router = InstantRouter()
    cmds = router.match(utterance, foreground_process=fg_proc)
    assert cmds is not None
    assert cmds[0].verb == expected_verb


@pytest.mark.parametrize(
    "complex_goal",
    [
        "Open YouTube Settings and enable dark theme",
        "Highlight the search bar and explain the top menu",
        "Click the Settings icon on the top right",
        "Open demo_recording.mp4 in VLC",
        "Search for RTX 3060 Ti benchmarks",
        "Erkläre mir dieses Fenster und markiere die Suchleiste",
        "Öffne YouTube Einstellungen",
        "Öffne die Datei bericht.pdf",
    ],
)
def test_instant_router_never_hijacks_complex_vlm_goals(complex_goal: str) -> None:
    router = InstantRouter()
    assert router.match(complex_goal, foreground_process="chrome.exe") is None


def test_instant_router_scroll_memory_repeat_and_expiry() -> None:
    router = InstantRouter()
    c1 = router.match("scroll down 6", now=10.0)
    assert c1 is not None and c1[0].args == {"direction": "down", "amount": 6}

    # "more" and German "weiter scrollen" within 15s repeat down 6
    c2 = router.match("more", now=14.0)
    assert c2 is not None and c2[0].args == {"direction": "down", "amount": 6}

    c2_de = router.match("weiter scrollen", now=16.0)
    assert c2_de is not None and c2_de[0].args == {"direction": "down", "amount": 6}

    # "a little more" halves amount
    c3 = router.match("a little more", now=18.0)
    assert c3 is not None and c3[0].args == {"direction": "down", "amount": 3}

    # Expired after >15s returns None
    assert router.match("more", now=50.0) is None


def test_sightline_tray_app_mode_switching_and_guide_demo(qt_app: Any, tmp_path: Path) -> None:
    cfg = SightlineConfig(data_dir=tmp_path)
    overlay = SightlineOverlayWindow(virtual_rect=Rect(0, 0, 1280, 720))
    mode_changes: list[OperationMode] = []
    tray_app = SightlineTrayApp(
        config=cfg,
        overlay=overlay,
        on_mode_change=mode_changes.append,
    )
    try:
        # Mode switching updates overlay status & callback
        tray_app.set_mode(OperationMode.DRY_RUN)
        assert mode_changes == [OperationMode.DRY_RUN]
        assert overlay._status_mode == "dry_run"
        assert tray_app._mode_actions[OperationMode.DRY_RUN].isChecked() is True
        assert tray_app._mode_actions[OperationMode.GUIDE].isChecked() is False

        # Triggering Guide demo draws box + callout and sets GUIDE pill state
        tray_app.trigger_guide_demo()
        assert overlay._status_state == OverlayState.GUIDE
        assert "demo-box" in overlay._items
        assert "demo-callout" in overlay._items
    finally:
        tray_app.tray.hide()
        tray_app.tray.setContextMenu(None)
        tray_app._menu.deleteLater()
        tray_app.tray.deleteLater()
        overlay.close()
        overlay.deleteLater()
        qt_app.processEvents()
