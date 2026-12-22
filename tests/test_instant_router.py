"""Tests for deterministic zero-LLM InstantRouter (60+ Windows & browser commands)."""

from __future__ import annotations

import time

import pytest

from sightline.brain.instant import EXACT_COMMANDS, InstantRouter, is_browser_process


def test_instant_router_has_over_60_deterministic_commands() -> None:
    assert len(EXACT_COMMANDS) >= 60


@pytest.mark.parametrize(
    ("utterance", "proc", "expected_verb", "expected_keys"),
    [
        ("please next tab", "chrome.exe", "hotkey", ["ctrl", "tab"]),
        ("previous tab", "msedge.exe", "hotkey", ["ctrl", "shift", "tab"]),
        ("Hey Sightline, close tab please!", "firefox.exe", "hotkey", ["ctrl", "w"]),
        ("reload page", "brave.exe", "hotkey", ["ctrl", "r"]),
        ("go back", "chrome.exe", "hotkey", ["alt", "left"]),
        ("go forward", "chrome.exe", "hotkey", ["alt", "right"]),
        ("zoom in", "notepad.exe", "hotkey", ["ctrl", "plus"]),
        ("zoom out", "notepad.exe", "hotkey", ["ctrl", "minus"]),
        ("undo", "code.exe", "hotkey", ["ctrl", "z"]),
        ("snap window left", "code.exe", "hotkey", ["win", "left"]),
        ("snap right", "code.exe", "hotkey", ["win", "right"]),
        ("maximize window", "chrome.exe", "hotkey", ["win", "up"]),
        ("switch window", "chrome.exe", "hotkey", ["alt", "tab"]),
        ("mute", "spotify.exe", "hotkey", ["volume_mute"]),
        ("volume up", "spotify.exe", "hotkey", ["volume_up"]),
        ("open task manager", "explorer.exe", "hotkey", ["ctrl", "shift", "esc"]),
        ("switch to tab 3", "chrome.exe", "hotkey", ["ctrl", "3"]),
        ("press ctrl+shift+t", "chrome.exe", "hotkey", ["ctrl", "shift", "t"]),
    ],
)
def test_instant_hotkeys(
    utterance: str,
    proc: str,
    expected_verb: str,
    expected_keys: list[str],
) -> None:
    router = InstantRouter()
    cmds = router.match(utterance, foreground_process=proc)
    assert cmds is not None
    assert len(cmds) == 1
    assert cmds[0].verb == expected_verb
    assert cmds[0].args["keys"] == expected_keys


def test_browser_only_guard_prevents_non_browser_misfire() -> None:
    router = InstantRouter()
    assert is_browser_process("chrome.exe") is True
    assert is_browser_process("notepad.exe") is False
    assert router.match("next tab", foreground_process="notepad.exe") is None
    assert router.match("find", foreground_process="notepad.exe") is None
    assert router.match("undo", foreground_process="notepad.exe") is not None


def test_scroll_and_repeat_memory() -> None:
    router = InstantRouter()
    t0 = 100.0
    cmds = router.match("scroll down a lot", now=t0)
    assert cmds is not None
    assert cmds[0].verb == "scroll"
    assert cmds[0].args == {"direction": "down", "amount": 10}

    # Repeat within 15s
    cmds2 = router.match("a little more", now=t0 + 4.0)
    assert cmds2 is not None
    assert cmds2[0].args == {"direction": "down", "amount": 5}

    # Expired after 15s
    assert router.match("scroll more", now=t0 + 25.0) is None


def test_open_app_rejects_in_app_ui_goals() -> None:
    router = InstantRouter()
    # Real app launch -> matches
    cmds = router.match("open Notepad")
    assert cmds is not None and cmds[0].verb == "focus" and cmds[0].args["target"] == "Notepad"

    # In-app navigation goals -> must hand off to LLM (None)
    assert router.match("Open YouTube Settings") is None
    assert router.match("open account menu") is None
    assert router.match("open notepad and type hello world") is None


def test_clear_overlays_and_stop() -> None:
    router = InstantRouter()
    c1 = router.match("clear overlays")
    assert c1 is not None and c1[0].verb == "clear_overlays"
    c2 = router.match("stop")
    assert c2 is not None and c2[0].args.get("stop_signal") is True


def test_instant_router_latency_under_2ms() -> None:
    router = InstantRouter()
    samples = [
        "scroll down 5",
        "next tab",
        "snap window left",
        "clear overlays",
        "open YouTube Settings and enable dark mode",
    ]
    t0 = time.perf_counter()
    for _ in range(200):
        for s in samples:
            router.match(s, foreground_process="chrome.exe")
    avg_ms = ((time.perf_counter() - t0) * 1000.0) / (200 * len(samples))
    assert avg_ms < 2.0, f"InstantRouter average latency too high: {avg_ms:.3f} ms"


def test_instant_router_scroll_magnitudes_empty_and_non_browser_tab() -> None:
    from sightline.brain.instant import is_browser_process, normalize_utterance

    router = InstantRouter()
    assert is_browser_process("") is False
    assert is_browser_process(None) is False
    assert normalize_utterance("") == ""
    assert router.match("   ") is None
    assert router.match("please") is None

    for phrase, expected_amt in [
        ("scroll down slightly", 2),
        ("scroll up a lot", 10),
        ("scroll down half page", 6),
        ("scroll down page", 12),
        ("scroll down more", 5),
        ("nach unten stark", 10),
    ]:
        cmds = router.match(phrase)
        assert cmds is not None and cmds[0].args["amount"] == expected_amt

    # Tab number shortcuts must not fire in non-browser foreground apps
    assert router.match("tab 3", foreground_process="notepad.exe") is None
    cmds_tab = router.match("tab 3", foreground_process="chrome.exe")
    assert cmds_tab is not None and cmds_tab[0].args["keys"] == ["ctrl", "3"]
