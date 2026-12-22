"""100% local CPU-only speech-to-text: OpenAI Whisper via faster-whisper with legacy Parakeet support and VAD."""

from __future__ import annotations

import logging
import math
import re
import threading
import time
import wave
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from sightline.config import VoiceConfig

logger = logging.getLogger(__name__)

_ARTIFACT_RE = re.compile(
    r"\[(?:blank_audio|silence|inaudible|music|applause|laughter)\]|\((?:coughing|music|sighs?)\)",
    re.IGNORECASE,
)


def whisper_pack(config: VoiceConfig) -> Path | None:
    """Locate the installer-provisioned CTranslate2 model without network access."""
    path = config.models_dir / f"whisper-{config.whisper_model_size}"
    files = ("model.bin", "config.json", "tokenizer.json", "vocabulary.txt")
    try:
        if all((path / name).is_file() and (path / name).stat().st_size for name in files):
            return path
    except OSError:
        logger.debug("Could not inspect Whisper pack", exc_info=True)
    return None


def parakeet_ready(path: Path) -> bool:
    """A partial download must never count as an installed speech pack."""
    required = ("encoder-model.int8.onnx", "decoder_joint-model.int8.onnx", "config.json", "vocab.txt")
    try:
        return all((path / name).is_file() and (path / name).stat().st_size > 0 for name in required)
    except OSError:
        logger.debug("Could not inspect speech pack", exc_info=True)
        return False


def clean_transcript(text: str) -> str:
    """Remove Whisper/ASR non-speech tags and normalize whitespace."""
    cleaned = _ARTIFACT_RE.sub("", text)
    return " ".join(cleaned.split()).strip()


def rms_dbfs(samples: np.ndarray) -> float:
    """Compute RMS level in dBFS for float32 (-1..1) or int16 audio array."""
    if samples.size == 0:
        return -100.0
    if samples.dtype == np.int16:
        arr = samples.astype(np.float32) / 32768.0
    else:
        arr = samples.astype(np.float32)
    rms = float(np.sqrt(np.mean(np.square(arr))))
    if rms <= 1e-9:
        return -100.0
    return 20.0 * math.log10(rms)


def resample_linear(samples: np.ndarray, src_rate: int, dst_rate: int = 16000) -> np.ndarray:
    """Resample mono float32 audio cleanly to 16 kHz for Parakeet/Whisper."""
    if src_rate <= 0 or dst_rate <= 0:
        raise ValueError(f"Sample rates must be positive (got src={src_rate}, dst={dst_rate})")
    if src_rate == dst_rate or samples.size == 0:
        return samples.astype(np.float32, copy=False)
    duration = samples.size / float(src_rate)
    dst_len = max(1, round(duration * dst_rate))
    x_old = np.linspace(0.0, 1.0, num=samples.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=dst_len, endpoint=False)
    return np.interp(x_new, x_old, samples.astype(np.float32)).astype(np.float32)


