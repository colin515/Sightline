"""Targeted regression and property tests for layout.py, parser.py, stt.py, and dpi.py."""

from __future__ import annotations

import sys
import types
import wave
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from sightline.brain.parser import ParseError, parse_line
from sightline.config import VoiceConfig
from sightline.models import ActionCommand, MonitorInfo, Rect
from sightline.overlay.layout import clamp_rect_to_bounds, place_callout_rect
from sightline.voice.stt import (
    EnergyVAD,
    LocalSTTEngine,
    PushToTalkRecorder,
    read_wav_mono_float32,
    resample_linear,
)
from sightline.win32.dpi import get_virtual_screen_rect, normalize_to_sendinput_abs


class TestLayoutHardening:
    def test_clamp_rect_tiny_bounds_never_escapes(self) -> None:
        tiny = Rect(-100, -50, 10, 8)
        card = Rect(-200, 500, 220, 60)
        clamped = clamp_rect_to_bounds(card, tiny, margin=14)
        assert clamped.x >= tiny.x
        assert clamped.y >= tiny.y
        assert clamped.right <= tiny.right
        assert clamped.bottom <= tiny.bottom
        assert clamped.width >= 1 and clamped.height >= 1

    def test_place_callout_picks_globally_closest_zero_overlap_candidate(self) -> None:
        # Wide target near the center-bottom: "Above" or "Below" is much closer to (anchor_x, anchor_y)
        # than "Right" (which is pushed past half the target width + card width/2).
        bounds = Rect(0, 0, 1920, 1080)
        wide_target = Rect(400, 500, 900, 40)
        placed = place_callout_rect(
            anchor_x=wide_target.center_x,
            anchor_y=wide_target.center_y,
            card_width=220,
            card_height=56,
            screen_bounds=bounds,
            occupied=[],
            target_rect=wide_target,
        )
        # Above/below has distance ~62 px from center_y, whereas right has distance ~574 px!
        dist = abs(placed.center_x - wide_target.center_x) + abs(placed.center_y - wide_target.center_y)
        assert dist < 120
        assert not placed.intersects(wide_target)

    def test_place_callout_negative_origin_multi_monitor_dense_panel(self) -> None:
        bounds = Rect(-1920, 0, 1920, 1080)
        occupied: list[Rect] = []
        for idx in range(8):
            target = Rect(-180, 120 + idx * 70, 140, 36)
            card = place_callout_rect(
                anchor_x=target.center_x,
                anchor_y=target.center_y,
                card_width=240,
                card_height=50,
                screen_bounds=bounds,
                occupied=occupied,
                target_rect=target,
            )
            assert card.x >= bounds.x
            assert card.right <= bounds.right
            assert card.y >= bounds.y
            assert card.bottom <= bounds.bottom
            assert not card.intersects(target)
            occupied.append(card)


class TestParserEdgeCases:
    def test_windows_path_double_backslash_not_corrupted_into_newline_or_tab(self) -> None:
        cmd = parse_line(r'type "C:\\Users\\colin\\notes\\todo.txt" submit=true')
        assert isinstance(cmd, ActionCommand)
        assert cmd.verb == "type"
        assert cmd.args["text"] == r"C:\Users\colin\notes\todo.txt"
        assert cmd.args["submit"] is True

    def test_single_escape_sequences_still_expand(self) -> None:
        cmd = parse_line(r'type "line1\nline2\tcol \"quoted\""')
        assert isinstance(cmd, ActionCommand)
        assert cmd.args["text"] == 'line1\nline2\tcol "quoted"'

    @pytest.mark.parametrize(
        ("raw", "expected_ms"),
        [
            ("wait 1s", 1000),
            ("wait 1.5s", 1500),
            ("wait 250ms", 250),
            ("wait 800", 800),
            ("wait 10s", 5000),
            ("wait 10ms", 50),
            ("wait 0.01s", 50),
        ],
    )
    def test_wait_unit_parsing(self, raw: str, expected_ms: int) -> None:
        cmd = parse_line(raw)
        assert isinstance(cmd, ActionCommand)
        assert cmd.verb == "wait"
        assert cmd.args["ms"] == expected_ms

    def test_unquoted_multi_word_done_and_ask_preserved(self) -> None:
        done_cmd = parse_line("done Opened YouTube settings successfully")
        assert isinstance(done_cmd, ActionCommand)
        assert done_cmd.args["text"] == "Opened YouTube settings successfully"

        ask_cmd = parse_line("ask Which video should I open?")
        assert isinstance(ask_cmd, ActionCommand)
        assert ask_cmd.args["text"] == "Which video should I open?"

        # Anti-phishing guard still catches unquoted ask
        bad_ask = parse_line("ask Please enter your password to continue")
        assert isinstance(bad_ask, ParseError)

    def test_click_button_equals_and_comma_syntax(self) -> None:
        c1 = parse_line("click #4 button=right")
        assert isinstance(c1, ActionCommand)
        assert c1.args["element_id"] == 4
        assert c1.args["button"] == "right"

        c2 = parse_line("click #4, middle")
        assert isinstance(c2, ActionCommand)
        assert c2.args["element_id"] == 4
        assert c2.args["button"] == "middle"


