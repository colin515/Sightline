"""Tests for MssScreenCapturer hot-plug recovery, Overlay IPC resilience, Doctor disk space, icon generator, and DiffVerifier."""

from __future__ import annotations

import asyncio
import importlib.util
from collections import namedtuple
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from PIL import Image, ImageDraw

from sightline.brain.capture import MssScreenCapturer, encode_frame
from sightline.brain.diff_verifier import DiffVerifier
from sightline.config import CaptureConfig, SightlineConfig
from sightline.models import ActionCommand, MonitorInfo, Rect, UISnapshot
from sightline.overlay.protocol import OverlayIPCClient, OverlayIPCServer
from sightline.ui.doctor import run_doctor

# ---------------------------------------------------------------------------
# 1. MssScreenCapturer hot-plug / display-reset recovery & close()
# ---------------------------------------------------------------------------


class _FakeRawGrab:
    def __init__(self, width: int = 160, height: int = 90) -> None:
        self.size = (width, height)
        self.bgra = bytes([40, 80, 120, 255]) * (width * height)


class _FlakyMss:
    def __init__(self, fail_first: bool) -> None:
        self.fail_first = fail_first
        self.grab_calls = 0
        self.closed = False

    def grab(self, region: dict[str, int]) -> _FakeRawGrab:
        self.grab_calls += 1
        if self.fail_first:
            raise RuntimeError("GDI BitBlt failed after display mode switch")
        return _FakeRawGrab(width=640, height=360)

    def close(self) -> None:
        self.closed = True


def test_mss_capturer_recovers_from_hotplug_error_and_closes(monkeypatch: pytest.MonkeyPatch) -> None:
    created: list[_FlakyMss] = []

    def _fake_factory() -> _FlakyMss:
        inst = _FlakyMss(fail_first=(len(created) == 0))
        created.append(inst)
        return inst

    fake_mon = MonitorInfo(
        index=0, name="Primary", rect=Rect(0, 0, 2560, 1440), dpi_x=96, dpi_y=96, is_primary=True
    )
    cap = MssScreenCapturer(CaptureConfig(max_edge=320))
    monkeypatch.setattr(cap, "list_monitors", lambda: [fake_mon])

    import types

    fake_mss_mod = types.SimpleNamespace(mss=_fake_factory)
    with patch.dict("sys.modules", {"mss": fake_mss_mod}):
        frame = cap.capture(monitor_index=0)
        assert frame.frame_id == 1
        assert frame.model_width == 320
        assert len(created) == 2
        assert created[0].closed is True
        assert created[1].closed is False

        cap.close()
        assert created[1].closed is True
        assert getattr(cap._tls, "sct", None) is None


# ---------------------------------------------------------------------------
# 2. OverlayIPCClient loopback enforcement, broken-pipe safety & fail-closed
# ---------------------------------------------------------------------------


def test_overlay_ipc_client_rejects_non_loopback_host() -> None:
    with pytest.raises(ValueError, match="loopback"):
        OverlayIPCClient(host="0.0.0.0", port=47821, auth_token="tok")


@pytest.mark.asyncio
async def test_overlay_ipc_client_broken_pipe_is_non_fatal_and_fail_closed() -> None:
    received: list[dict[str, Any]] = []
    server = OverlayIPCServer(on_message=lambda msg: received.append(msg), host="127.0.0.1", port=0)
    port = await server.start()
    client = OverlayIPCClient(host="127.0.0.1", port=port, auth_token=server.auth_token)
    try:
        assert client.is_connected is False
        assert await client.connect() is True
        assert client.is_connected is True

        # Simulate a broken socket writer raising ConnectionResetError on drain()
        class _BrokenWriter:
            def __init__(self) -> None:
                self.closed = False

            def is_closing(self) -> bool:
                return self.closed

            def write(self, data: bytes) -> None:
                pass

            async def drain(self) -> None:
                raise ConnectionResetError("overlay exited")

            def close(self) -> None:
                self.closed = True

            async def wait_closed(self) -> None:
                pass

        real_writer = client._writer
        client._writer = _BrokenWriter()  # type: ignore[assignment]
        try:
            # Must not raise, and must mark client disconnected
            await client.clear_overlays()
            assert client.is_connected is False

            # Confirmation on dead/broken connection must fail-closed immediately (not block 45s)
            approved = await asyncio.wait_for(
                client.request_confirmation("Confirm", "rm -rf /", "Dangerous", timeout_s=30.0),
                timeout=1.0,
            )
            assert approved is False
        finally:
            if real_writer is not None:
                real_writer.close()
                await real_writer.wait_closed()
    finally:
        await client.close()
        await server.stop()


