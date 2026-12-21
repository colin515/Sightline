"""Tests for DesktopRuntime, QtDirectOverlayBridge, CommandPaletteDialog, and Ollama crash auto-recovery."""

from __future__ import annotations

import time

import pytest
from PySide6.QtWidgets import QApplication

from sightline.brain.ollama_client import OllamaClient, OllamaError
from sightline.config import OllamaConfig, SightlineConfig
from sightline.models import OperationMode, Rect
from sightline.overlay.overlay_app import SightlineOverlayWindow
from sightline.overlay.qt_bridge import QtDirectOverlayBridge
from sightline.runtime import DesktopRuntime
from sightline.simulator import ScriptedLLMClient, SimulatedDesktop, SimWidget
from sightline.ui.tray import CommandPaletteDialog


def test_desktop_runtime_with_qt_direct_bridge_and_kill_switch(qt_app: QApplication) -> None:
    overlay = SightlineOverlayWindow(virtual_rect=Rect(0, 0, 1280, 720))
    bridge = QtDirectOverlayBridge(overlay)

    desk = SimulatedDesktop(window_title="Docs - Chrome", process_name="chrome.exe")
    desk.widgets = [SimWidget(1, "button", "Search", Rect(200, 100, 180, 42))]
    llm = ScriptedLLMClient(
        ['draw_box #1 "Search Button" green 5000\ncallout #1 "Click here to search"\ndone "Annotated"\n']
    )

    cfg = SightlineConfig(telemetry_enabled=False)
    runtime = DesktopRuntime(
        config=cfg,
        overlay=bridge,
        llm=llm,
        capturer=desk,
        uia=desk,
        driver=desk,
    )
    runtime.start()
    try:
        fut = runtime.submit_text_goal("Highlight the search button", mode=OperationMode.GUIDE)
        res = fut.result(timeout=5.0)
        assert res.status == "done"

        # Pump Qt events so queued signals paint onto SightlineOverlayWindow
        for _ in range(10):
            qt_app.processEvents()
            if len(overlay.active_items) >= 2:
                break
            time.sleep(0.01)
        assert len(overlay.active_items) == 2

        # Trigger kill switch -> clears overlay items
        runtime.trigger_kill("Test stop")
        for _ in range(10):
            qt_app.processEvents()
            if len(overlay.active_items) == 0:
                break
            time.sleep(0.01)
        assert len(overlay.active_items) == 0
    finally:
        runtime.stop()
        overlay.close()
        overlay.deleteLater()
        qt_app.processEvents()


def test_command_palette_dialog(qt_app: QApplication) -> None:
    dlg = CommandPaletteDialog(OperationMode.GUIDE)
    dlg.input_edit.setText("  Highlight the address bar  ")
    assert dlg.command_text == "Highlight the address bar"
    dlg.close()
    dlg.deleteLater()
    qt_app.processEvents()


@pytest.mark.asyncio
async def test_ollama_connect_error_invokes_crash_recovery(monkeypatch: pytest.MonkeyPatch) -> None:
    # Point at an unused loopback port so httpx raises ConnectError
    client = OllamaClient(
        OllamaConfig(base_url="http://127.0.0.1:19", connect_timeout_s=0.3),
        auto_restart=True,
    )
    restart_called: list[bool] = []

    async def _fake_restart(wait_s: float = 8.0) -> bool:
        restart_called.append(True)
        return False

    monkeypatch.setattr(client, "try_restart_ollama", _fake_restart)
    try:
        with pytest.raises(OllamaError):
            async for _ in client.stream_chat("sys", "hi"):
                pass
        assert restart_called == [True]
    finally:
        await client.aclose()


def test_overlay_cubic_out_easing_curve() -> None:
    from sightline.overlay.overlay_app import OverlayItem

    item = OverlayItem(item_id="e1", kind="box", created_at=100.0, duration_ms=2000)
    assert item.opacity(99.9) == 0.0
    # At 50% of 160ms fade-in (80ms), cubic-out is 1 - 0.5^3 = 0.875 (snappier than linear 0.5)
    assert abs(item.opacity(100.08) - 0.875) < 0.01
    assert item.opacity(100.5) == 1.0
    assert item.opacity(102.1) == 0.0
