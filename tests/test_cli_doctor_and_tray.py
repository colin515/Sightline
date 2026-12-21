"""Tests for CLI entrypoints, Doctor diagnostics, Config persistence, and Tray/Onboarding GUI."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from sightline.cli import main as cli_main
from sightline.config import SightlineConfig
from sightline.models import OperationMode, Rect
from sightline.overlay.overlay_app import SightlineOverlayWindow
from sightline.ui.doctor import format_doctor_report, run_doctor
from sightline.ui.tray import (
    OnboardingDoctorDialog,
    SettingsDialog,
    SightlineTrayApp,
    build_sightline_icon,
    export_icon_png,
)


@pytest.fixture(scope="module")
def qt_app() -> QApplication:
    if not os.environ.get("DISPLAY") and not os.environ.get("QT_QPA_PLATFORM"):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    return QApplication(["sightline-ui-test"])


def test_config_save_and_load_roundtrip(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    cfg = SightlineConfig(data_dir=tmp_path)
    cfg.safety.default_mode = OperationMode.DRIVE
    cfg.ollama.model = "qwen3.5:9b"
    cfg.voice.ptt_hotkey = "alt+space"
    cfg.save(cfg_path)

    loaded = SightlineConfig.load(cfg_path)
    assert loaded.safety.default_mode == OperationMode.DRIVE
    assert loaded.voice.ptt_hotkey == "alt+space"
    assert loaded.ollama.expected_kv_cache_type == "q4_0"


@pytest.mark.asyncio
async def test_doctor_offline_report() -> None:
    report = await run_doctor(SightlineConfig(), offline=True)
    assert report.ok is True
    text = format_doctor_report(report)
    assert "Sightline Doctor" in text
    assert "Displays & DPI" in text


def test_cli_doctor_and_simulate_json(capsys: pytest.CaptureFixture[str]) -> None:
    rc_doc = cli_main(["doctor", "--offline", "--json"])
    assert rc_doc == 0
    out = capsys.readouterr().out
    parsed = json.loads(out)
    assert parsed["ok"] is True

    rc_sim = cli_main(["simulate", "--headless", "--json"])
    assert rc_sim == 0
    sim_data = json.loads(capsys.readouterr().out)
    assert sim_data["all_passed"] is True


def test_tray_icon_onboarding_settings_and_guide_demo(qt_app: QApplication, tmp_path: Path) -> None:
    icon = build_sightline_icon(64)
    assert not icon.isNull()
    out_png = export_icon_png(tmp_path / "sightline.png", size=128)
    assert out_png.exists() and out_png.stat().st_size > 200

    cfg = SightlineConfig(data_dir=tmp_path)
    overlay = SightlineOverlayWindow(virtual_rect=Rect(0, 0, 1280, 720))
    tray = SightlineTrayApp(cfg, overlay)
    tray.set_mode(OperationMode.DRY_RUN)
    tray.trigger_guide_demo()
    assert len(overlay.active_items) == 2

    dlg = OnboardingDoctorDialog(cfg, on_test_guide=tray.trigger_guide_demo)
    assert "Sightline" in dlg.windowTitle()
    dlg.close()

    sdlg = SettingsDialog(cfg)
    assert sdlg.model_edit.text() == "qwen3.5:9b"
    sdlg.close()
    overlay.close()