@pytest.mark.asyncio
async def test_overlay_ipc_request_confirmation_broken_on_send_fails_closed() -> None:
    client = OverlayIPCClient(host="127.0.0.1", port=47821, auth_token="tok")

    class _FailOnSendWriter:
        def is_closing(self) -> bool:
            return False

        def write(self, data: bytes) -> None:
            raise BrokenPipeError("pipe broken")

        async def drain(self) -> None:
            pass

        def close(self) -> None:
            pass

    client._writer = _FailOnSendWriter()  # type: ignore[assignment]
    approved = await asyncio.wait_for(
        client.request_confirmation("Confirm", "Delete file", "Irreversible", timeout_s=30.0),
        timeout=1.0,
    )
    assert approved is False
    assert client.is_connected is False
    assert client._pending_confirms == {}


# ---------------------------------------------------------------------------
# 3. Doctor Disk Space diagnostic check
# ---------------------------------------------------------------------------


_DiskUsage = namedtuple("DiskUsage", ["total", "used", "free"])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("free_gb", "expected_status", "expected_ok"),
    [
        (42.5, "ok", True),
        (5.0, "warn", True),
        (0.4, "fail", False),
    ],
)
async def test_doctor_disk_space_thresholds(
    tmp_path: Path, free_gb: float, expected_status: str, expected_ok: bool
) -> None:
    cfg = SightlineConfig(data_dir=tmp_path / "nonexistent_subdir")
    usage = _DiskUsage(total=100 * 1024**3, used=50 * 1024**3, free=int(free_gb * 1024**3))
    with patch("sightline.ui.doctor.shutil.disk_usage", return_value=usage):
        report = await run_doctor(config=cfg, offline=True)
    disk_checks = [c for c in report.checks if c.name == "Disk Space"]
    assert len(disk_checks) == 1
    assert disk_checks[0].status == expected_status
    assert report.ok is expected_ok


@pytest.mark.asyncio
async def test_doctor_disk_space_oserror_graceful(tmp_path: Path) -> None:
    cfg = SightlineConfig(data_dir=tmp_path)
    with patch("sightline.ui.doctor.shutil.disk_usage", side_effect=OSError("disk unavailable")):
        report = await run_doctor(config=cfg, offline=True)
    disk_checks = [c for c in report.checks if c.name == "Disk Space"]
    assert len(disk_checks) == 1
    assert disk_checks[0].status == "warn"


# ---------------------------------------------------------------------------
# 4. Installer multi-resolution .ico generator
# ---------------------------------------------------------------------------


