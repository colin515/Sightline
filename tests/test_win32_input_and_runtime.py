"""Deep unit & integration tests for Win32InputDriver, Hotkeys, LocalSTT, QtBridge, and DesktopRuntime."""

from __future__ import annotations

import asyncio
import time
import types
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from sightline.brain.agent_loop import NullOverlayBridge
from sightline.config import SightlineConfig, VoiceConfig
from sightline.models import (
    OperationMode,
    OverlayState,
    Rect,
    TaskResult,
)
from sightline.overlay.overlay_app import SightlineOverlayWindow
from sightline.overlay.qt_bridge import QtDirectOverlayBridge
from sightline.runtime import DesktopRuntime
from sightline.simulator import ScriptedLLMClient, SimulatedDesktop, SimWidget
from sightline.voice.stt import LocalSTTEngine, PushToTalkRecorder, TranscriptionResult
from sightline.win32.hotkeys import GlobalHotkeyListener
from sightline.win32.input_driver import (
    INPUT,
    INPUT_MOUSE,
    KEYEVENTF_EXTENDEDKEY,
    KEYEVENTF_KEYUP,
    KEYEVENTF_UNICODE,
    MOUSEEVENTF_ABSOLUTE,
    MOUSEEVENTF_HWHEEL,
    MOUSEEVENTF_LEFTDOWN,
    MOUSEEVENTF_LEFTUP,
    MOUSEEVENTF_MIDDLEDOWN,
    MOUSEEVENTF_MIDDLEUP,
    MOUSEEVENTF_MOVE,
    MOUSEEVENTF_RIGHTDOWN,
    MOUSEEVENTF_RIGHTUP,
    MOUSEEVENTF_VIRTUALDESK,
    MOUSEEVENTF_WHEEL,
    SIGHTLINE_INPUT_TAG,
    WHEEL_DELTA,
    Win32InputDriver,
    resolve_vk,
)


def _recording_driver(
    virtual_rect: Rect | None = None,
    clipboard_threshold: int = 80,
) -> tuple[Win32InputDriver, list[list[INPUT]]]:
    batches: list[list[INPUT]] = []
    driver = Win32InputDriver(
        double_click_gap_s=0.001,
        char_delay_s=0.0,
        clipboard_threshold=clipboard_threshold,
        virtual_rect=virtual_rect or Rect(0, 0, 2560, 1440),
        enable_native=True,
    )

    def _fake_send(items: list[INPUT]) -> int:
        batches.append(list(items))
        return len(items)

    driver._send_inputs = _fake_send  # type: ignore[method-assign]
    driver._wait_for_modifiers_released = lambda max_wait_s=0.18: None  # type: ignore[method-assign]
    return driver, batches


# ---------------------------------------------------------------------------
# Win32InputDriver SendInput payload verification
# ---------------------------------------------------------------------------


def test_win32_move_and_clicks_exact_sendinput_payloads() -> None:
    driver, batches = _recording_driver(Rect(-1920, 0, 4480, 1440))

    driver.move_cursor(0, 720)
    assert len(batches) == 1
    ev = batches[0][0]
    assert ev.type == INPUT_MOUSE
    assert ev.union.mi.dwFlags == (MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK)
    assert ev.union.mi.dwExtraInfo == SIGHTLINE_INPUT_TAG
    assert 20000 < ev.union.mi.dx < 35000
    assert 30000 < ev.union.mi.dy < 35000

    batches.clear()
    driver.click(500, 400, "right")
    assert len(batches) == 2
    assert batches[1][0].union.mi.dwFlags == MOUSEEVENTF_RIGHTDOWN
    assert batches[1][1].union.mi.dwFlags == MOUSEEVENTF_RIGHTUP

    batches.clear()
    driver.click(500, 400, "middle")
    assert batches[1][0].union.mi.dwFlags == MOUSEEVENTF_MIDDLEDOWN
    assert batches[1][1].union.mi.dwFlags == MOUSEEVENTF_MIDDLEUP

    batches.clear()
    driver.double_click(600, 300)
    assert len(batches) == 3  # move, first click, second click
    assert [e.union.mi.dwFlags for e in batches[1]] == [MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP]
    assert [e.union.mi.dwFlags for e in batches[2]] == [MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP]


