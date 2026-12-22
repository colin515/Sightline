"""Configuration schema and 8 GB VRAM defaults for Sightline."""

from __future__ import annotations

import json
import os
from pathlib import Path

from pydantic import BaseModel, Field

from sightline.models import CoordinateSpace, OperationMode


def default_data_dir() -> Path:
    """Return the per-user Sightline application data directory."""
    if os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            return Path(local_app_data) / "Sightline"
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return Path(xdg) / "sightline"
    return Path.home() / ".sightline"


class OllamaConfig(BaseModel):
    """Local Ollama connection and 8 GB VRAM optimization parameters."""

    base_url: str = "http://127.0.0.1:11434"
    model: str = "qwen3.5:9b"
    temperature: float = 0.1
    recovery_temperature: float = 0.15
    num_ctx: int = 8192
    num_predict: int = 512
    keep_alive: str = "15m"
    timeout_s: float = 120.0
    connect_timeout_s: float = 5.0
    coordinate_space: CoordinateSpace = CoordinateSpace.NORM1000
    expected_kv_cache_type: str = "q4_0"
    expected_num_parallel: int = 1
    expected_max_loaded_models: int = 1


class CaptureConfig(BaseModel):
    """Screen capture and downscaling settings."""

    max_edge: int = 1280
    jpeg_quality: int = 75
    diff_threshold: float = 1.2
    local_crop_radius: int = 48
    local_diff_threshold: float = 1.8
    mask_password_fields: bool = True


class VoiceConfig(BaseModel):
    """CPU-only local speech-to-text configuration."""

    enabled: bool = True
    backend: str = "faster_whisper"  # auto | parakeet_onnx | faster_whisper
    parakeet_model_name: str = "nemo-parakeet-tdt-0.6b-v3"
    whisper_model_size: str = "small"
    cpu_threads: int = Field(default_factory=lambda: min(4, max(1, os.cpu_count() or 4)))
    sample_rate: int = 16000
    ptt_hotkey: str = "ctrl+space"
    interrupt_by_voice: bool = False
    vad_silence_ms: int = 550
    vad_threshold_dbfs: float = -42.0
    max_record_seconds: float = 30.0
    models_dir: Path = Field(default_factory=lambda: default_data_dir() / "models" / "stt")


class SafetyConfig(BaseModel):
    """Hardcoded safety and mode settings."""

    default_mode: OperationMode = OperationMode.GUIDE
    double_esc_window_s: float = 1.0
    confirm_timeout_s: float = 45.0
    max_turns: int = 8
    max_actions_per_turn: int = 6
    max_consecutive_noops: int = 3
    max_typed_chars: int = 2000
    allow_clipboard_paste_threshold: int = 80


class OverlayConfig(BaseModel):
    """PySide6 click-through overlay and IPC settings."""

    host: str = "127.0.0.1"
    port: int = 47821
    default_duration_ms: int = 6000
    accent_color: str = "#54E1BE"
    guide_color: str = "#70CCFF"
    warn_color: str = "#F59E0B"
    danger_color: str = "#EF4444"
    pill_opacity: float = 0.92


class SightlineConfig(BaseModel):
    """Top-level Sightline configuration persisted to config.json."""

    data_dir: Path = Field(default_factory=default_data_dir)
    ollama: OllamaConfig = Field(default_factory=OllamaConfig)
    capture: CaptureConfig = Field(default_factory=CaptureConfig)
    voice: VoiceConfig = Field(default_factory=VoiceConfig)
    safety: SafetyConfig = Field(default_factory=SafetyConfig)
    overlay: OverlayConfig = Field(default_factory=OverlayConfig)
    telemetry_enabled: bool = True
    start_with_windows: bool = False
    onboarding_completed: bool = False

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def config_path(self) -> Path:
        return self.data_dir / "config.json"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.voice.models_dir.mkdir(parents=True, exist_ok=True)

    def save(self, path: Path | None = None) -> Path:
        import uuid

        target = path or self.config_path
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target.parent / f".{target.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
        try:
            tmp_path.write_text(self.model_dump_json(indent=2), encoding="utf-8")
            os.replace(tmp_path, target)
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        return target

    @classmethod
    def load(cls, path: Path | None = None) -> SightlineConfig:
        target = path or (default_data_dir() / "config.json")
        if not target.exists():
            return cls()
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            return cls.model_validate(raw)
        except Exception:
            return cls()
