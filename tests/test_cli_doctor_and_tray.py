"""Tests for CLI entrypoints, Doctor diagnostics, Config persistence, and Tray/Onboarding GUI."""

from __future__ import annotations

import json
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
    dlg.deleteLater()

    sdlg = SettingsDialog(cfg)
    assert sdlg.model_edit.text() == "qwen3.5:9b"
    sdlg.close()
    sdlg.deleteLater()

    tray.tray.hide()
    tray.tray.deleteLater()
    overlay.close()
    overlay.deleteLater()
    qt_app.processEvents()


def test_tray_guide_demo_centers_on_primary_physical_monitor_and_palette_reentrancy(
    qt_app: QApplication, tmp_path: Path
) -> None:
    from sightline.ui.tray import CommandPaletteDialog

    cfg = SightlineConfig(data_dir=tmp_path)
    # Multi-monitor virtual desktop spanning left (-1920..0) + primary (0..2560)
    overlay = SightlineOverlayWindow(virtual_rect=Rect(-1920, 0, 4480, 1440))
    overlay._monitors = [Rect(0, 0, 2560, 1440), Rect(-1920, 0, 1920, 1080)]
    tray = SightlineTrayApp(cfg, overlay)
    try:
        tray.trigger_guide_demo()
        demo_box = next(it for it in overlay.active_items if it.item_id == "demo-box")
        assert demo_box.rect is not None
        # Must center on primary monitor (1280, 720), NOT on the bezel split (320, 720)!
        assert demo_box.rect.center_x == 1280
        assert demo_box.rect.center_y == 720

        # Re-entrancy guard: if a palette is already active, show_command_palette focuses it without stacking
        existing = CommandPaletteDialog(OperationMode.GUIDE)
        tray._active_palette = existing
        tray.show_command_palette()
        assert tray._active_palette is existing
        existing.close()
        existing.deleteLater()
        tray._active_palette = None
    finally:
        tray._state_timer.stop()
        tray.tray.hide()
        tray.tray.deleteLater()
        overlay.close()
        overlay.deleteLater()
        qt_app.processEvents()


@pytest.mark.asyncio
async def test_settings_dialog_copy_defers_safely_in_active_async_loop(
    qt_app: QApplication, tmp_path: Path
) -> None:
    cfg = SightlineConfig(data_dir=tmp_path)
    sdlg = SettingsDialog(cfg)
    try:
        sdlg._copy()
        assert "deferred" in sdlg.diag_label.text().lower()
    finally:
        sdlg.close()
        sdlg.deleteLater()
        qt_app.processEvents()