def test_win32_scroll_exact_wheel_delta_and_clamping() -> None:
    driver, batches = _recording_driver()

    driver.scroll("up", 4)
    ev = batches[-1][0]
    assert ev.union.mi.dwFlags == MOUSEEVENTF_WHEEL
    assert ev.union.mi.mouseData == 4 * WHEEL_DELTA

    driver.scroll("down", 3)
    ev = batches[-1][0]
    assert ev.union.mi.dwFlags == MOUSEEVENTF_WHEEL
    assert ev.union.mi.mouseData == ((-3 * WHEEL_DELTA) & 0xFFFFFFFF)

    driver.scroll("right", 99)  # clamped to 30
    ev = batches[-1][0]
    assert ev.union.mi.dwFlags == MOUSEEVENTF_HWHEEL
    assert ev.union.mi.mouseData == 30 * WHEEL_DELTA

    driver.scroll("left", 0)  # clamped to 1
    ev = batches[-1][0]
    assert ev.union.mi.dwFlags == MOUSEEVENTF_HWHEEL
    assert ev.union.mi.mouseData == ((-1 * WHEEL_DELTA) & 0xFFFFFFFF)

    with pytest.raises(ValueError, match="Unsupported scroll direction"):
        driver.scroll("diagonal", 2)


def test_win32_hotkey_order_and_extended_flags() -> None:
    driver, batches = _recording_driver()
    driver.hotkey(["ctrl", "shift", "right"])
    assert len(batches) == 2
    downs, ups = batches
    assert [e.union.ki.wVk for e in downs] == [resolve_vk("ctrl"), resolve_vk("shift"), resolve_vk("right")]
    assert [e.union.ki.wVk for e in ups] == [resolve_vk("right"), resolve_vk("shift"), resolve_vk("ctrl")]
    assert downs[2].union.ki.dwFlags & KEYEVENTF_EXTENDEDKEY
    assert ups[0].union.ki.dwFlags == (KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP)
    assert all(e.union.ki.dwExtraInfo == SIGHTLINE_INPUT_TAG for e in downs + ups)


def test_win32_type_text_unicode_surrogates_submit_cancel_and_clipboard() -> None:
    driver, batches = _recording_driver(clipboard_threshold=20)
    driver._clipboard_paste = lambda _text: False  # force char-by-char first  # type: ignore[method-assign]

    # Umlaut + UTF-16 surrogate pair emoji + newline + submit
    driver.type_text("Zü🚀\n", submit=True)
    # 'Z' (2 events), 'ü' (2 events), '🚀' (2 UTF-16 units = 4 events), '\n' (hotkey down+up), submit (hotkey down+up)
    assert len(batches) == 7
    rocket_batch = batches[2]
    assert len(rocket_batch) == 4
    assert [e.union.ki.wScan for e in rocket_batch] == [0xD83D, 0xD83D, 0xDE80, 0xDE80]
    assert rocket_batch[0].union.ki.dwFlags == KEYEVENTF_UNICODE
    assert rocket_batch[1].union.ki.dwFlags == (KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)
    # Final batch is Enter keyup for submit=True
    assert batches[-1][0].union.ki.wVk == resolve_vk("enter")

    # Cancellation mid-typing aborts before submitting
    batches.clear()
    seen = {"n": 0}

    def _cancel_after_two() -> bool:
        seen["n"] += 1
        return seen["n"] > 2

    driver.type_text("abcdefghij", submit=True, cancel_check=_cancel_after_two)
    assert len(batches) == 2

    # Long text triggers clipboard fast-path + submit
    batches.clear()
    pasted: list[str] = []
    driver._clipboard_paste = lambda t: (pasted.append(t) or True)  # type: ignore[method-assign]
    long_text = "Sightline local RTX 3060 Ti test string"
    driver.type_text(long_text, submit=True)
    assert pasted == [long_text]
    assert len(batches) == 2  # Enter down + Enter up
    assert batches[0][0].union.ki.wVk == resolve_vk("enter")