def test_installer_generate_icon_produces_valid_multires_ico(tmp_path: Path) -> None:
    script_path = Path(__file__).resolve().parents[1] / "installer" / "generate_icon.py"
    spec = importlib.util.spec_from_file_location("sightline_generate_icon", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    img = mod.render_icon_image(128)
    assert img.size == (128, 128)
    assert img.mode == "RGBA"
    # Center emerald focus dot should be opaque green-ish
    center_px = img.getpixel((64, 64))
    assert center_px[1] > center_px[0] and center_px[3] == 255

    ico_path = tmp_path / "assets" / "sightline.ico"
    out = mod.generate_ico(ico_path)
    assert out == ico_path
    assert ico_path.exists() and ico_path.stat().st_size > 1000
    with Image.open(ico_path) as opened:
        assert opened.format == "ICO"
        assert (256, 256) in opened.info.get("sizes", set())
        assert (16, 16) in opened.info.get("sizes", set())


# ---------------------------------------------------------------------------
# 5. DiffVerifier remaining edge cases (double_click subtle highlight & visual loop)
# ---------------------------------------------------------------------------


def _make_frame(img: Image.Image, frame_id: int) -> Any:
    mon = MonitorInfo(index=0, name="Primary", rect=Rect(0, 0, 1280, 720), dpi_x=96, dpi_y=96, is_primary=True)
    cfg = CaptureConfig(max_edge=640, diff_threshold=3.0, local_diff_threshold=1.5)
    return encode_frame(img, mon, cfg, frame_id=frame_id)


def test_diff_verifier_double_click_subtle_selection_without_opening() -> None:
    verifier = DiffVerifier(CaptureConfig(max_edge=640, diff_threshold=3.0, local_diff_threshold=1.5))
    img_before = Image.new("RGB", (640, 360), (20, 25, 35))
    img_after = img_before.copy()
    # Target (400, 300) physical maps to (200, 150) in 640x360 model coords.
    # Slight highlight over a 40x40 area -> local_diff in (1.5, 8.0), global_diff < 3.0.
    draw = ImageDraw.Draw(img_after)
    draw.rectangle((180, 130, 220, 170), fill=(55, 65, 85))

    f1 = _make_frame(img_before, 1)
    f2 = _make_frame(img_after, 2)
    snap = UISnapshot(elements=(), foreground_window="Explorer", tree_hash="same_hash")
    cmd = ActionCommand(verb="double_click", raw_line="double_click #1", args={"element_id": 1})

    res = verifier.verify(cmd, f1, f2, snap, snap, target_point_physical=(400, 300))
    assert res.verified is False
    assert "selected" in res.reason.lower()
    assert res.escalate_thinking is True


def test_diff_verifier_detects_loop_even_when_visual_diff_changes() -> None:
    verifier = DiffVerifier(CaptureConfig(max_edge=640, diff_threshold=1.0, local_diff_threshold=1.0))
    img1 = Image.new("RGB", (640, 360), (20, 25, 35))
    img2 = Image.new("RGB", (640, 360), (80, 90, 100))
    f1 = _make_frame(img1, 1)
    f2 = _make_frame(img2, 2)
    snap = UISnapshot(elements=(), foreground_window="App", tree_hash="unchanged_uia")
    cmd = ActionCommand(verb="click", raw_line="click #5", args={"element_id": 5})

    r1 = verifier.verify(cmd, f1, f2, snap, snap, target_point_physical=(300, 200))
    r2 = verifier.verify(cmd, f1, f2, snap, snap, target_point_physical=(300, 200))
    r3 = verifier.verify(cmd, f1, f2, snap, snap, target_point_physical=(300, 200))
    assert r1.verified is True
    assert r2.verified is True
    assert r3.verified is False
    assert "repeated" in r3.reason.lower()
    assert r3.escalate_thinking is True

    # Non-mutating command always passes immediately, and reset() clears loop history
    verifier.reset()
    non_mut = ActionCommand(verb="draw_box", raw_line='draw_box #5 "Hi"', args={"element_id": 5})
    assert verifier.verify(non_mut, f1, f1, snap, snap).verified is True
    r_after_reset = verifier.verify(cmd, f1, f2, snap, snap, target_point_physical=(300, 200))
    assert r_after_reset.verified is True


def test_diff_verifier_unsubmitted_focused_search_box_suggests_enter() -> None:
    from sightline.models import UIElement

    verifier = DiffVerifier(CaptureConfig(max_edge=640, diff_threshold=2.0, local_diff_threshold=2.0))
    img = Image.new("RGB", (640, 360), (20, 25, 35))
    f1 = _make_frame(img, 1)
    f2 = _make_frame(img, 2)
    search_before = UIElement(
        element_id=2, role="search", name="Suche", rect=Rect(100, 50, 400, 40), value="", focused=True
    )
    search_after = UIElement(
        element_id=2,
        role="search",
        name="Suche",
        rect=Rect(100, 50, 400, 40),
        value="Sightline",
        focused=True,
    )
    snap_before = UISnapshot(
        elements=(search_before,), foreground_window="Chrome", focused_element_id=2, tree_hash="h1"
    )
    snap_after = UISnapshot(
        elements=(search_after,), foreground_window="Chrome", focused_element_id=2, tree_hash="h2"
    )
    cmd = ActionCommand(
        verb="type",
        raw_line='type "Sightline" submit=false',
        args={"text": "Sightline", "submit": False},
    )
    res = verifier.verify(cmd, f1, f2, snap_before, snap_after)
    assert res.verified is True
    assert "hotkey enter" in res.suggested_recovery.lower()
    assert res.escalate_thinking is False
