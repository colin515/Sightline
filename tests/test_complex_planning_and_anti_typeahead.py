"""Tests for complex multi-step enable_thinking auto-selection and confirmation modal 350ms anti-typeahead guard."""

from __future__ import annotations

import time

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from sightline.brain.agent_loop import AgentLoop, NullOverlayBridge, is_complex_multi_step_goal
from sightline.config import SightlineConfig
from sightline.models import OperationMode, Rect
from sightline.overlay.overlay_app import SightlineOverlayWindow
from sightline.simulator import ScriptedLLMClient, SimulatedDesktop, SimWidget


@pytest.mark.parametrize(
    ("goal", "expected"),
    [
        ("Click Settings", False),
        ("Highlight the search bar", False),
        ("Open YouTube Settings", False),
        ("Open Chrome and then search for Sightline and then click the first result", True),
        ("First click Account, then open Settings and enable Dark Mode", True),
        ("Öffne Einstellungen und dann aktiviere den Dunkelmodus", True),
        ("Click #1; type hello; click Save", True),
    ],
)
def test_is_complex_multi_step_goal_classification(goal: str, expected: bool) -> None:
    assert is_complex_multi_step_goal(goal) is expected


@pytest.mark.asyncio
async def test_agent_loop_enables_thinking_on_turn_0_for_complex_chain() -> None:
    desk = SimulatedDesktop(window_title="Browser", process_name="chrome.exe")
    desk.widgets = [
        SimWidget(1, "button", "Settings", Rect(100, 100, 120, 40), on_click=lambda d: setattr(d, "page_name", "settings"))
    ]
    llm = ScriptedLLMClient(['click #1\ndone "Done"\n'])
    agent = AgentLoop(SightlineConfig(telemetry_enabled=False), llm, desk, desk, desk, NullOverlayBridge())

    res = await agent.run(
        "First click Settings, then check dark mode and confirm",
        mode=OperationMode.DRIVE,
    )
    assert res.status == "done"
    assert llm.calls[0]["enable_thinking"] is True


def test_confirmation_modal_anti_typeahead_350ms_guard(qt_app: QApplication) -> None:
    replies: list[tuple[str, bool]] = []
    overlay = SightlineOverlayWindow(
        virtual_rect=Rect(0, 0, 1280, 720),
        on_confirm_response=lambda req_id, ok: replies.append((req_id, ok)),
    )
    now = time.monotonic()
    overlay.apply_ipc_message(
        {
            "type": "overlay.confirm",
            "data": {
                "request_id": "req-guard",
                "title": "Confirm Delete",
                "action_summary": 'click "Delete"',
                "reason": "Permanent action",
                "timeout_s": 30.0,
            },
        },
        now=now,
    )
    # Render once so approve_rect & deny_rect are computed
    overlay.render_to_image(now=now)
    modal = overlay.confirmation_modal
    assert modal is not None

    approve_pt = QPointF(float(modal.approve_rect.center_x), float(modal.approve_rect.center_y))
    ev = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        approve_pt,
        approve_pt,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )

    # Immediate click (< 350ms) must be IGNORED so accidental clicks/typeahead cannot self-approve!
    overlay.mousePressEvent(ev)
    assert replies == []
    assert overlay.confirmation_modal is not None

    # After 350ms guard elapses, clicking Approve resolves cleanly
    modal.created_at = time.monotonic() - 0.5
    overlay.mousePressEvent(ev)
    assert replies == [("req-guard", True)]
    assert overlay.confirmation_modal is None

    overlay.close()
    overlay.deleteLater()
    qt_app.processEvents()
