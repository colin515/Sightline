"""Exercise interruption, visible Guide output and launch-and-continue verification."""

import asyncio
import sys
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from sightline.brain.agent_loop import AgentLoop, NullOverlayBridge
from sightline.config import SightlineConfig, VoiceConfig
from sightline.models import OperationMode, Rect
from sightline.runtime import DesktopRuntime
from sightline.simulator import ScriptedLLMClient, SimulatedDesktop, SimWidget
from sightline.voice.stt import LocalSTTEngine, SpeechInterrupt, TranscriptionResult

GOAL = "Open Roblox Studio and make a new game"


def setup_agent(desk, script):
    llm = ScriptedLLMClient(script)
    overlay = NullOverlayBridge()
    agent = AgentLoop(SightlineConfig(telemetry_enabled=False), llm, desk, desk, desk, overlay)
    return agent, llm, overlay


@pytest.mark.asyncio
@pytest.mark.parametrize("response", ["click #1\ndone", "click #1", 'done "Shown"'])
async def test_guide_shortcut_draws_instead_of_injecting(response):
    desk = SimulatedDesktop(widgets=[SimWidget(1, "button", "Settings", Rect(5, 5, 100, 40))])
    agent, _, overlay = setup_agent(desk, [response])
    result = await agent.run("Open settings", OperationMode.GUIDE)
    assert result.status == "done"
    assert any(e["type"] == "highlight" for e in overlay.events)
    assert not desk.events_log


@pytest.mark.asyncio
async def test_empty_guide_completion_requires_a_visible_target():
    desk = SimulatedDesktop()
    agent, llm, _ = setup_agent(desk, ['done "Shown"', 'ask "Which window?"'])
    result = await agent.run("Show me the timeline", OperationMode.GUIDE)
    assert result.status == "asked"
    assert "No annotation" in llm.calls[1]["user_prompt"]


@pytest.mark.asyncio
async def test_studio_launch_uses_fresh_screen_then_verifies_editor():
    desk = SimulatedDesktop(window_title="Desktop", process_name="explorer.exe")

    def launch(query):
        desk.window_title = query
        desk.process_name = "RobloxStudioBeta.exe"
        desk.widgets = [
            SimWidget(
                1,
                "button",
                "Baseplate",
                Rect(90, 110, 140, 40),
                on_click=lambda d: setattr(d, "window_title", "Place1 - Roblox Studio"),
            )
        ]
        return True

    desk.focus_window = launch
    agent, llm, _ = setup_agent(
        desk,
        [
            'focus "Roblox Studio"\nclick #1\ndone "Opened"\n',
            'done "Ready"',
            'click #1\ndone "New game"\n',
            'done "New place is open"',
        ],
    )
    result = await agent.run(GOAL, OperationMode.DRIVE)
    assert result.status == "done" and result.turns == 4, result
    assert "Baseplate" in llm.calls[1]["user_prompt"]
    assert "not verified" in llm.calls[2]["user_prompt"]
    assert desk.window_title.startswith("Place1")
    assert len(desk.events_log) == 1


@pytest.mark.asyncio
async def test_start_page_is_not_a_finished_game():
    desk = SimulatedDesktop(window_title="Roblox Studio", process_name="RobloxStudioBeta.exe")
    agent, llm, _ = setup_agent(desk, ['done "Created"'] * 8)
    result = await agent.run(GOAL, OperationMode.DRIVE)
    assert result.status == "stuck"
    assert len(llm.calls) == 3


@pytest.mark.asyncio
async def test_no_third_click_on_unchanged_screen():
    desk = SimulatedDesktop()
    agent, _, _ = setup_agent(desk, ["click 500 500\n"] * 8)
    result = await agent.run("Choose the center item", OperationMode.DRIVE)
    assert result.status == "asked"
    assert len(desk.events_log) == 2


def test_press_cancels_before_release(monkeypatch):
    desk = SimulatedDesktop()
    runtime = DesktopRuntime(
        SightlineConfig(telemetry_enabled=False),
        NullOverlayBridge(),
        ScriptedLLMClient(["wait 3000\nclick 500 500\n"]),
        desk,
        desk,
        desk,
    )
    monkeypatch.setattr(runtime.recorder, "start", lambda: True)
    try:
        result = runtime.submit_text_goal("Wait before clicking", OperationMode.DRIVE)
        deadline = time.monotonic() + 2
        while not runtime.llm.calls and time.monotonic() < deadline:
            time.sleep(0.01)
        assert runtime.llm.calls
        runtime.on_ptt_press()
        assert runtime.kill_switch.is_triggered
        assert result.result(timeout=1).status == "stopped"
        assert not desk.events_log
    finally:
        runtime.stop()


