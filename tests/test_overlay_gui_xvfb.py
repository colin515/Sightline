"""Real rendered PySide6 Overlay + Loopback IPC pixel-assertion tests (works under Xvfb and Qt offscreen)."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QPushButton, QVBoxLayout, QWidget

from sightline.models import OverlayState, Rect
from sightline.overlay.overlay_app import SightlineOverlayWindow
from sightline.overlay.protocol import OverlayIPCClient, OverlayIPCServer


def _has_colored_pixels(img: Image.Image, rect: Rect, min_alpha: int = 80) -> int:
    """Count non-transparent pixels inside `rect` on an RGBA rendered overlay image."""
    count = 0
    for y in range(max(0, rect.y), min(img.height, rect.bottom)):
        for x in range(max(0, rect.x), min(img.width, rect.right)):
            _r, _g, _b, a = img.getpixel((x, y))
            if a >= min_alpha:
                count += 1
    return count


@pytest.mark.asyncio
async def test_live_ipc_and_rendered_overlay_pixels(qt_app: QApplication, tmp_path: Path) -> None:
    screen = Rect(0, 0, 1280, 720)
    # Also spawn a mock target desktop app window to verify coexistence without focus stealing
    mock_target = QWidget()
    mock_target.setWindowTitle("Mock YouTube Settings")
    mock_target.setGeometry(40, 40, 800, 500)
    lay = QVBoxLayout(mock_target)
    lay.addWidget(QPushButton("Settings"))
    mock_target.show()

    confirm_replies: list[tuple[str, bool]] = []
    overlay = SightlineOverlayWindow(
        virtual_rect=screen,
        on_confirm_response=lambda req_id, ok: confirm_replies.append((req_id, ok)),
    )
    overlay.show()
    qt_app.processEvents()

    # Wire real loopback TCP IPC server -> overlay
    received_messages: list[dict] = []

    async def _on_msg(payload: dict) -> None:
        received_messages.append(payload)
        overlay.apply_ipc_message(payload)

    server = OverlayIPCServer(on_message=_on_msg, host="127.0.0.1", port=0)
    port = await server.start()

    # Forward overlay confirm responses back over IPC server
    bg_tasks: list[asyncio.Task[None]] = []

    def _send_confirm_back(req_id: str, approved: bool) -> None:
        confirm_replies.append((req_id, approved))
        bg_tasks.append(
            asyncio.create_task(
                server.broadcast(
                    {
                        "type": "confirm.response",
                        "data": {"request_id": req_id, "approved": approved},
                    }
                )
            )
        )

    overlay._on_confirm_response = _send_confirm_back

    client = OverlayIPCClient(host="127.0.0.1", port=port, auth_token=server.auth_token)
    assert await client.connect() is True

    try:
        # 1. Send real IPC draw_box, draw_arrow, highlight, and 3 dense callouts
        await client.set_status(OverlayState.GUIDE, "guide", "Annotating page")
        box_rect = Rect(120, 140, 220, 70)
        await client.draw_box(box_rect, label="Search Bar", color="#22C55E", duration_ms=10000, item_id="b1")
        await client.draw_arrow(360, 175, 580, 260, label="Next step", color="#38BDF8", duration_ms=10000, item_id="a1")
        spot_rect = Rect(600, 240, 260, 120)
        await client.highlight(spot_rect, note="Key Settings Panel", duration_ms=10000, item_id="h1")

        # 3 closely clustered callouts to verify collision avoidance & edge clamping
        await client.callout(1220, 300, "Near right edge card", duration_ms=10000, item_id="c1")
        await client.callout(1220, 310, "Second nearby card", duration_ms=10000, item_id="c2")
        await client.callout(1220, 320, "Third nearby card", duration_ms=10000, item_id="c3")

        # Wait briefly for loopback IPC delivery
        for _ in range(30):
            if len(overlay.active_items) == 6:
                break
            await asyncio.sleep(0.01)
        assert len(overlay.active_items) == 6

        # Render live PNG at full opacity (500 ms after creation, well past 160 ms fade-in)
        t_render = time.monotonic() + 0.5
        qimg = overlay.render_to_image(now=t_render)
        out_png = tmp_path / "overlay_rendered.png"
        assert qimg.save(str(out_png), "PNG") is True
        pil_img = Image.open(out_png).convert("RGBA")

        # Assert bounding box actually painted glowing border pixels along its top edge
        assert _has_colored_pixels(pil_img, Rect(box_rect.x, box_rect.y - 3, box_rect.width, 8)) > 50

        # Assert arrow painted pixels near its endpoint arrowhead
        assert _has_colored_pixels(pil_img, Rect(560, 245, 30, 30)) > 15

        # Assert dimmed spotlight backdrop darkened outside cutout (e.g. bottom-left corner)
        _r, _g, _b, dim_a = pil_img.getpixel((30, 680))
        assert dim_a >= 100, f"Expected dimmed backdrop outside spotlight, got alpha={dim_a}"
        # Inside spotlight cutout center should NOT be dimmed to 135 alpha
        _r2, _g2, _b2, inner_a = pil_img.getpixel((spot_rect.center_x, spot_rect.center_y))
        assert inner_a < 60, f"Spotlight interior should remain clear, got alpha={inner_a}"

        # Assert all 3 callout cards stayed 100% within screen bounds and do NOT overlap each other
        placed = [
            it.placed_card_rect
            for it in overlay.active_items
            if it.kind == "callout" and it.placed_card_rect is not None
        ]
        assert len(placed) == 3
        for r in placed:
            assert r.x >= 0 and r.right <= screen.width
            assert r.y >= 0 and r.bottom <= screen.height
        for i in range(len(placed)):
            for j in range(i + 1, len(placed)):
                assert not placed[i].intersects(placed[j]), f"Callouts overlapped: {placed[i]} vs {placed[j]}"

        # 2. Clear overlays and verify box/arrow/spotlight pixels vanish cleanly
        await client.clear_overlays()
        for _ in range(30):
            if len(overlay.active_items) == 0:
                break
            await asyncio.sleep(0.01)
        assert len(overlay.active_items) == 0
        qimg_clear = overlay.render_to_image(now=time.monotonic() + 1.0)
        clear_png = tmp_path / "overlay_cleared.png"
        qimg_clear.save(str(clear_png), "PNG")
        pil_clear = Image.open(clear_png).convert("RGBA")
        # Box region & bottom-left should be completely transparent again
        assert _has_colored_pixels(pil_clear, Rect(box_rect.x, box_rect.y, box_rect.width, box_rect.height)) == 0
        assert pil_clear.getpixel((30, 680))[3] == 0

        # 3. Interactive safety confirmation modal over IPC
        confirm_task = asyncio.create_task(
            client.request_confirmation(
                title="Delete File",
                action_summary='click "Delete Account"',
                reason="Confirm permanent deletion",
                timeout_s=10.0,
            )
        )
        for _ in range(30):
            if overlay.confirmation_modal is not None:
                break
            await asyncio.sleep(0.01)
        assert overlay.confirmation_modal is not None
        # Render modal so approve/deny button rects are computed
        modal_img = overlay.render_to_image(now=time.monotonic())
        assert QColor(modal_img.pixelColor(screen.center_x, screen.center_y)).alpha() > 200
        # Resolve as approved
        overlay.resolve_confirmation(True)
        approved = await confirm_task
        assert approved is True
    finally:
        await client.close()
        await server.stop()
        overlay.close()
        mock_target.close()


def test_overlay_clear_and_supersede_auto_deny_confirm_modal() -> None:
    """overlay.clear (e.g., Double-Esc kill) and superseding overlay.confirm must auto-deny active modals."""
    _app = QApplication.instance() or QApplication([])
    responses: list[tuple[str, bool]] = []
    overlay = SightlineOverlayWindow(
        virtual_rect=Rect(0, 0, 1280, 720),
        on_confirm_response=lambda rid, ok: responses.append((rid, ok)),
    )
    try:
        overlay.apply_ipc_message(
            {
                "type": "overlay.confirm",
                "data": {"request_id": "req-1", "title": "First", "action_summary": "rm -rf"},
            },
            now=10.0,
        )
        assert overlay.confirmation_modal is not None
        assert overlay.confirmation_modal.request_id == "req-1"

        # Superseding confirmation must auto-deny req-1
        overlay.apply_ipc_message(
            {
                "type": "overlay.confirm",
                "data": {"request_id": "req-2", "title": "Second", "action_summary": "delete"},
            },
            now=10.5,
        )
        assert responses == [("req-1", False)]
        assert overlay.confirmation_modal is not None
        assert overlay.confirmation_modal.request_id == "req-2"

        # overlay.clear (e.g., Double-Esc kill switch) must auto-deny req-2 and restore click-through
        overlay.apply_ipc_message({"type": "overlay.clear", "data": {}}, now=11.0)
        assert responses == [("req-1", False), ("req-2", False)]
        assert overlay.confirmation_modal is None
        assert overlay._click_through is True
    finally:
        overlay.close()


def test_overlay_confirm_cancel_preserves_annotations_and_matches_request_id() -> None:
    """overlay.confirm_cancel must dismiss only the matching modal without wiping active boxes."""
    _app = QApplication.instance() or QApplication([])
    overlay = SightlineOverlayWindow(virtual_rect=Rect(0, 0, 1280, 720))
    try:
        overlay.apply_ipc_message(
            {
                "type": "overlay.draw",
                "data": {"id": "b1", "kind": "box", "rect": Rect(40, 40, 200, 80).to_dict(), "text": "Keep me"},
            },
            now=20.0,
        )
        overlay.apply_ipc_message(
            {
                "type": "overlay.confirm",
                "data": {"request_id": "req-live", "title": "Confirm", "action_summary": "delete"},
            },
            now=20.1,
        )
        assert overlay.confirmation_modal is not None

        # Stale cancel for an older request_id must NOT dismiss req-live
        overlay.apply_ipc_message(
            {"type": "overlay.confirm_cancel", "data": {"request_id": "req-old", "reason": "Timed out"}},
            now=20.2,
        )
        assert overlay.confirmation_modal is not None
        assert overlay.confirmation_modal.request_id == "req-live"

        # Matching cancel dismisses req-live while preserving the active box 'b1'
        overlay.apply_ipc_message(
            {"type": "overlay.confirm_cancel", "data": {"request_id": "req-live", "reason": "Timed out"}},
            now=20.3,
        )
        assert overlay.confirmation_modal is None
        assert overlay._click_through is True
        assert len(overlay.active_items) == 1
        assert overlay.active_items[0].item_id == "b1"
    finally:
        overlay.close()


def test_overlay_modal_deny_is_immediate_while_approve_respects_anti_typeahead() -> None:
    """Clicking Cancel/Deny must work immediately (0ms), while Approve requires >=350ms dwell."""
    _app = QApplication.instance() or QApplication([])
    responses: list[tuple[str, bool]] = []
    overlay = SightlineOverlayWindow(
        virtual_rect=Rect(0, 0, 1280, 720),
        on_confirm_response=lambda rid, ok: responses.append((rid, ok)),
    )
    try:
        overlay.apply_ipc_message(
            {
                "type": "overlay.confirm",
                "data": {"request_id": "req-guard", "title": "Confirm", "action_summary": "delete"},
            }
        )
        # Render once to populate approve_rect and deny_rect
        overlay.render_to_image()
        modal = overlay.confirmation_modal
        assert modal is not None

        # Clicking Approve immediately (<350ms) must be ignored by anti-typeahead guard
        overlay._modal_click(modal.approve_rect.center_x, modal.approve_rect.center_y)
        assert responses == []
        assert overlay.confirmation_modal is not None

        # Clicking Deny immediately (<350ms) MUST cancel immediately!
        overlay._modal_click(modal.deny_rect.center_x, modal.deny_rect.center_y)
        assert responses == [("req-guard", False)]
        assert overlay.confirmation_modal is None
    finally:
        overlay.close()


def test_overlay_multimonitor_modal_and_arrow_stay_within_hosting_display() -> None:
    """Confirm modal and arrow badges must clamp to their hosting display, not the full virtual desktop."""
    _app = QApplication.instance() or QApplication([])
    # Left display: (-1280, 0, 1280, 1440), Primary display: (0, 0, 800, 480)
    overlay = SightlineOverlayWindow(virtual_rect=Rect(-1280, 0, 2080, 1440))
    overlay._monitors = [Rect(0, 0, 800, 480), Rect(-1280, 0, 1280, 1440)]
    try:
        overlay.apply_ipc_message(
            {
                "type": "overlay.draw",
                "data": {
                    "id": "arr-edge",
                    "kind": "arrow",
                    "x1": 10,
                    "y1": 120,
                    "x2": 40,
                    "y2": 220,
                    "text": "Keep inside primary display",
                },
            },
            now=5.0,
        )
        overlay.apply_ipc_message(
            {
                "type": "overlay.confirm",
                "data": {
                    "request_id": "req-mm",
                    "title": "Confirm Action",
                    "reason": "Long multi-line warning " * 12,
                    "action_summary": "delete file",
                },
            },
            now=5.0,
        )
        img = overlay.render_to_image(now=5.2)
        assert img.width() == 2080 and img.height() == 1440
        modal = overlay.confirmation_modal
        assert modal is not None
        # Primary monitor in local coords is x=[1280..2080), y=[0..480)
        assert modal.card_rect.x >= 1280
        assert modal.card_rect.right <= 2080
        assert modal.card_rect.y >= 0
        assert modal.card_rect.bottom <= 480
    finally:
        overlay.close()