class TestSTTHardening:
    def test_resample_rejects_non_positive_rates(self) -> None:
        arr = np.zeros(160, dtype=np.float32)
        with pytest.raises(ValueError, match="positive"):
            resample_linear(arr, 0, 16000)
        with pytest.raises(ValueError, match="positive"):
            resample_linear(arr, 16000, -1)

    def test_read_wav_stereo_48khz_downmix_and_unsupported_width(self, tmp_path: Path) -> None:
        wav_path = tmp_path / "stereo48.wav"
        t = np.linspace(0, 0.25, 12000, endpoint=False)
        left = (np.sin(2 * np.pi * 440 * t) * 16000).astype(np.int16)
        right = (np.sin(2 * np.pi * 440 * t) * 16000).astype(np.int16)
        interleaved = np.column_stack([left, right]).reshape(-1)
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(48000)
            wf.writeframes(interleaved.tobytes())

        audio, sr = read_wav_mono_float32(wav_path, target_rate=16000)
        assert sr == 16000
        assert audio.dtype == np.float32
        assert 3950 <= audio.size <= 4050
        assert float(np.max(np.abs(audio))) > 0.4

        bad_wav = tmp_path / "pcm8.wav"
        with wave.open(str(bad_wav), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(1)
            wf.setframerate(16000)
            wf.writeframes(b"\x80" * 100)
        with pytest.raises(ValueError, match="Unsupported WAV sample width"):
            read_wav_mono_float32(bad_wav)

    def test_transcribe_audio_accepts_int16_stereo_and_short_silence(self) -> None:
        engine = LocalSTTEngine(VoiceConfig(backend="parakeet_onnx"))

        class _FakeModel:
            def recognize(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
                assert audio.ndim == 1
                assert audio.dtype == np.float32
                assert sample_rate == 16000
                return " [BLANK_AUDIO]  scroll   down "

        engine._model = _FakeModel()
        engine._backend_name = "parakeet_onnx_cpu"

        # Stereo int16 tone -> recognized cleanly
        t = np.linspace(0, 0.4, 6400, endpoint=False)
        tone = (np.sin(2 * np.pi * 400 * t) * 18000).astype(np.int16)
        stereo = np.column_stack([tone, tone])
        res = engine.transcribe_audio(stereo, sample_rate=16000)
        assert res.speech_detected is True
        assert res.text == "scroll down"

        # Very short single-frame burst (< 0.1s after trim) -> skipped safely
        tiny_vad = EnergyVAD(sample_rate=16000, threshold_dbfs=-42.0)
        assert tiny_vad.trim_silence(np.zeros(3200, dtype=np.float32)).size == 0

    def test_push_to_talk_recorder_caps_buffer_and_handles_1d_and_2d(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured_cb: dict[str, Any] = {}

        class _FakeInputStream:
            def __init__(self, **kwargs: Any) -> None:
                captured_cb["cb"] = kwargs["callback"]
                self.stopped = False
                self.closed = False

            def start(self) -> None:
                pass

            def stop(self) -> None:
                self.stopped = True

            def close(self) -> None:
                self.closed = True

        fake_sd = types.ModuleType("sounddevice")
        fake_sd.InputStream = _FakeInputStream  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)

        started: list[bool] = []

        def _noisy_on_start() -> None:
            started.append(True)
            raise RuntimeError("ignore callback failure")

        rec = PushToTalkRecorder(
            VoiceConfig(sample_rate=16000),
            on_start=_noisy_on_start,
            max_record_seconds=1.0,
        )
        assert rec.start() is True
        assert rec.is_recording is True
        assert started == [True]

        # Push 1.5 seconds of audio across 2D and 1D chunks; buffer must cap at 16000 samples
        cb = captured_cb["cb"]
        cb(np.ones((10000, 1), dtype=np.float32) * 0.25, 10000, None, None)
        cb(np.ones(10000, dtype=np.float32) * 0.5, 10000, None, None)
        cb(np.ones((4000, 1), dtype=np.float32) * 0.75, 4000, None, None)

        audio = rec.stop()
        assert rec.is_recording is False
        assert audio.size == 16000
        assert np.allclose(audio[:10000], 0.25)
        assert np.allclose(audio[10000:], 0.5)


class TestDPIHardening:
    def test_normalize_sendinput_single_pixel_and_negative_monitors(self) -> None:
        assert normalize_to_sendinput_abs(0, 0, Rect(0, 0, 1, 1)) == (0, 0)

        vrect = get_virtual_screen_rect(
            [
                MonitorInfo(0, "Left", Rect(-1920, -120, 1920, 1080), dpi_x=120, dpi_y=120),
                MonitorInfo(1, "Primary", Rect(0, 0, 2560, 1440), dpi_x=96, dpi_y=96, is_primary=True),
                MonitorInfo(2, "Right", Rect(2560, 100, 1920, 1080), dpi_x=144, dpi_y=144),
            ]
        )
        assert vrect == Rect(-1920, -120, 6400, 1560)
        assert normalize_to_sendinput_abs(-5000, -5000, vrect) == (0, 0)
        assert normalize_to_sendinput_abs(99999, 99999, vrect) == (65535, 65535)
        mid_x, mid_y = normalize_to_sendinput_abs(1280, 660, vrect)
        assert 30000 <= mid_x <= 36000
        assert 30000 <= mid_y <= 36000


class TestOverlayWrappingAndModalSizing:
    def test_multiline_highlight_and_long_confirm_modal_expand(self) -> None:
        from PySide6.QtWidgets import QApplication

        from sightline.overlay.overlay_app import SightlineOverlayWindow

        app = QApplication.instance() or QApplication([])
        assert app is not None
        win = SightlineOverlayWindow(virtual_rect=Rect(0, 0, 1280, 720))
        try:
            long_note = (
                "This sidebar controls playback quality, captions, subtitles, and hardware acceleration "
                "settings across your browser profile."
            )
            win.apply_ipc_message(
                {
                    "type": "overlay.draw",
                    "data": {
                        "id": "hl-long",
                        "kind": "highlight",
                        "rect": {"x": 200, "y": 200, "width": 180, "height": 44},
                        "text": long_note,
                        "color": "#22C55E",
                        "duration_ms": 6000,
                    },
                },
                now=10.0,
            )
            hl = win.active_items[0]
            assert hl.placed_card_rect is not None
            assert hl.placed_card_rect.height > 44

            long_reason = (
                "Detected destructive PowerShell command attempting recursive deletion across multiple "
                "directories with elevated flags and forced confirmation bypass."
            )
            long_action = (
                'type "Remove-Item -Path C:\\Users\\colin\\Projects\\Archive -Recurse -Force -Verbose" '
                "submit=true"
            )
            win.apply_ipc_message(
                {
                    "type": "overlay.confirm",
                    "data": {
                        "request_id": "req-long",
                        "title": "Confirm Destructive Shell Command",
                        "action_summary": long_action,
                        "reason": long_reason,
                        "timeout_s": 30.0,
                    },
                },
                now=10.5,
            )
            img = win.render_to_image(now=10.8)
            assert not img.isNull()
            modal = win.confirmation_modal
            assert modal is not None
            assert modal.card_rect.height > 190
            assert modal.approve_rect.bottom <= modal.card_rect.bottom
            assert modal.deny_rect.bottom <= modal.card_rect.bottom
        finally:
            win.close()
            win.deleteLater()


class TestHotkeyHardening:
    def test_ctrl_letter_ascii_control_char_and_ptt_blocks_palette(self) -> None:
        from types import SimpleNamespace

        from sightline.win32.hotkeys import GlobalHotkeyListener

        events: list[str] = []
        listener = GlobalHotkeyListener(
            on_double_esc=lambda: events.append("kill"),
            on_ptt_press=lambda: events.append("ptt_down"),
            on_ptt_release=lambda: events.append("ptt_up"),
            on_palette_trigger=lambda: events.append("palette"),
            ptt_hotkey="ctrl+space",
            palette_hotkey="ctrl+shift+space",
        )
        # Windows pynput reports Ctrl+K as '\x0b' (ASCII 11 -> 'k')
        assert listener._normalize_key(SimpleNamespace(char="\x0b")) == "k"
        assert listener._normalize_key(SimpleNamespace(char="\x01")) == "a"
        assert listener._normalize_key(SimpleNamespace(char="\x1a")) == "z"

        # Pressing Shift while PTT is already active must NOT fire Command Palette
        listener.handle_key_press("ctrl")
        listener.handle_key_press("space")
        listener.handle_key_press("shift")
        listener.handle_key_release("shift")
        listener.handle_key_release("space")
        listener.handle_key_release("ctrl")
        assert events == ["ptt_down", "ptt_up"]

        # Live PTT hotkey update switches chord immediately
        listener.update_ptt_hotkey("alt+f9")
        listener.handle_key_press("ctrl")
        listener.handle_key_press("space")
        listener.handle_key_release("space")
        listener.handle_key_release("ctrl")
        assert events == ["ptt_down", "ptt_up"]

        listener.handle_key_press("alt")
        listener.handle_key_press("f9")
        listener.handle_key_release("f9")
        listener.handle_key_release("alt")
        assert events == ["ptt_down", "ptt_up", "ptt_down", "ptt_up"]



