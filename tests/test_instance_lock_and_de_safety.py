"""Tests for SingleInstanceLock, German/Swiss-German destructive UI SafetyGate rules, and Command Palette hotkey."""

from __future__ import annotations

from pathlib import Path

import pytest

from sightline.brain.safety import SafetyGate
from sightline.models import ActionCommand, OperationMode, Rect, UIElement, UISnapshot
from sightline.win32.hotkeys import GlobalHotkeyListener
from sightline.win32.instance_lock import SingleInstanceLock


def test_single_instance_lock_prevents_second_instance_and_reacquires_after_release(
    tmp_path: Path,
) -> None:
    lock_name = f"Local\\Sightline_TestLock_{tmp_path.name}"
    lock1 = SingleInstanceLock(name=lock_name, lock_dir=tmp_path)
    lock2 = SingleInstanceLock(name=lock_name, lock_dir=tmp_path)

    assert lock1.acquire() is True
    assert lock1.acquired is True
    assert lock2.acquire() is False
    assert lock2.acquired is False

    lock1.release()
    assert lock1.acquired is False
    assert lock2.acquire() is True
    lock2.release()


@pytest.mark.parametrize(
    ("label", "expect_confirm"),
    [
        ("Konto löschen", True),
        ("Endgültig löschen", True),
        ("Papierkorb leeren", True),
        ("Jetzt kaufen", True),
        ("Zahlungspflichtig bestellen", True),
        ("Bestellung abschliessen", True),
        ("Überweisen", True),
        ("Senden", True),
        ("Deinstallieren", True),
        ("Ohne Speichern schliessen", True),
        ("Konto schliessen", True),
        ("Konto entfernen", True),
        ("Abo kündigen", True),
        ("Zugriff widerrufen", True),
        ("Formular abschicken", True),
        ("Abbrechen", False),
        ("Nein", False),
        ("Zurück", False),
        ("Behalten", False),
    ],
)
def test_german_and_swiss_german_safety_gate_ui_rules(label: str, expect_confirm: bool) -> None:
    gate = SafetyGate()
    snap = UISnapshot(elements=(), foreground_window="Einstellungen", foreground_process="chrome.exe")
    btn = UIElement(1, "button", label, Rect(400, 400, 160, 40), layer="dialog")
    verdict = gate.evaluate(ActionCommand("click", {"element_id": 1}), OperationMode.DRIVE, snap, btn)
    assert verdict.requires_confirmation is expect_confirm


def test_safety_gate_protects_window_quit_hotkeys_and_dev_terminals() -> None:
    gate = SafetyGate()
    for chord in (["ctrl", "shift", "w"], ["ctrl", "shift", "q"]):
        v = gate.evaluate(ActionCommand("hotkey", {"keys": chord}), OperationMode.DRIVE)
        assert v.requires_confirmation is True

    for proc in ("git-bash.exe", "alacritty.exe", "wezterm-gui.exe", "hyper.exe"):
        snap = UISnapshot(elements=(), foreground_window="Shell", foreground_process=proc)
        v = gate.evaluate(ActionCommand("type", {"text": "ls", "submit": True}), OperationMode.DRIVE, snap)
        assert v.requires_confirmation is True


def test_command_palette_hotkey_does_not_misfire_ptt() -> None:
    events: list[str] = []
    listener = GlobalHotkeyListener(
        on_double_esc=lambda: events.append("kill"),
        on_ptt_press=lambda: events.append("ptt_press"),
        on_ptt_release=lambda: events.append("ptt_release"),
        on_palette_trigger=lambda: events.append("palette"),
        ptt_hotkey="ctrl+space",
        palette_hotkey="ctrl+shift+space",
    )
    listener.handle_key_press("ctrl")
    listener.handle_key_press("shift")
    listener.handle_key_press("space")
    listener.handle_key_release("space")
    listener.handle_key_release("shift")
    listener.handle_key_release("ctrl")
    assert events == ["palette"]