def read_wav_mono_float32(path: Path, target_rate: int = 16000) -> tuple[np.ndarray, int]:
    """Load a PCM16 WAV file into mono float32 normalized [-1, 1] at `target_rate` Hz."""
    with wave.open(str(path), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        rate = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    if sampwidth != 2:
        raise ValueError(f"Unsupported WAV sample width: {sampwidth} bytes (expected 16-bit PCM)")
    arr = np.frombuffer(raw, dtype=np.int16)
    f32 = arr.astype(np.float32) / 32768.0
    if channels > 1:
        usable = (f32.size // channels) * channels
        f32 = f32[:usable].reshape(-1, channels).mean(axis=1).astype(np.float32)
    if rate != target_rate:
        f32 = resample_linear(f32, rate, target_rate)
    return (f32, target_rate)


class EnergyVAD:
    """Lightweight adaptive RMS voice-activity detector for silence trimming and speech gating."""

    def __init__(
        self,
        sample_rate: int = 16000,
        threshold_dbfs: float = -42.0,
        frame_ms: int = 30,
        pad_ms: int = 180,
    ) -> None:
        self.sample_rate = sample_rate
        self.threshold_dbfs = threshold_dbfs
        self.frame_samples = max(1, int(sample_rate * frame_ms / 1000))
        self.pad_samples = max(0, int(sample_rate * pad_ms / 1000))

    def has_speech(self, audio: np.ndarray) -> bool:
        """Return True if at least two 30 ms frames exceed the energy speech threshold."""
        if audio.size < self.frame_samples:
            return rms_dbfs(audio) >= self.threshold_dbfs
        voiced = 0
        for start in range(0, audio.size - self.frame_samples + 1, self.frame_samples):
            frame = audio[start : start + self.frame_samples]
            if rms_dbfs(frame) >= self.threshold_dbfs:
                voiced += 1
                if voiced >= 2:
                    return True
        return False

    def trim_silence(self, audio: np.ndarray) -> np.ndarray:
        """Trim leading and trailing silence while preserving `pad_ms` speech margins."""
        if audio.size < self.frame_samples:
            return audio
        first_voiced: int | None = None
        last_voiced: int | None = None
        for start in range(0, audio.size - self.frame_samples + 1, self.frame_samples):
            frame = audio[start : start + self.frame_samples]
            if rms_dbfs(frame) >= self.threshold_dbfs:
                if first_voiced is None:
                    first_voiced = start
                last_voiced = start + self.frame_samples
        if first_voiced is None or last_voiced is None:
            return np.zeros(0, dtype=np.float32)
        s = max(0, first_voiced - self.pad_samples)
        e = min(audio.size, last_voiced + self.pad_samples)
        return audio[s:e]


@dataclass(slots=True)
class TranscriptionResult:
    """Result of a local CPU speech-to-text transcription."""

    text: str
    backend: str
    elapsed_ms: float
    speech_detected: bool = True


class LocalSTTEngine:
    """CPU-only STT engine: Whisper int8 by default, with legacy Parakeet support.

    Strictly uses CPU execution providers so zero VRAM is ever taken from `qwen3.5:9b`.
    """

    def __init__(self, config: VoiceConfig | None = None) -> None:
        self.config = config or VoiceConfig()
        self.vad = EnergyVAD(
            sample_rate=self.config.sample_rate,
            threshold_dbfs=self.config.vad_threshold_dbfs,
        )
        self._lock = threading.Lock()
        self._backend_name: str = "unloaded"
        self._model: Any = None

    @property
    def active_backend(self) -> str:
        return self._backend_name

    def _load_parakeet_onnx(self) -> bool:
        try:
            import onnx_asr  # type: ignore[import-untyped]
            import onnxruntime as ort  # type: ignore[import-untyped]

            sess_opts = ort.SessionOptions()
            sess_opts.intra_op_num_threads = self.config.cpu_threads
            sess_opts.inter_op_num_threads = 1

            local_path = self.config.models_dir / "parakeet-tdt-0.6b-v3"
            kwargs: dict[str, Any] = {
                "providers": ["CPUExecutionProvider"],
                "sess_options": sess_opts,
            }
            if parakeet_ready(local_path):
                self._model = onnx_asr.load_model(
                    self.config.parakeet_model_name,
                    path=str(local_path),
                    quantization="int8",
                    **kwargs,
                )
            else:
                self._model = onnx_asr.load_model(
                    self.config.parakeet_model_name,
                    quantization="int8",
                    **kwargs,
                )
            self._backend_name = "parakeet_onnx_cpu"
            logger.info("Loaded Parakeet TDT 0.6B v3 ONNX on CPU (%d threads)", self.config.cpu_threads)
            return True
        except Exception as exc:
            logger.info("Parakeet ONNX unavailable (%s); will try faster-whisper CPU fallback", exc)
            return False

    def _load_faster_whisper(self) -> bool:
        try:
            from faster_whisper import WhisperModel  # type: ignore[import-untyped]

            download_root = str(self.config.models_dir / "whisper")
            self._model = WhisperModel(
                str(whisper_pack(self.config) or self.config.whisper_model_size),
                device="cpu",
                compute_type="int8",
                cpu_threads=self.config.cpu_threads,
                download_root=download_root,
            )
            self._backend_name = "faster_whisper_cpu_int8"
            logger.info(
                "Loaded faster-whisper (%s, int8 CPU, %d threads)",
                self.config.whisper_model_size,
                self.config.cpu_threads,
            )
            return True
        except Exception as exc:
            logger.warning("faster-whisper CPU fallback unavailable: %s", exc)
            return False

    def load(self, *, allow_download: bool = False) -> str:
        """Load the configured CPU STT backend lazily and thread-safely."""
        with self._lock:
            if self._model is not None:
                return self._backend_name
            pref = self.config.backend.lower()
            if not allow_download:
                ready = parakeet_ready(self.config.models_dir / "parakeet-tdt-0.6b-v3")
                if pref == "faster_whisper" and not whisper_pack(self.config):
                    return self._backend_name
                if pref == "parakeet_onnx" and not ready:
                    return self._backend_name
                if pref == "auto":
                    if whisper_pack(self.config):
                        pref = "faster_whisper"
                    elif ready:
                        pref = "parakeet_onnx"
                    else:
                        return self._backend_name
            if pref == "auto" and whisper_pack(self.config) and self._load_faster_whisper():
                return self._backend_name
            if pref in ("auto", "parakeet_onnx") and self._load_parakeet_onnx():
                return self._backend_name
            if pref in ("auto", "faster_whisper") and self._load_faster_whisper():
                return self._backend_name
            self._backend_name = "unavailable"
            return self._backend_name

    def transcribe_audio(
        self,
        samples: np.ndarray,
        sample_rate: int = 16000,
    ) -> TranscriptionResult:
        """Trim silence with VAD and transcribe mono float32 audio strictly on CPU."""
        t0 = time.perf_counter()
        arr = np.asarray(samples)
        if arr.ndim > 1:
            arr = arr.mean(axis=-1)
        if arr.dtype == np.int16:
            arr = arr.astype(np.float32) / 32768.0
        else:
            arr = arr.astype(np.float32, copy=False)
        audio = resample_linear(arr, sample_rate, self.config.sample_rate)
        if not self.vad.has_speech(audio):
            return TranscriptionResult(
                text="",
                backend=self._backend_name,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                speech_detected=False,
            )

        trimmed = self.vad.trim_silence(audio)
        if trimmed.size < int(self.config.sample_rate * 0.1):
            return TranscriptionResult(
                text="",
                backend=self._backend_name,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                speech_detected=False,
            )

        backend = self.load(allow_download=True)
        if backend == "unavailable" or self._model is None:
            raise RuntimeError(
                "No local CPU STT backend available. Install `onnx-asr` + `onnxruntime` or `faster-whisper`."
            )

        with self._lock:
            if self._backend_name == "parakeet_onnx_cpu":
                # Parakeet TDT Conformer 8x subsampling benefits from 250ms silence margins on short commands
                pad = np.zeros(int(self.config.sample_rate * 0.25), dtype=np.float32)
                padded = np.concatenate([pad, trimmed, pad])
                try:
                    raw = self._model.recognize(padded, sample_rate=self.config.sample_rate)
                    text = raw if isinstance(raw, str) else " ".join(str(x) for x in raw)
                except Exception as exc:
                    if self.config.backend.lower() == "auto" and self._load_faster_whisper():
                        logger.warning(
                            "Parakeet ONNX inference error (%s); fell back to faster-whisper CPU",
                            exc,
                        )
                        segments, _info = self._model.transcribe(
                            trimmed,
                            beam_size=1,
                            vad_filter=False,
                            condition_on_previous_text=False,
                        )
                        text = " ".join(seg.text for seg in segments)
                    else:
                        raise
            else:
                segments, _info = self._model.transcribe(
                    trimmed,
                    beam_size=1,
                    vad_filter=False,
                    condition_on_previous_text=False,
                )
                text = " ".join(seg.text for seg in segments)

        cleaned = clean_transcript(text)
        return TranscriptionResult(
            text=cleaned,
            backend=self._backend_name,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            speech_detected=bool(cleaned),
        )

    def transcribe_wav(self, wav_path: Path) -> TranscriptionResult:
        """Load a WAV file and transcribe it using the CPU-only STT pipeline."""
        audio, sr = read_wav_mono_float32(wav_path, target_rate=self.config.sample_rate)
        return self.transcribe_audio(audio, sample_rate=sr)


class PushToTalkRecorder:
    """Non-blocking microphone recorder triggered by PTT hotkey (fires speculative warm-up on start)."""

    def __init__(
        self,
        config: VoiceConfig,
        on_start: Callable[[], None] | None = None,
        max_record_seconds: float | None = None,
    ) -> None:
        self.config = config
        self._on_start = on_start
        limit_s = config.max_record_seconds if max_record_seconds is None else max_record_seconds
        self._max_samples = max(1600, int(config.sample_rate * max(1.0, limit_s)))
        self._chunks: list[np.ndarray] = []
        self._buffered_samples = 0
        self._stream: Any = None
        self._recording = False
        self._lock = threading.Lock()

    @property
    def is_recording(self) -> bool:
        return self._recording

    def start(self) -> bool:
        with self._lock:
            if self._recording:
                return True
            self._chunks = []
            self._buffered_samples = 0
            try:
                import sounddevice as sd  # type: ignore[import-untyped]

                def _cb(indata: np.ndarray, _frames: int, _time_info: Any, _status: Any) -> None:
                    if not self._lock.acquire(blocking=False):
                        return
                    try:
                        if not self._recording:
                            return
                        mono = indata[:, 0].copy() if indata.ndim > 1 else indata.copy()
                        remaining = self._max_samples - self._buffered_samples
                        if remaining <= 0:
                            return
                        if mono.size > remaining:
                            mono = mono[:remaining]
                        self._chunks.append(mono)
                        self._buffered_samples += int(mono.size)
                    finally:
                        self._lock.release()

                stream = sd.InputStream(
                    samplerate=self.config.sample_rate,
                    channels=1,
                    dtype="float32",
                    callback=_cb,
                )
                self._stream = stream
                self._recording = True
                try:
                    stream.start()
                except Exception:
                    try:
                        stream.close()
                    except Exception:
                        logger.debug("Failed to close InputStream after start error", exc_info=True)
                    raise
            except Exception as exc:
                self._recording = False
                self._stream = None
                logger.warning("Microphone capture failed: %s", exc)
                return False

        if self._on_start is not None:
            try:
                self._on_start()
            except Exception:
                logger.warning("Push-to-talk on_start callback failed", exc_info=True)
        return True

    def stop(self) -> np.ndarray:
        with self._lock:
            self._recording = False
            stream = self._stream
            self._stream = None
            chunks = list(self._chunks)
            self._chunks = []
            self._buffered_samples = 0
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                logger.warning("Audio stream cleanup failed", exc_info=True)
        if not chunks:
            return np.zeros(0, dtype=np.float32)
        samples: np.ndarray = np.concatenate(chunks).astype(np.float32)
        return samples


class SpeechInterrupt:
    """One optional follow-up utterance during a voice task. No audio is written to disk."""

    def __init__(self, config: VoiceConfig) -> None:
        self.config = config
        self.closed = threading.Event()
        self.started = False

    def listen(self, onset: Callable[[], bool], finish: Callable[[np.ndarray], None]) -> None:
        from collections import deque

        rate = self.config.sample_rate
        block = rate * 30 // 1000
        history: deque[np.ndarray] = deque(maxlen=10)
        chunks: list[np.ndarray] = []
        voiced = quiet = 0
        complete = False
        try:
            import sounddevice as sd

            with sd.InputStream(samplerate=rate, channels=1, dtype="float32", blocksize=block) as stream:
                while not self.closed.is_set():
                    data, overflow = stream.read(block)
                    if self.closed.is_set() or overflow:
                        return
                    frame = data[:, 0].copy()
                    loud = rms_dbfs(frame) >= self.config.vad_threshold_dbfs
                    if not self.started:
                        history.append(frame)
                        voiced = voiced + 1 if loud else 0
                        if voiced < 3:
                            continue
                        if not onset():
                            return
                        self.started = True
                        chunks.extend(history)
                    else:
                        chunks.append(frame)
                        quiet = 0 if loud else quiet + 30
                        if quiet >= max(30, self.config.vad_silence_ms):
                            complete = True
                            break
                        if len(chunks) * block >= rate * self.config.max_record_seconds:
                            return  # Never dispatch a truncated command.
        except Exception:
            logger.warning("Voice interruption unavailable", exc_info=True)
        finally:
            if not self.closed.is_set():
                finish(np.concatenate(chunks) if complete else np.empty(0))
