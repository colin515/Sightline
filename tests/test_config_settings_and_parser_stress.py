"""Tests for atomic SightlineConfig save/load recovery, SettingsDialog VRAM monitor, and 1-char-chunk StreamingLineParser stress."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from sightline.brain.parser import StreamingLineParser
from sightline.config import SightlineConfig
from sightline.models import ActionCommand, OperationMode
from sightline.ui import tray


def test_config_atomic_save_load_and_corrupt_recovery(tmp_path: Path) -> None:
    cfg = SightlineConfig(data_dir=tmp_path)
    cfg.ollama.model = "qwen3.5:9b"
    cfg.safety.default_mode = OperationMode.DRIVE
    cfg.voice.ptt_hotkey = "alt+space"
    saved = cfg.save()

    assert saved.exists()
    assert not saved.with_suffix(".json.tmp").exists()

    loaded = SightlineConfig.load(saved)
    assert loaded.safety.default_mode == OperationMode.DRIVE
    assert loaded.voice.ptt_hotkey == "alt+space"

    # Corrupt JSON gracefully falls back to safe default config (Guide mode)
    saved.write_text("{corrupt json!!!", encoding="utf-8")
    recovered = SightlineConfig.load(saved)
    assert recovered.safety.default_mode == OperationMode.GUIDE
    assert recovered.ollama.model == "qwen3.5:9b"


def test_settings_dialog_save_and_live_vram_residency_display(
    qt_app: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sightline.ui.doctor import DiagnosticCheck, DoctorReport

    cfg = SightlineConfig(data_dir=tmp_path)
    dlg = tray.SettingsDialog(cfg)
    try:
        async def _fake_doctor(_c: Any, offline: bool = False) -> DoctorReport:
            return DoctorReport(
                version="0.1.0",
                os_info="Windows 11",
                python_version="3.12",
                gpu_name="NVIDIA GeForce RTX 3060 Ti",
                gpu_vram_mb=8192,
                checks=[
                    DiagnosticCheck(
                        name="Local Model (qwen3.5:9b)",
                        status="ok",
                        detail="Installed — 100% VRAM resident (6800 MB)",
                    )
                ],
            )

        monkeypatch.setattr(tray, "run_doctor", _fake_doctor)
        dlg.refresh_vram_status(offline=False)
        lbl = dlg.vram_label.text()
        assert "RTX 3060 Ti" in lbl
        assert "100% VRAM resident" in lbl
        assert "q4_0" in lbl

        # Update fields and save atomically
        dlg.mode_box.setCurrentText("background")
        dlg.model_edit.setText("qwen3.5:9b")
        dlg.hotkey_edit.setText("ctrl+alt+space")
        dlg._save()
        assert cfg.safety.default_mode == OperationMode.BACKGROUND
        assert cfg.voice.ptt_hotkey == "ctrl+alt+space"
        reloaded = SightlineConfig.load(cfg.config_path)
        assert reloaded.safety.default_mode == OperationMode.BACKGROUND
    finally:
        dlg.close()
        dlg.deleteLater()
        qt_app.processEvents()


def test_streaming_parser_1_char_chunk_think_blocks_and_multiline_actions() -> None:
    stream = (
        "<think>\n"
        "The user wants to search YouTube.\n"
        "First click #3, then type with submit=true.\n"
        "Never emit click #99 inside thinking!\n"
        "</think>\n"
        "click #3\n"
        'type "lofi hip hop" submit=true target=#3\n'
        'done "Searched for lofi hip hop"\n'
    )
    parser = StreamingLineParser()
    emitted: list[ActionCommand] = []
    for ch in stream:
        emitted.extend(parser.feed(ch))
    emitted.extend(parser.flush(truncated=False))

    assert [c.verb for c in emitted] == ["click", "type", "done"]
    assert emitted[0].args["element_id"] == 3
    assert emitted[1].args["text"] == "lofi hip hop"
    assert emitted[1].args["submit"] is True
    assert emitted[1].args["target_id"] == 3
    assert emitted[2].args["text"] == "Searched for lofi hip hop"


def test_streaming_parser_case_insensitive_think_tags_1_char_chunks() -> None:
    stream = (
        "<THINK>internal uppercase reasoning\nclick #999\n</THINK>\n"
        "click #2\n"
        "<Think>mixed case reasoning</Think>"
        'done "All set"\n'
    )
    parser = StreamingLineParser()
    emitted: list[ActionCommand] = []
    for ch in stream:
        emitted.extend(parser.feed(ch))
    emitted.extend(parser.flush(truncated=False))

    assert [c.verb for c in emitted] == ["click", "done"]
    assert emitted[0].args["element_id"] == 2
    assert emitted[1].args["text"] == "All set"
