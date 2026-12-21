"""Targeted edge-case tests for DiffVerifier, OverlayIPC error paths, and Parser corner cases."""

from __future__ import annotations

import asyncio

import pytest
from PIL import Image

from sightline.brain.capture import encode_frame
from sightline.brain.diff_verifier import DiffVerifier
from sightline.brain.parser import ParseError, parse_line
from sightline.brain.uia_tree import compute_tree_hash
from sightline.config import CaptureConfig
from sightline.models import (
    ActionCommand,
    MonitorInfo,
    Rect,
    UIElement,
    UISnapshot,
)
from sightline.overlay.protocol import OverlayIPCClient, OverlayIPCServer


def _make_frame(rgb: tuple[int, int, int], frame_id: int = 1):
    mon = MonitorInfo(0, "Primary", Rect(0, 0, 1280, 720), is_primary=True)
    img = Image.new("RGB", (1280, 720), rgb)
    return encode_frame(img, mon, CaptureConfig(max_edge=1280), frame_id=frame_id)


def test_diff_verifier_detects_selected_not_opened_double_click() -> None:
    verifier = DiffVerifier()
    mon = MonitorInfo(0, "Primary", Rect(0, 0, 1280, 720), is_primary=True)
    img_a = Image.new("RGB", (1280, 720), (30, 30, 40))
    img_b = img_a.copy()
    # Tiny subtle highlight (e.g. selection outline) with global diff < 1.2 and local diff < 8.0
    for x in range(200, 220):
        img_b.putpixel((x, 200), (48, 52, 70))

    fa = encode_frame(img_a, mon, CaptureConfig(), frame_id=1)
    fb = encode_frame(img_b, mon, CaptureConfig(), frame_id=2, prev_thumb=fa.thumbnail_gray)
    el = UIElement(1, "listitem", "report.pdf", Rect(180, 180, 180, 36))
    snap = UISnapshot(elements=(el,), foreground_window="Explorer", tree_hash=compute_tree_hash((el,), "Explorer"))

    res = verifier.verify(
        command=ActionCommand("double_click", {"element_id": 1}, "double_click #1"),
        frame_before=fa,
        frame_after=fb,
        uia_before=snap,
        uia_after=snap,
        target_point_physical=el.rect.center,
        target_element_before=el,
    )
    assert res.verified is False
    assert res.escalate_thinking is True


def test_diff_verifier_detects_type_focus_loss() -> None:
    verifier = DiffVerifier()
    fa = _make_frame((25, 25, 35), 1)
    fb = _make_frame((25, 25, 35), 2)
    el = UIElement(1, "edit", "Username", Rect(100, 100, 220, 36), value="", focused=False)
    snap = UISnapshot(elements=(el,), foreground_window="Login", tree_hash=compute_tree_hash((el,), "Login"))

    res = verifier.verify(
        command=ActionCommand("type", {"text": "colin", "submit": False, "target_id": 1}, 'type "colin" target=#1'),
        frame_before=fa,
        frame_after=fb,
        uia_before=snap,
        uia_after=snap,
        target_point_physical=el.rect.center,
        target_element_before=el,
    )
    assert res.verified is False
    assert res.escalate_thinking is True
    assert "did not appear" in res.suggested_recovery.lower()


def test_parser_rejects_invalid_arguments_cleanly() -> None:
    bad_lines = [
        "click",
        "click abc def",
        "double_click onlyone",
        "type",
        "hotkey",
        "hotkey a+b+c+d+e+f",
        "scroll diagonally 5",
        "scroll down lots",
        "focus",
        "draw_box",
        "draw_box 1 2 3",
        "draw_arrow #1",
        "draw_arrow a b c d",
        "callout #1",
        "wait nope",
    ]
    for line in bad_lines:
        res = parse_line(line)
        assert isinstance(res, ParseError), f"Expected ParseError for {line!r}, got {res!r}"


@pytest.mark.asyncio
async def test_overlay_ipc_rejects_non_loopback_and_handles_invalid_token_and_timeout() -> None:
    with pytest.raises(ValueError, match="loopback"):
        OverlayIPCServer(on_message=lambda _m: None, host="0.0.0.0", port=0)

    received: list[dict] = []
    srv = OverlayIPCServer(on_message=lambda m: received.append(m), host="127.0.0.1", port=0)
    port = await srv.start()

    bad_client = OverlayIPCClient(host="127.0.0.1", port=port, auth_token="wrong-token")
    assert await bad_client.connect() is True
    await bad_client.clear_overlays()
    await asyncio.sleep(0.05)
    assert received == []  # Invalid auth token must be rejected!
    await bad_client.close()

    # Valid client confirmation timeout fails closed (returns False)
    stop_reasons: list[str] = []
    modes: list[str] = []
    good_client = OverlayIPCClient(
        host="127.0.0.1",
        port=port,
        auth_token=srv.auth_token,
        on_stop=stop_reasons.append,
        on_mode_change=modes.append,
    )
    assert await good_client.connect() is True
    await srv.broadcast({"type": "control.stop", "data": {"reason": "pill_button"}})
    await srv.broadcast({"type": "control.mode", "data": {"mode": "drive"}})
    await asyncio.sleep(0.05)
    assert stop_reasons == ["pill_button"]
    assert modes == ["drive"]

    approved = await good_client.request_confirmation("Title", "Summary", "Reason", timeout_s=0.05)
    assert approved is False
    await good_client.close()
    await srv.stop()