def test_win32_input_driver_crlf_tab_and_utf16_surrogate_pair() -> None:
    driver = Win32InputDriver(char_delay_s=0.0, clipboard_threshold=100)
    driver._native_enabled = True
    batches: list[list[Any]] = []
    driver._send_inputs = lambda items: (batches.append(list(items)) or len(items))  # type: ignore[method-assign]

    driver.type_text("a\r\nb\tc", submit=False)
    # Expected batches:
    # 'a' (1), Enter down + up (2), 'b' (1), Tab down + up (2), 'c' (1) => 7 batches (CR skipped!)
    assert len(batches) == 7
    assert batches[1][0].union.ki.wVk == resolve_vk("enter")
    assert batches[4][0].union.ki.wVk == resolve_vk("tab")

    # Emoji U+1F680 (🚀) encodes as 2 UTF-16-LE surrogate units -> 4 key events in 1 batch
    batches.clear()
    driver.type_text("🚀", submit=False)
    assert len(batches) == 1
    assert len(batches[0]) == 4



# ---------------------------------------------------------------------------
# GlobalHotkeyListener tests
# ---------------------------------------------------------------------------


def test_hotkey_listener_normalize_synthetic_filter_and_chords() -> None:
    events: list[str] = []
    listener = GlobalHotkeyListener(
        on_double_esc=lambda: events.append("kill"),
        on_ptt_press=lambda: events.append("ptt_down"),
        on_ptt_release=lambda: events.append("ptt_up"),
        on_palette_trigger=lambda: events.append("palette"),
    )

    assert listener._normalize_key(types.SimpleNamespace(name="ctrl_l")) == "ctrl"
    assert listener._normalize_key(types.SimpleNamespace(name="ctrl_r")) == "ctrl"
    assert listener._normalize_key(types.SimpleNamespace(name="alt_gr")) == "alt"
    assert listener._normalize_key(types.SimpleNamespace(name="shift_r")) == "shift"
    assert listener._normalize_key(types.SimpleNamespace(name="cmd_l")) == "win"
    assert listener._normalize_key(types.SimpleNamespace(name="space")) == "space"
    assert listener._normalize_key(types.SimpleNamespace(char="A")) == "a"
    assert listener._normalize_key(object()) == ""

    assert listener._is_synthetic_sightline_event(types.SimpleNamespace(dwExtraInfo=SIGHTLINE_INPUT_TAG))
    assert not listener._is_synthetic_sightline_event(types.SimpleNamespace(dwExtraInfo=0))

    # Palette chord Ctrl+Shift+Space does not fire PTT
    listener.handle_key_press("ctrl", now=1.0)
    listener.handle_key_press("shift", now=1.05)
    listener.handle_key_press("space", now=1.10)
    assert events == ["palette"]
    listener.handle_key_release("space")
    listener.handle_key_release("shift")
    listener.handle_key_release("ctrl")

    # Double-Esc clears pressed keys and fires kill
    listener.handle_key_press("ctrl", now=2.0)
    listener.handle_key_press("esc", now=2.1)
    listener.handle_key_release("esc")
    listener.handle_key_press("esc", now=2.4)
    assert events == ["palette", "kill"]
    assert listener._pressed == set()

    # Stop cleanly handles a mock listener
    stopped = {"ok": False}
    listener._listener = types.SimpleNamespace(stop=lambda: stopped.__setitem__("ok", True))
    listener._running = True
    listener.stop()
    assert stopped["ok"] is True
    assert listener._running is False


# ---------------------------------------------------------------------------
# LocalSTTEngine & PushToTalkRecorder tests
# ---------------------------------------------------------------------------


def _voiced_audio(seconds: float = 0.6, sr: int = 16000) -> np.ndarray:
    t = np.linspace(0.0, seconds, int(sr * seconds), endpoint=False, dtype=np.float32)
    return (0.25 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)


