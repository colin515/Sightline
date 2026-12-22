"""Tests for German/Swiss-German InstantRouter commands and Settings/Onboarding VRAM UI."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from sightline.brain.instant import InstantRouter
from sightline.config import SightlineConfig
from sightline.ui.tray import OnboardingDoctorDialog, SettingsDialog


@pytest.mark.parametrize(
    ("phrase", "proc", "expected_verb", "expected_keys"),
    [
        ("bitte nächster tab", "chrome.exe", "hotkey", ["ctrl", "tab"]),
        ("vorheriger tab", "chrome.exe", "hotkey", ["ctrl", "shift", "tab"]),
        ("tab schließen", "msedge.exe", "hotkey", ["ctrl", "w"]),
        ("tab schliessen bitte", "msedge.exe", "hotkey", ["ctrl", "w"]),
        ("seite neu laden", "firefox.exe", "hotkey", ["ctrl", "r"]),
        ("rückgängig", "notepad.exe", "hotkey", ["ctrl", "z"]),
        ("fenster links", "code.exe", "hotkey", ["win", "left"]),
        ("fenster rechts", "code.exe", "hotkey", ["win", "right"]),
        ("stumm", "spotify.exe", "hotkey", ["volume_mute"]),
        ("lauter", "spotify.exe", "hotkey", ["volume_up"]),
        ("leiser", "spotify.exe", "hotkey", ["volume_down"]),
        ("desktop anzeigen", "explorer.exe", "hotkey", ["win", "d"]),
    ],
)
def test_german_and_swiss_german_instant_commands(
    phrase: str, proc: str, expected_verb: str, expected_keys: list[str]
) -> None:
    router = InstantRouter()
    cmds = router.match(phrase, foreground_process=proc)
    assert cmds is not None
    assert cmds[0].verb == expected_verb
    assert cmds[0].args["keys"] == expected_keys


def test_german_scroll_and_stop_and_clear() -> None:
    router = InstantRouter()
    c_down = router.match("bitte scroll runter 7")
    assert c_down is not None and c_down[0].verb == "scroll" and c_down[0].args == {"direction": "down", "amount": 7}

    c_up = router.match("scrolle nach oben ein bisschen")
    assert c_up is not None and c_up[0].verb == "scroll" and c_up[0].args == {"direction": "up", "amount": 2}

    c_clear = router.match("overlays löschen")
    assert c_clear is not None and c_clear[0].verb == "clear_overlays"

    c_stop = router.match("stopp")
    assert c_stop is not None and c_stop[0].args.get("stop_signal") is True


def test_settings_vram_monitor_and_onboarding_setup_button(qt_app: QApplication, tmp_path: Path) -> None:
    cfg = SightlineConfig(data_dir=tmp_path)
    sdlg = SettingsDialog(cfg)
    sdlg.refresh_vram_status()
    assert "q4_0" in sdlg.vram_label.text()
    sdlg.close()
    sdlg.deleteLater()

    odlg = OnboardingDoctorDialog(cfg)
    odlg._launch_runtime_setup()
    assert "qwen3.5:9b" in odlg.status_banner.text() or "PowerShell" in odlg.status_banner.text()
    odlg.close()
    odlg.deleteLater()
    qt_app.processEvents()


def test_german_tasky_open_guard_and_small_repeat_scroll() -> None:
    router = InstantRouter()
    # 3-word German multi-step commands must fall through to VLM rather than focus()
    assert router.match("Öffne Chrome und klicke") is None
    assert router.match("Starte Edge dann suche") is None

    # German small repeat-scroll ("noch ein bisschen") halves previous scroll step
    first = router.match("nach unten 8", now=100.0)
    assert first is not None and first[0].args == {"direction": "down", "amount": 8}
    repeat = router.match("noch ein bisschen", now=102.0)
    assert repeat is not None and repeat[0].args == {"direction": "down", "amount": 4}

    from sightline.win32.input_driver import COMMON_WIN_APPS

    assert COMMON_WIN_APPS["taschenrechner"] == "calc.exe"
    assert COMMON_WIN_APPS["rechner"] == "calc.exe"
    assert COMMON_WIN_APPS["editor"] == "notepad.exe"
    assert COMMON_WIN_APPS["eingabeaufforderung"] == "cmd.exe"
    assert COMMON_WIN_APPS["datei-explorer"] == "explorer.exe"
