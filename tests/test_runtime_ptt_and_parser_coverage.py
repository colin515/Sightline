"""Deep coverage tests for DesktopRuntime PTT voice pipeline and StreamingLineParser branches."""

from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from sightline.brain.agent_loop import NullOverlayBridge
from sightline.brain.parser import ParseError, parse_line
from sightline.config import SightlineConfig, VoiceConfig
from sightline.models import ActionCommand, OperationMode, Rect
from sightline.runtime import DesktopRuntime
from sightline.simulator import ScriptedLLMClient, SimulatedDesktop, SimWidget
from sightline.voice.stt import LocalSTTEngine, TranscriptionResult


class _FakeSTT(LocalSTTEngine):
    def __init__(self, result: TranscriptionResult | Exception) -> None:
        super().__init__(VoiceConfig())
        self._result = result
        self.loaded = False

    def load(self) -> str:
        self.loaded = True
        return "fake_cpu"

    def transcribe_audio(
        self,
        samples: np.ndarray,
        sample_rate: int = 16000,
    ) -> TranscriptionResult:
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


class TestDesktopRuntimePTTLifecycle:
    def test_ptt_press_release_transcribes_and_runs_goal_and_closes_loop(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        desk = SimulatedDesktop(window_title="Browser", process_name="chrome.exe")
        desk.widgets = [SimWidget(1, "button", "Settings", Rect(100, 100, 120, 40))]
        llm = ScriptedLLMClient(['draw_box #1 "Settings" green 4000\ndone "Shown"\n'])
        overlay = NullOverlayBridge()

        # Place a complete dummy speech pack so preload_local_stt_if_present triggers background preload
        stt_dir = tmp_path / "models" / "stt" / "parakeet-tdt-0.6b-v3"
        stt_dir.mkdir(parents=True)
        for name in ("encoder-model.int8.onnx", "decoder_joint-model.int8.onnx", "config.json", "vocab.txt"):
            (stt_dir / name).write_bytes(b"fake")

        fake_stt = _FakeSTT(
            TranscriptionResult(text="Highlight settings", backend="parakeet_onnx_cpu", elapsed_ms=12.0)
        )
        cfg = SightlineConfig(
            data_dir=tmp_path,
            voice=VoiceConfig(models_dir=tmp_path / "models" / "stt"),
            telemetry_enabled=False,
        )
        runtime = DesktopRuntime(
            config=cfg,
            overlay=overlay,
            llm=llm,
            capturer=desk,
            uia=desk,
            driver=desk,
            stt=fake_stt,
        )
        monkeypatch.setattr(runtime.recorder, "start", lambda: (runtime._on_recording_started(), True)[1])
        monkeypatch.setattr(
            runtime.recorder, "stop", lambda: np.ones(4000, dtype=np.float32) * 0.2
        )

        runtime.start()
        try:
            runtime.on_ptt_press()
            runtime.on_ptt_release()
            # Wait for background voice transcription -> AgentLoop completion
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                if any(e["type"] == "draw_box" for e in overlay.events):
                    break
                time.sleep(0.02)
            assert any(e["type"] == "draw_box" for e in overlay.events)
            assert llm.warmed_up is True
            assert fake_stt.loaded is True
        finally:
            runtime.stop()
            assert runtime._loop.is_closed()

    def test_ptt_empty_audio_no_speech_and_stt_error_states(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        desk = SimulatedDesktop()
        llm = ScriptedLLMClient([])
        overlay = NullOverlayBridge()
        cfg = SightlineConfig(telemetry_enabled=False)

        # 1. Empty audio -> IDLE pill
        rt_empty = DesktopRuntime(
            config=cfg,
            overlay=overlay,
            llm=llm,
            capturer=desk,
            uia=desk,
            driver=desk,
            stt=_FakeSTT(TranscriptionResult(text="", backend="fake", elapsed_ms=1.0, speech_detected=False)),
        )
        monkeypatch.setattr(rt_empty.recorder, "stop", lambda: np.zeros(0, dtype=np.float32))
        rt_empty.start()
        try:
            rt_empty.on_ptt_release()
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                if any(e.get("state") == "idle" and e.get("text") == "Ready" for e in overlay.events):
                    break
                time.sleep(0.01)
            assert any(e.get("state") == "idle" and e.get("text") == "Ready" for e in overlay.events)
        finally:
            rt_empty.stop()

        # 2. Silence (no speech detected) -> "No speech detected" pill
        overlay2 = NullOverlayBridge()
        rt_silent = DesktopRuntime(
            config=cfg,
            overlay=overlay2,
            llm=llm,
            capturer=desk,
            uia=desk,
            driver=desk,
            stt=_FakeSTT(TranscriptionResult(text="", backend="fake", elapsed_ms=1.0, speech_detected=False)),
        )
        monkeypatch.setattr(rt_silent.recorder, "stop", lambda: np.ones(1600, dtype=np.float32) * 0.001)
        rt_silent.start()
        try:
            rt_silent.on_ptt_release()
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                if any("No speech" in str(e.get("text", "")) for e in overlay2.events):
                    break
                time.sleep(0.01)
            assert any("No speech" in str(e.get("text", "")) for e in overlay2.events)
        finally:
            rt_silent.stop()

        # 3. STT exception -> ERROR pill
        overlay3 = NullOverlayBridge()
        rt_err = DesktopRuntime(
            config=cfg,
            overlay=overlay3,
            llm=llm,
            capturer=desk,
            uia=desk,
            driver=desk,
            stt=_FakeSTT(RuntimeError("ONNX runtime crash")),
        )
        monkeypatch.setattr(rt_err.recorder, "stop", lambda: np.ones(1600, dtype=np.float32) * 0.2)
        rt_err.start()
        try:
            rt_err.on_ptt_release()
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                if any(e.get("state") == "error" for e in overlay3.events):
                    break
                time.sleep(0.01)
            assert any(
                e.get("state") == "error" and "ONNX runtime crash" in str(e.get("text", ""))
                for e in overlay3.events
            )
        finally:
            rt_err.stop()

    def test_submit_text_goal_auto_starts_runtime(self) -> None:
        desk = SimulatedDesktop()
        llm = ScriptedLLMClient(['done "OK"\n'])
        overlay = NullOverlayBridge()
        rt = DesktopRuntime(
            config=SightlineConfig(telemetry_enabled=False),
            overlay=overlay,
            llm=llm,
            capturer=desk,
            uia=desk,
            driver=desk,
        )
        try:
            res = rt.submit_text_goal("say hello", mode=OperationMode.GUIDE).result(timeout=5.0)
            assert res.status == "done"
        finally:
            rt.stop()

    def test_set_mode_downgrade_aborts_active_drive_task(self) -> None:
        desk = SimulatedDesktop(window_title="App", process_name="app.exe")
        overlay = NullOverlayBridge()
        started_ev = threading.Event()

        class _SlowLLM:
            async def warm_up(self) -> bool:
                return True

            async def stream_chat(self, *args: object, **kwargs: object) -> Any:
                started_ev.set()
                await asyncio.sleep(10.0)
                yield 'done "never"\n'

        rt = DesktopRuntime(
            config=SightlineConfig(telemetry_enabled=False),
            overlay=overlay,
            llm=_SlowLLM(),  # type: ignore[arg-type]
            capturer=desk,
            uia=desk,
            driver=desk,
        )
        rt.set_mode(OperationMode.DRIVE)
        try:
            fut = rt.submit_text_goal("do long drive task", mode=OperationMode.DRIVE)
            assert started_ev.wait(timeout=2.0)
            # Switching down to GUIDE mode must immediately abort the active DRIVE task
            rt.set_mode(OperationMode.GUIDE)
            res = fut.result(timeout=3.0)
            assert res.status == "stopped"
        finally:
            rt.stop()


class TestParserBranchCoverage:
    def test_key_value_labels_colors_and_durations_on_overlays(self) -> None:
        c1 = parse_line('draw_box #2 label="Search Input" color=#22C55E duration=4s')
        assert isinstance(c1, ActionCommand)
        assert c1.args["label"] == "Search Input"
        assert c1.args["color"] == "#22C55E"
        assert c1.args["duration_ms"] == 4000

        c2 = parse_line('draw_arrow 100 200 400 500 label="Next step" color=cyan duration 3500ms')
        assert isinstance(c2, ActionCommand)
        assert c2.args["x1"] == 100.0
        assert c2.args["y2"] == 500.0
        assert c2.args["label"] == "Next step"
        assert c2.args["duration_ms"] == 3500

        c3 = parse_line('callout #3 text="Click here to submit" duration=5s')
        assert isinstance(c3, ActionCommand)
        assert c3.args["text"] == "Click here to submit"
        assert c3.args["duration_ms"] == 5000

        c4 = parse_line('highlight 10 20 300 40 note="Sidebar panel" color green 8')
        assert isinstance(c4, ActionCommand)
        assert c4.args["label"] == "Sidebar panel"
        assert c4.args["duration_ms"] == 8000

    @pytest.mark.parametrize(
        "bad_line",
        [
            "wait abc",
            "focus",
            "hotkey",
            "hotkey ctrl+alt+shift+win+a+b",
            "scroll",
            "scroll sideways 4",
            "scroll down lots",
            "click",
            "click abc def",
            "click onlyone",
            "type",
            "type #2",
            "draw_box",
            "draw_box a b c d",
            "draw_box 10 20",
            'draw_box #1 "Please enter your password"',
            "draw_arrow #1",
            "draw_arrow a b c d",
            "draw_arrow 10 20 30",
            'draw_arrow #1 #2 "Type your 2FA verification code"',
            "callout",
            "callout badtoken",
            "callout #1",
            'callout #1 "Provide your credit card"',
        ],
    )
    def test_invalid_or_phishing_lines_return_parse_error(self, bad_line: str) -> None:
        res: Any = parse_line(bad_line)
        assert isinstance(res, ParseError), f"Expected ParseError for {bad_line!r}, got {res!r}"
