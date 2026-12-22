"""Tests for CPU-only local STT utilities, EnergyVAD, WAV loading, and transcription pipeline."""

from __future__ import annotations

import math
import wave
from pathlib import Path

import numpy as np

from sightline.config import VoiceConfig
from sightline.voice.stt import (
    EnergyVAD,
    LocalSTTEngine,
    clean_transcript,
    read_wav_mono_float32,
    resample_linear,
    rms_dbfs,
)


def _write_test_wav(path: Path, samples: np.ndarray, sample_rate: int = 16000) -> Path:
    pcm16 = np.clip(samples * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())
    return path


def test_clean_transcript_removes_non_speech_tags() -> None:
    assert clean_transcript("  [BLANK_AUDIO]  open settings  (music)  ") == "open settings"
    assert clean_transcript("[SILENCE]") == ""


def test_vad_detects_speech_and_trims_silence(tmp_path: Path) -> None:
    sr = 16000
    silence = np.zeros(int(sr * 0.6), dtype=np.float32)
    t = np.linspace(0.0, 0.5, int(sr * 0.5), endpoint=False, dtype=np.float32)
    tone = (0.25 * np.sin(2.0 * math.pi * 440.0 * t)).astype(np.float32)
    combined = np.concatenate([silence, tone, silence])

    vad = EnergyVAD(sample_rate=sr, threshold_dbfs=-35.0)
    assert vad.has_speech(silence) is False
    assert vad.has_speech(combined) is True
    trimmed = vad.trim_silence(combined)
    assert 0.5 * sr <= trimmed.size < combined.size
    assert rms_dbfs(tone) > -20.0

    # Roundtrip WAV read + resampling from 24 kHz -> 16 kHz
    wav_path = _write_test_wav(tmp_path / "sample_24k.wav", combined, sample_rate=24000)
    loaded, out_sr = read_wav_mono_float32(wav_path, target_rate=16000)
    assert out_sr == 16000
    assert abs(loaded.size - round(combined.size * 16000 / 24000)) <= 2


def test_stt_engine_skips_model_load_on_pure_silence() -> None:
    engine = LocalSTTEngine(VoiceConfig(backend="auto"))
    silent = np.zeros(16000, dtype=np.float32)
    res = engine.transcribe_audio(silent, sample_rate=16000)
    assert res.speech_detected is False
    assert res.text == ""
    assert engine.active_backend == "unloaded"


def test_resample_linear_preserves_empty_and_same_rate() -> None:
    empty = np.zeros(0, dtype=np.float32)
    assert resample_linear(empty, 48000, 16000).size == 0
    arr = np.ones(100, dtype=np.float32)
    assert resample_linear(arr, 16000, 16000).size == 100


def test_stt_artifact_only_transcript_sets_speech_detected_false() -> None:
    import types

    engine = LocalSTTEngine(VoiceConfig(backend="parakeet_onnx"))
    engine._backend_name = "parakeet_onnx_cpu"
    engine._model = types.SimpleNamespace(recognize=lambda _audio, sample_rate=16000: "[BLANK_AUDIO] (coughing)")

    t = np.linspace(0, 0.5, 8000, endpoint=False, dtype=np.float32)
    loud = 0.25 * np.sin(2 * np.pi * 440.0 * t).astype(np.float32)
    res = engine.transcribe_audio(loud, sample_rate=16000)
    assert res.text == ""
    assert res.speech_detected is False


def test_ptt_recorder_closes_stream_on_start_error(monkeypatch) -> None:
    import sys
    import types

    from sightline.voice.stt import PushToTalkRecorder

    closed = {"count": 0}

    class _FailingStream:
        def __init__(self, **_kwargs):
            pass

        def start(self) -> None:
            raise OSError("WASAPI device busy")

        def close(self) -> None:
            closed["count"] += 1

    monkeypatch.setitem(sys.modules, "sounddevice", types.SimpleNamespace(InputStream=_FailingStream))
    rec = PushToTalkRecorder(VoiceConfig())
    assert rec.start() is False
    assert rec.is_recording is False
    assert closed["count"] == 1

