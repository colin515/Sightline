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


def test_diff_verifier_resolves_renumbered_search_target_by_runtime_id_and_geometry() -> None:
    """Clicking & typing into #2 re-sorts it to #1 in uia_after; DiffVerifier must still track it."""
    verifier = DiffVerifier()
    fa = _make_frame((25, 25, 35), 1)
    fb = _make_frame((28, 28, 38), 2)

    # Case 1: Match by RuntimeId even if accessible name or rect shifts slightly upon focus
    menu_before = UIElement(1, "button", "Menu", Rect(10, 10, 80, 32), focused=True, runtime_id=(42, 1))
    search_before = UIElement(
        2, "search", "Suche", Rect(200, 12, 420, 36), value="", focused=False, runtime_id=(42, 2), window_handle=777
    )
    snap_before = UISnapshot(
        elements=(menu_before, search_before),
        foreground_window="YouTube - Edge",
        focused_element_id=1,
        tree_hash=compute_tree_hash((menu_before, search_before), "YouTube - Edge"),
    )
    # After typing, Search becomes #1 (focused, expanded width) and Menu becomes #2!
    search_after = UIElement(
        1, "search", "Suche", Rect(200, 12, 460, 36), value="lofi", focused=True, runtime_id=(42, 2), window_handle=777
    )
    menu_after = UIElement(2, "button", "Menu", Rect(10, 10, 80, 32), focused=False, runtime_id=(42, 1))
    snap_after = UISnapshot(
        elements=(search_after, menu_after),
        foreground_window="YouTube - Edge",
        focused_element_id=1,
        tree_hash=compute_tree_hash((search_after, menu_after), "YouTube - Edge"),
    )

    res = verifier.verify(
        command=ActionCommand("type", {"text": "lofi", "submit": False, "target_id": 2}, 'type "lofi" submit=false target=#2'),
        frame_before=fa,
        frame_after=fb,
        uia_before=snap_before,
        uia_after=snap_after,
        target_point_physical=search_before.rect.center,
        target_element_before=search_before,
    )
    assert res.verified is True
    assert "hotkey enter" in res.suggested_recovery.lower()

    # Case 2: No runtime_id (e.g. simulated UIA), match by (role, name, rect) across renumbering
    s_before_no_rid = UIElement(2, "search", "Search", Rect(200, 12, 420, 36), value="", focused=False)
    s_after_no_rid = UIElement(1, "search", "Search", Rect(200, 12, 420, 36), value="sightline", focused=True)
    m_after_no_rid = UIElement(2, "button", "Menu", Rect(10, 10, 80, 32), focused=False)
    snap_after_no_rid = UISnapshot(
        elements=(s_after_no_rid, m_after_no_rid),
        foreground_window="Browser",
        focused_element_id=1,
        tree_hash=compute_tree_hash((s_after_no_rid, m_after_no_rid), "Browser"),
    )
    res2 = verifier.verify(
        command=ActionCommand("type", {"text": "sightline", "submit": False, "target_id": 2}, 'type "sightline" submit=false target=#2'),
        frame_before=fa,
        frame_after=fb,
        uia_before=snap_before,
        uia_after=snap_after_no_rid,
        target_point_physical=s_before_no_rid.rect.center,
        target_element_before=s_before_no_rid,
    )
    assert res2.verified is True
    assert "hotkey enter" in res2.suggested_recovery.lower()

    # Case 3: Missing target_id and no target_element_before falls back to focused element, or None if unfocused
    unfocused_snap = UISnapshot(
        elements=(m_after_no_rid,),
        foreground_window="Browser",
        focused_element_id=None,
        tree_hash=compute_tree_hash((m_after_no_rid,), "Browser"),
    )
    res3 = verifier.verify(
        command=ActionCommand("type", {"text": "abc", "submit": False}, 'type "abc"'),
        frame_before=fa,
        frame_after=fa,
        uia_before=unfocused_snap,
        uia_after=unfocused_snap,
    )
    assert res3.verified is False

    # Case 4: target_id present without target_element_before uses by_id directly
    res4 = verifier.verify(
        command=ActionCommand("type", {"text": "sightline", "submit": False, "target_id": 1}, 'type "sightline" target=#1'),
        frame_before=fa,
        frame_after=fb,
        uia_before=snap_before,
        uia_after=snap_after_no_rid,
    )
    assert res4.verified is True
    assert "hotkey enter" in res4.suggested_recovery.lower()


def test_parser_blocks_done_verb_phishing_en_and_de() -> None:
    res_en = parse_line('done "Please enter your password to finish"')
    res_de = parse_line('done "Bitte gib deinen 2FA-Code ein"')
    res_ok = parse_line('done "Opened YouTube Settings"')
    assert isinstance(res_en, ParseError)
    assert isinstance(res_de, ParseError)
    assert isinstance(res_ok, ActionCommand) and res_ok.verb == "done"


@pytest.mark.asyncio
async def test_overlay_ipc_rejects_non_loopback_and_handles_invalid_token_and_timeout() -> None:
    with pytest.raises(ValueError, match="loopback"):
        OverlayIPCServer(on_message=lambda _m: None, host="0.0.0.0", port=0)

    received: list[dict] = []
    srv = OverlayIPCServer(on_message=lambda m: received.append(m), host="127.0.0.1", port=0)
    port = await srv.start()

    # Invalid auth token must fail handshake immediately and never receive broadcasts
    bad_client = OverlayIPCClient(host="127.0.0.1", port=port, auth_token="wrong-token")
    assert await bad_client.connect() is False
    assert bad_client.is_connected is False
    await bad_client.clear_overlays()
    await asyncio.sleep(0.05)
    assert received == []

    # Raw unauthenticated socket must NOT receive server broadcasts either
    raw_reader, raw_writer = await asyncio.open_connection("127.0.0.1", port)
    await srv.broadcast({"type": "confirm.response", "data": {"request_id": "secret", "approved": True}})
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(raw_reader.readline(), timeout=0.08)
    raw_writer.close()
    await raw_writer.wait_closed()

    # Valid client completes handshake, receives broadcasts, and times out / cancels fail-closed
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
    assert good_client.is_connected is True
    await srv.broadcast({"type": "control.stop", "data": {"reason": "pill_button"}})
    await srv.broadcast({"type": "control.mode", "data": {"mode": "drive"}})
    await asyncio.sleep(0.05)
    assert stop_reasons == ["pill_button"]
    assert modes == ["drive"]

    approved = await good_client.request_confirmation("Title", "Summary", "Reason", timeout_s=0.05)
    assert approved is False

    # Cancelling an in-flight confirmation task must clean up _pending_confirms & emit overlay.confirm_cancel
    cancel_task = asyncio.create_task(
        good_client.request_confirmation("Delete?", "Delete file", "Destructive", timeout_s=30.0)
    )
    await asyncio.sleep(0.04)
    cancel_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cancel_task
    await asyncio.sleep(0.05)
    assert good_client._pending_confirms == {}
    assert any(
        m.get("type") == "overlay.confirm_cancel" and m.get("data", {}).get("reason") == "Cancelled"
        for m in received
    )

    # Stopping server flips client.is_connected to False promptly
    await srv.stop()
    await asyncio.sleep(0.05)
    assert good_client.is_connected is False
    await good_client.close()