def test_stt_engine_parakeet_padding_and_runtime_whisper_fallback(tmp_path: Path) -> None:
    cfg = VoiceConfig(backend="auto", models_dir=tmp_path)
    engine = LocalSTTEngine(cfg)

    seen_lens: list[int] = []

    class _FakeParakeet:
        def recognize(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
            seen_lens.append(audio.size)
            return "  open settings [blank_audio] "

    engine._load_parakeet_onnx = lambda: (  # type: ignore[method-assign]
        setattr(engine, "_model", _FakeParakeet())
        or setattr(engine, "_backend_name", "parakeet_onnx_cpu")
        or True
    )
    res = engine.transcribe_audio(_voiced_audio(0.5))
    assert res.speech_detected is True
    assert res.backend == "parakeet_onnx_cpu"
    assert res.text == "open settings"
    # Includes 250ms leading + 250ms trailing zero padding (8000 samples)
    assert seen_lens[0] >= 16000

    # Simulate runtime failure in Parakeet -> automatic fallback to faster-whisper CPU
    class _BrokenParakeet:
        def recognize(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
            raise RuntimeError("corrupted onnx graph")

    class _FakeWhisper:
        def transcribe(self, audio: np.ndarray, **_kwargs: Any) -> tuple[list[Any], Any]:
            return ([types.SimpleNamespace(text="scroll down")], None)

    engine._model = _BrokenParakeet()
    engine._backend_name = "parakeet_onnx_cpu"
    engine._load_faster_whisper = lambda: (  # type: ignore[method-assign]
        setattr(engine, "_model", _FakeWhisper())
        or setattr(engine, "_backend_name", "faster_whisper_cpu_int8")
        or True
    )
    res2 = engine.transcribe_audio(_voiced_audio(0.5))
    assert res2.backend == "faster_whisper_cpu_int8"
    assert res2.text == "scroll down"


def test_stt_engine_unavailable_raises_and_recorder_lifecycle(tmp_path: Path) -> None:
    engine = LocalSTTEngine(VoiceConfig(backend="auto", models_dir=tmp_path))
    engine._load_parakeet_onnx = lambda: False  # type: ignore[method-assign]
    engine._load_faster_whisper = lambda: False  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="No local CPU STT backend available"):
        engine.transcribe_audio(_voiced_audio(0.5))

    recorder = PushToTalkRecorder(VoiceConfig(models_dir=tmp_path))
    assert recorder.is_recording is False
    # Stop when not recording returns empty float32 array
    empty = recorder.stop()
    assert empty.size == 0 and empty.dtype == np.float32
    # Inject synthetic audio chunks and verify stop concatenates cleanly
    recorder._chunks = [np.ones(100, dtype=np.float32), np.zeros(50, dtype=np.float32)]
    recorder._recording = True
    out = recorder.stop()
    assert out.size == 150
    assert recorder.is_recording is False


# ---------------------------------------------------------------------------
# QtDirectOverlayBridge tests
# ---------------------------------------------------------------------------


def test_qt_direct_overlay_bridge_draw_and_confirm(qt_app: Any) -> None:
    win = SightlineOverlayWindow(virtual_rect=Rect(0, 0, 1280, 720))
    win.show()
    bridge = QtDirectOverlayBridge(win)

    async def _exercise() -> tuple[bool, bool, bool]:
        await bridge.set_status(OverlayState.GUIDE, "guide", "Showing layout")
        await bridge.draw_box(Rect(100, 100, 180, 44), "Search", "#38BDF8", 4000, item_id="b1")
        await bridge.draw_arrow(300, 300, 190, 122, "Click here", "#22C55E", 4000, item_id="a1")
        await bridge.highlight(Rect(500, 200, 220, 80), "Sidebar", 4000, item_id="h1")
        await bridge.callout(500, 200, "Settings panel", 4000, target_rect=Rect(500, 200, 220, 80), item_id="c1")
        qt_app.processEvents()
        assert {"b1", "a1", "h1", "c1"}.issubset(set(win._items.keys()))
        assert win._status_state == OverlayState.GUIDE

        await bridge.clear_overlays()
        qt_app.processEvents()
        assert win._items == {}

        # Approve confirmation
        approve_task = asyncio.create_task(
            bridge.request_confirmation("Confirm?", "Delete item", "Destructive", timeout_s=2.0)
        )
        await asyncio.sleep(0.01)
        qt_app.processEvents()
        assert win._confirm_modal is not None
        bridge._handle_confirm_from_gui(win._confirm_modal.request_id, True)
        approved = await approve_task

        # Deny confirmation
        deny_task = asyncio.create_task(
            bridge.request_confirmation("Confirm?", "Send email", "External", timeout_s=2.0)
        )
        await asyncio.sleep(0.01)
        qt_app.processEvents()
        assert win._confirm_modal is not None
        bridge._handle_confirm_from_gui(win._confirm_modal.request_id, False)
        denied = await deny_task

        # Timeout returns False cleanly
        timed_out = await bridge.request_confirmation("Confirm?", "Timeout test", "Slow", timeout_s=0.05)
        return (approved, denied, timed_out)

    try:
        approved, denied, timed_out = asyncio.run(_exercise())
        assert approved is True
        assert denied is False
        assert timed_out is False
    finally:
        win.close()
        win.deleteLater()
        qt_app.processEvents()


# ---------------------------------------------------------------------------
# DesktopRuntime end-to-end PTT, mic error, preload, and concurrency tests
# ---------------------------------------------------------------------------


def test_desktop_runtime_ptt_flow_mic_error_and_preload(tmp_path: Path) -> None:
    cfg = SightlineConfig()
    cfg.voice.models_dir = tmp_path
    cfg.data_dir = tmp_path

    desktop = SimulatedDesktop(
        widgets=[
            SimWidget(
                element_id=1,
                role="button",
                name="Settings",
                rect=Rect(100, 100, 120, 40),
                supports_invoke=True,
            )
        ]
    )
    overlay = NullOverlayBridge()
    llm = ScriptedLLMClient(['done "All set"'])
    stt = LocalSTTEngine(cfg.voice)
    stt.transcribe_audio = lambda audio, sample_rate=16000: TranscriptionResult(  # type: ignore[method-assign]
        text="scroll down",
        backend="parakeet_onnx_cpu",
        elapsed_ms=12.0,
        speech_detected=True,
    )

    rt = DesktopRuntime(
        config=cfg,
        overlay=overlay,
        llm=llm,
        capturer=desktop,
        uia=desktop,
        driver=desktop,
        stt=stt,
    )
    rt.start()
    try:
        # 1. Preload returns False when model dir has no .onnx files
        assert rt.preload_local_stt_if_present() is False
        model_dir = tmp_path / "parakeet-tdt-0.6b-v3"
        model_dir.mkdir(parents=True)
        for name in ("encoder-model.int8.onnx", "decoder_joint-model.int8.onnx", "config.json", "vocab.txt"):
            (model_dir / name).write_bytes(b"fake")
        loaded = {"called": False}
        stt.load = lambda: (loaded.__setitem__("called", True) or "parakeet_onnx_cpu")  # type: ignore[method-assign]
        assert rt.preload_local_stt_if_present() is True
        time.sleep(0.05)
        assert loaded["called"] is True

        # 2. Mic failure on PTT press reports ERROR pill
        rt.recorder.start = lambda: False  # type: ignore[method-assign]
        rt.on_ptt_press()
        time.sleep(0.05)
        assert any(
            ev["type"] == "status"
            and ev["state"] == OverlayState.ERROR.value
            and "Microphone" in str(ev["text"])
            for ev in overlay.events
        )

        # 3. Full PTT press -> speculative warm-up -> PTT release -> CPU STT -> instant scroll
        rt.set_mode(OperationMode.DRIVE)
        rt.recorder.start = lambda: (rt._on_recording_started() or True)  # type: ignore[method-assign]
        rt.recorder.stop = lambda: _voiced_audio(0.3)  # type: ignore[method-assign]
        rt.on_ptt_press()
        time.sleep(0.05)
        assert any(
            ev["type"] == "status" and ev["state"] == OverlayState.LISTENING.value
            for ev in overlay.events
        )
        rt.on_ptt_release()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not desktop.events_log:
            time.sleep(0.02)
        assert any("scroll(down" in a for a in desktop.events_log)

        # 4. Empty PTT release resets pill to IDLE
        rt.recorder.stop = lambda: np.zeros(0, dtype=np.float32)  # type: ignore[method-assign]
        rt.on_ptt_release()
        time.sleep(0.05)
        status_events = [ev for ev in overlay.events if ev["type"] == "status"]
        assert status_events[-1]["state"] == OverlayState.IDLE.value

        # 5. Text goal submission succeeds
        res = rt.submit_text_goal("scroll up", mode=OperationMode.DRIVE).result(timeout=3.0)
        assert isinstance(res, TaskResult)
        assert res.status == "done"
    finally:
        rt.stop()


def test_desktop_runtime_cancels_previous_goal_on_new_submission(tmp_path: Path) -> None:
    cfg = SightlineConfig()
    cfg.voice.models_dir = tmp_path
    cfg.data_dir = tmp_path

    desktop = SimulatedDesktop()
    overlay = NullOverlayBridge()
    llm = ScriptedLLMClient(['done "second"'])
    rt = DesktopRuntime(
        config=cfg,
        overlay=overlay,
        llm=llm,
        capturer=desktop,
        uia=desktop,
        driver=desktop,
    )

    async def _slow_then_fast(goal: str, mode: OperationMode) -> TaskResult:
        if goal == "first":
            await asyncio.sleep(10.0)
            return TaskResult(status="done", summary="first", mode=mode)
        return TaskResult(status="done", summary="second", mode=mode)

    rt.agent.run = _slow_then_fast  # type: ignore[method-assign]
    rt.start()
    try:
        fut1 = rt.submit_text_goal("first", OperationMode.GUIDE)
        time.sleep(0.05)
        fut2 = rt.submit_text_goal("second", OperationMode.GUIDE)
        res2 = fut2.result(timeout=3.0)
        res1 = fut1.result(timeout=3.0)
        assert res2.status == "done" and res2.summary == "second"
        assert res1.status == "stopped"
    finally:
        rt.stop()


def test_swiss_unicode_scan_units() -> None:
    driver, batches = _recording_driver(clipboard_threshold=100)
    text = "ä ö ü Ä Ö Ü"
    driver.type_text(text, submit=True)
    assert [batch[0].union.ki.wScan for batch in batches[:-2]] == list(map(ord, text))
    assert batches[-1][0].union.ki.wVk == resolve_vk("enter")


def test_cancel_before_paste_and_partial_input_stop_submit(monkeypatch) -> None:
    driver,batches=_recording_driver(clipboard_threshold=5)
    monkeypatch.setattr(driver,"_clipboard_paste",lambda _:pytest.fail("paste after stop"))
    driver.type_text("cancelled",submit=True,cancel_check=lambda:True)
    assert not batches
    monkeypatch.setattr(driver,"_send_inputs",lambda events:batches.append(events) or 0)
    driver.type_text("äöü",submit=True)
    assert len(batches)==1 and driver.last_uipi_blocked


def test_background_uia_initializes_com_and_checks_runtime_id(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    from contextlib import contextmanager

    from sightline.models import UIElement

    com_enters = {"count": 0}
    invoked = {"count": 0}
    set_vals: list[str] = []

    @contextmanager
    def _fake_com() -> Any:
        com_enters["count"] += 1
        yield

    class _FakeInvoke:
        def Invoke(self) -> None:
            invoked["count"] += 1

    class _FakeValue:
        IsReadOnly = False

        def SetValue(self, val: str) -> None:
            set_vals.append(val)

    class _FakeCtrl:
        def __init__(self, rtid: list[int] | None) -> None:
            self._rtid = rtid

        def GetRuntimeId(self) -> list[int] | None:
            return self._rtid

        def GetPattern(self, pid: int) -> Any:
            if pid == 1:
                return _FakeInvoke()
            if pid == 2:
                return _FakeValue()
            return None

    active_ctrl = {"obj": _FakeCtrl([42, 7])}
    fake_auto = types.SimpleNamespace(
        UIAutomationInitializerInThread=_fake_com,
        ControlFromPoint=lambda _x, _y: active_ctrl["obj"],
        PatternId=types.SimpleNamespace(
            InvokePattern=1,
            ValuePattern=2,
            TogglePattern=3,
            SelectionItemPattern=4,
            LegacyIAccessiblePattern=5,
        ),
    )

    driver = Win32InputDriver(enable_native=False)
    driver._native_enabled = True
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "uiautomation", fake_auto)

    el = UIElement(
        1,
        "button",
        "Apply",
        Rect(100, 100, 80, 32),
        supports_invoke=True,
        supports_value=True,
        runtime_id=(42, 7),
    )

    # Matching RuntimeId succeeds and initializes thread COM
    assert driver.background_invoke(el) is True
    assert invoked["count"] == 1
    assert com_enters["count"] == 1

    # Mismatched RuntimeId refuses to invoke
    active_ctrl["obj"] = _FakeCtrl([99, 1])
    assert driver.background_invoke(el) is False
    assert invoked["count"] == 1
    assert com_enters["count"] == 2

    # ValuePattern checks RuntimeId + COM and refuses submit=True
    active_ctrl["obj"] = _FakeCtrl([42, 7])
    assert driver.background_set_value(el, "hello", submit=True) is False
    assert driver.background_set_value(el, "hello", submit=False) is True
    assert set_vals == ["hello"]
    active_ctrl["obj"] = _FakeCtrl(None)
    assert driver.background_set_value(el, "stale", submit=False) is False
    assert set_vals == ["hello"]


def test_hotkey_listener_modifier_isolation_and_double_esc_clears_ptt() -> None:
    events: list[str] = []
    listener = GlobalHotkeyListener(
        on_double_esc=lambda: events.append("kill"),
        on_ptt_press=lambda: events.append("ptt_down"),
        on_ptt_release=lambda: events.append("ptt_up"),
        on_palette_trigger=lambda: events.append("palette"),
        ptt_hotkey="ctrl+space",
        palette_hotkey="ctrl+shift+space",
    )

    # 1. Extra modifier (Ctrl+Alt+Space) must NOT falsely activate Ctrl+Space PTT
    listener.handle_key_press("ctrl", now=1.0)
    listener.handle_key_press("alt", now=1.01)
    listener.handle_key_press("space", now=1.02)
    listener.handle_key_release("space")
    listener.handle_key_release("alt")
    listener.handle_key_release("ctrl")
    assert events == []

    # 2. Ctrl+Shift+Space triggers palette; releasing Shift first + OS Space auto-repeat must NOT start PTT
    listener.handle_key_press("ctrl", now=2.0)
    listener.handle_key_press("shift", now=2.01)
    listener.handle_key_press("space", now=2.02)
    listener.handle_key_release("shift")
    listener.handle_key_press("space", now=2.05)  # OS auto-repeat while Space is still held
    listener.handle_key_release("space")
    listener.handle_key_release("ctrl")
    assert events == ["palette"]

    # 3. Double-Esc while holding PTT cancels cleanly without firing ghost ptt_up on subsequent key release
    listener.handle_key_press("ctrl", now=3.0)
    listener.handle_key_press("space", now=3.01)
    listener.handle_key_press("esc", now=3.10)
    listener.handle_key_release("esc")
    listener.handle_key_press("esc", now=3.20)
    listener.handle_key_release("esc")
    listener.handle_key_release("space")
    listener.handle_key_release("ctrl")
    assert events == ["palette", "ptt_down", "kill"]


def test_desktop_runtime_trigger_kill_stops_active_recorder(tmp_path: Path) -> None:
    cfg = SightlineConfig()
    cfg.data_dir = tmp_path
    cfg.voice.models_dir = tmp_path
    desk = SimulatedDesktop()
    rt = DesktopRuntime(cfg, NullOverlayBridge(), ScriptedLLMClient([]), desk, desk, desk)
    rt.recorder._recording = True
    rt.recorder._chunks = [np.ones(160, dtype=np.float32)]
    rt.trigger_kill("Double-Esc")
    assert rt.recorder.is_recording is False
    assert rt.recorder._chunks == []


