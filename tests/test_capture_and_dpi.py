"""Coordinate scaling, multi-DPI, multi-monitor negative coords, password redaction, and capture diff tests."""

from __future__ import annotations

import io

import pytest
from PIL import Image

from sightline.brain.capture import (
    CoordinateMapper,
    compute_diff_score,
    compute_local_crop_diff,
    encode_frame,
    fit_dimensions,
)
from sightline.config import CaptureConfig
from sightline.models import CoordinateSpace, MonitorInfo, Rect
from sightline.win32.dpi import get_virtual_screen_rect, normalize_to_sendinput_abs


@pytest.mark.parametrize(
    ("width", "height", "dpi", "origin_x", "origin_y"),
    [
        (1920, 1080, 96, 0, 0),      # 1080p 100%
        (2560, 1440, 96, 0, 0),      # 1440p 100% (RTX 3060 Ti baseline)
        (2560, 1440, 120, 0, 0),     # 1440p 125%
        (3840, 2160, 144, 0, 0),     # 4K 150%
        (3840, 2160, 192, 0, 0),     # 4K 200%
        (1920, 1080, 96, -1920, 0),  # Left secondary monitor (negative X)
        (2560, 1440, 120, 0, -1440), # Top secondary monitor (negative Y)
    ],
)
def test_coordinate_roundtrip_across_resolutions_dpi_and_negative_monitors(
    width: int, height: int, dpi: int, origin_x: int, origin_y: int
) -> None:
    mon = MonitorInfo(
        index=0,
        name="TestMon",
        rect=Rect(origin_x, origin_y, width, height),
        dpi_x=dpi,
        dpi_y=dpi,
        is_primary=(origin_x == 0 and origin_y == 0),
    )
    mw, mh = fit_dimensions(width, height, max_edge=1280)
    assert max(mw, mh) <= 1280
    mapper = CoordinateMapper(mon, mw, mh)

    # Center of norm1000 (500, 500) must map to center of physical monitor
    cx, cy = mapper.norm1000_to_physical(500, 500)
    assert abs(cx - mon.rect.center_x) <= 2
    assert abs(cy - mon.rect.center_y) <= 2

    # Corners must map exactly to monitor bounds
    assert mapper.norm1000_to_physical(0, 0) == (origin_x, origin_y)
    assert mapper.norm1000_to_physical(1000, 1000) == (origin_x + width - 1, origin_y + height - 1)

    # Roundtrip physical -> norm1000 -> physical stays within 0.15% of monitor dimension
    sample_px, sample_py = origin_x + int(width * 0.73), origin_y + int(height * 0.28)
    gx, gy = mapper.physical_to_norm1000(sample_px, sample_py)
    rx, ry = mapper.to_physical(gx, gy, CoordinateSpace.NORM1000)
    assert abs(rx - sample_px) <= max(3, round(width * 0.0015))
    assert abs(ry - sample_py) <= max(3, round(height * 0.0015))


def test_sendinput_virtual_desktop_negative_coordinates() -> None:
    left_mon = MonitorInfo(1, "Left", Rect(-1920, 0, 1920, 1080), is_primary=False)
    main_mon = MonitorInfo(0, "Main", Rect(0, 0, 2560, 1440), is_primary=True)
    vrect = get_virtual_screen_rect([left_mon, main_mon])
    assert vrect == Rect(-1920, 0, 4480, 1440)

    # Leftmost edge of left monitor -> 0
    assert normalize_to_sendinput_abs(-1920, 0, vrect) == (0, 0)
    # Rightmost edge of main monitor -> 65535
    assert normalize_to_sendinput_abs(2559, 1439, vrect) == (65535, 65535)
    # Boundary x=0 should sit proportionally at 1920 / 4479 * 65535
    nx, _ = normalize_to_sendinput_abs(0, 720, vrect)
    assert abs(nx - round(1920 * 65535 / 4479)) <= 1


def test_password_field_masking_and_diff_scoring() -> None:
    mon = MonitorInfo(0, "Primary", Rect(0, 0, 2560, 1440), is_primary=True)
    cfg = CaptureConfig(max_edge=1280)
    # Bright white screen with a password rect at center
    img = Image.new("RGB", (2560, 1440), (250, 250, 250))
    pw_rect = Rect(1000, 600, 400, 80)

    frame1 = encode_frame(img, mon, cfg, frame_id=1, password_rects=[pw_rect])
    assert frame1.model_width == 1280
    assert frame1.model_height == 720
    assert frame1.masked_password_count == 1

    # Verify center pixel of masked password box is darkened (redacted) in encoded JPEG
    decoded = Image.open(io.BytesIO(frame1.jpeg_bytes)).convert("RGB")
    r, g, b = decoded.getpixel((600, 320))
    assert max(r, g, b) < 40, f"Password region was not masked! RGB=({r},{g},{b})"

    # Identical frame -> diff score ~0, changed=False
    frame2 = encode_frame(img, mon, cfg, frame_id=2, prev_thumb=frame1.thumbnail_gray, password_rects=[pw_rect])
    assert frame2.diff_score < 0.1
    assert frame2.changed is False

    # Localized change near (200, 200) in physical -> (100, 100) in model space
    img2 = img.copy()
    for x in range(180, 260):
        for y in range(180, 260):
            img2.putpixel((x, y), (20, 40, 220))
    frame3 = encode_frame(img2, mon, cfg, frame_id=3, prev_thumb=frame2.thumbnail_gray)
    local_diff = compute_local_crop_diff(frame1.jpeg_bytes, frame3.jpeg_bytes, 110, 110, radius=40)
    assert local_diff > 15.0
    assert compute_diff_score(frame1.thumbnail_gray, frame3.thumbnail_gray) > 0.0