def test_hands_free_onset_and_silence(monkeypatch):
    frames = iter([0.0, 0.5, 0, 0.6, 0.6, 0.6, 0, 0])
    events = []

    class Stream:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def read(self, size):
            return np.full((size, 1), next(frames), np.float32), False

    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(InputStream=lambda **_: Stream()))
    listener = SpeechInterrupt(VoiceConfig(vad_silence_ms=60))
    listener.listen(lambda: events.append("stop") or True, lambda audio: events.append(len(audio)))
    assert events == ["stop", 8 * 480]


def test_spoken_replacement_cancels_old_goal_and_runs_new_one(monkeypatch):
    cfg = SightlineConfig(telemetry_enabled=False)
    cfg.voice.interrupt_by_voice = True
    desk = SimulatedDesktop()
    started = threading.Event()
    resume = threading.Event()

    def listen(self, onset, finish):
        if started.is_set():
            return
        started.set()
        if resume.wait(2) and onset():
            finish(np.ones(4800, np.float32))

    monkeypatch.setattr(SpeechInterrupt, "listen", listen)
    llm = ScriptedLLMClient(["wait 3000\nclick 500 500\n"])
    runtime = DesktopRuntime(cfg, NullOverlayBridge(), llm, desk, desk, desk)
    runtime.set_mode(OperationMode.DRIVE)
    monkeypatch.setattr(
        runtime.stt, "transcribe_audio", lambda *_: TranscriptionResult("scroll down", "mock", 1)
    )
    runtime.start()
    try:
        first = asyncio.run_coroutine_threadsafe(
            runtime._run_goal_coro(
                "wait before clicking", runtime.mode, runtime._generation, voice=True
            ),
            runtime._loop,
        )
        assert started.wait(2)
        resume.set()
        assert first.result(timeout=2).status == "stopped"
        deadline = time.monotonic() + 2
        while not desk.events_log and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(desk.events_log) == 1 and "scroll(down" in desk.events_log[0]
    finally:
        runtime.stop()


def test_whisper_pack_selected_for_upgrade(tmp_path, monkeypatch):
    folder = tmp_path / "whisper-small"
    folder.mkdir()
    for name in ("config.json", "model.bin", "vocabulary.txt", "tokenizer.json"):
        (folder / name).write_bytes(b"model")
    calls = []
    monkeypatch.setitem(
        sys.modules,
        "faster_whisper",
        SimpleNamespace(WhisperModel=lambda path, **kwargs: calls.append((path, kwargs)) or object()),
    )
    engine = LocalSTTEngine(VoiceConfig(backend="auto", models_dir=tmp_path))
    assert engine.load() == "faster_whisper_cpu_int8"
    assert calls[0][0] == str(folder)
    assert calls[0][1]["device"] == "cpu"


@pytest.mark.asyncio
async def test_generic_launch_must_continue_after_focus():
    desk = SimulatedDesktop(window_title="Desktop", process_name="explorer.exe")
    desk.widgets = [
        SimWidget(
            1,
            "button",
            "New",
            Rect(50, 100, 60, 24),
            on_click=lambda d: setattr(d, "window_title", "Untitled - Notes"),
        )
    ]
    agent, llm, _ = setup_agent(
        desk,
        [
            'focus "Notes"\ndone "Opened"\n',
            'done "Opened Notes"',
            "click #1",
            'done "New note open"',
        ],
    )
    result = await agent.run("Open Notes and make a new note", OperationMode.DRIVE)
    assert result.status == "done" and len(llm.calls) == 4
    assert desk.window_title == "Untitled - Notes"


def test_kill_discards_captured_replacement(monkeypatch):
    cfg = SightlineConfig(telemetry_enabled=False)
    cfg.voice.interrupt_by_voice = True
    desk = SimulatedDesktop()
    heard = threading.Event()
    release = threading.Event()
    finished = threading.Event()

    def listen(self, onset, finish):
        if onset():
            heard.set()
            release.wait(2)
            finish(np.ones(4800, np.float32))
            finished.set()

    monkeypatch.setattr(SpeechInterrupt, "listen", listen)
    runtime = DesktopRuntime(
        cfg, NullOverlayBridge(), ScriptedLLMClient(["wait 3000\n"]), desk, desk, desk
    )
    calls = []
    monkeypatch.setattr(runtime.stt, "transcribe_audio", lambda *_: calls.append("stale"))
    runtime.start()
    try:
        first = asyncio.run_coroutine_threadsafe(
            runtime._run_goal_coro("Wait for me", runtime.mode, runtime._generation, voice=True),
            runtime._loop,
        )
        assert heard.wait(2)
        runtime.trigger_kill()
        release.set()
        assert finished.wait(2)
        assert first.result(timeout=2).status == "stopped"
        assert not calls and not desk.events_log
    finally:
        runtime.stop()
