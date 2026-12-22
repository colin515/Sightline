"""Deep unit tests for capture.py (CoordinateMapper, password redaction, frame diffing), uia_tree.py pruning, and dynamic overlay monitor sync."""

from __future__ import annotations

import io
from typing import Any

from PIL import Image, ImageDraw

from sightline.brain.capture import (
    CoordinateMapper,
    compute_diff_score,
    compute_local_crop_diff,
    encode_frame,
    fit_dimensions,
    mask_password_regions,
)
from sightline.brain.uia_tree import (
    compute_tree_hash,
    format_uia_table,
    prune_and_number_elements,
)
from sightline.config import CaptureConfig
from sightline.models import CoordinateSpace, MonitorInfo, Rect, UIElement, UISnapshot
from sightline.overlay.overlay_app import SightlineOverlayWindow


def test_coordinate_mapper_model_px_rect_and_portrait_fit() -> None:
    assert fit_dimensions(2560, 1440, 1280) == (1280, 720)
    assert fit_dimensions(1080, 1920, 1280) == (720, 1280)
    assert fit_dimensions(800, 600, 1280) == (800, 600)

    # Secondary monitor positioned to the left of primary (-1920, 0)
    mon = MonitorInfo(1, "LeftMon", Rect(-1920, 0, 1920, 1080), dpi_x=120, dpi_y=120, is_primary=False)
    mapper = CoordinateMapper(mon, model_width=1280, model_height=720)

    px, py = mapper.to_physical(640, 360, CoordinateSpace.PIXELS)
    assert -1000 < px < -920
    assert 520 < py < 560

    r = mapper.rect_to_physical(100, 200, 250, 150, CoordinateSpace.NORM1000)
    assert r.x >= -1920 and r.right <= 0
    assert r.width > 400 and r.height > 120


def test_encode_frame_password_masking_and_diff_skipping() -> None:
    mon = MonitorInfo(0, "Primary", Rect(0, 0, 2560, 1440), dpi_x=120, dpi_y=120, is_primary=True)
    cfg = CaptureConfig(max_edge=1280, jpeg_quality=85, diff_threshold=1.5, mask_password_fields=True)

    # Bright white desktop image with a password box at (400, 300, 400, 80)
    img = Image.new("RGB", (2560, 1440), (240, 240, 240))
    pw_rect = Rect(400, 300, 400, 80)
    offscreen_pw = Rect(4000, 4000, 200, 40)

    f1 = encode_frame(img, mon, cfg, frame_id=1, prev_thumb=None, password_rects=[pw_rect, offscreen_pw])
    assert f1.changed is True
    assert f1.masked_password_count == 1
    assert f1.model_width == 1280 and f1.model_height == 720

    # Verify the decoded JPEG actually masked pixels inside pw_rect to dark while outside stayed bright
    decoded = Image.open(io.BytesIO(f1.jpeg_bytes)).convert("RGB")
    inside_px = decoded.getpixel((300, 170))  # center of pw_rect scaled by 0.5
    outside_px = decoded.getpixel((50, 50))
    assert max(inside_px) < 40
    assert min(outside_px) > 200

    # Identical frame yields changed=False and near-zero diff_score
    f2 = encode_frame(img, mon, cfg, frame_id=2, prev_thumb=f1.thumbnail_gray, password_rects=[pw_rect])
    assert f2.changed is False
    assert f2.diff_score < 0.1

    # Drawing a prominent dialog causes changed=True and high localized crop diff
    img2 = img.copy()
    ImageDraw.Draw(img2).rectangle((1000, 500, 1600, 900), fill=(20, 40, 80))
    f3 = encode_frame(img2, mon, cfg, frame_id=3, prev_thumb=f2.thumbnail_gray)
    assert f3.changed is True
    assert compute_local_crop_diff(f2.jpeg_bytes, f3.jpeg_bytes, 650, 350, radius=48) > 20.0
    assert compute_local_crop_diff(f2.jpeg_bytes, f3.jpeg_bytes, 60, 60, radius=24) < 2.0
    assert compute_diff_score(b"", b"abc") == 255.0

    # Empty password list returns untouched image
    same_img, count = mask_password_regions(img, mon, [])
    assert count == 0 and same_img is img


def test_uia_prune_layer_priority_dedup_password_and_model_px_format() -> None:
    screen = Rect(0, 0, 2560, 1440)
    raw = [
        # Tiny decorative element (<4px) -> dropped
        UIElement(0, "button", "Tiny", Rect(10, 10, 2, 2)),
        # Offscreen element -> dropped
        UIElement(0, "button", "Offscreen", Rect(3000, 3000, 100, 40)),
        # Unnamed non-interactive pane -> dropped
        UIElement(0, "pane", "", Rect(0, 0, 500, 500)),
        # Normal content button
        UIElement(0, "button", "Save", Rect(100, 400, 120, 40), layer="content"),
        # Duplicate of Save within 2px quantization -> deduplicated
        UIElement(0, "button", "Save", Rect(101, 401, 120, 40), layer="content"),
        # Password input -> value MUST be stripped
        UIElement(0, "edit", "Password", Rect(100, 200, 300, 40), value="SuperSecret123!", is_password=True),
        # Menu item -> MUST sort ahead of content & dialog
        UIElement(0, "menuitem", "Export PDF", Rect(500, 500, 160, 32), layer="menu"),
        # Dialog button -> sorts ahead of content
        UIElement(0, "button", "Confirm", Rect(300, 300, 100, 36), layer="dialog", focused=True),
    ]
    pruned = prune_and_number_elements(raw, screen_rect=screen, max_elements=10)
    names = [e.name for e in pruned]
    assert names == ["Export PDF", "Confirm", "Password", "Save"]
    assert [e.element_id for e in pruned] == [1, 2, 3, 4]
    pw_el = next(e for e in pruned if e.name == "Password")
    assert pw_el.value == ""

    # Format in MODEL_PX space and verify deterministic tree hash
    mon = MonitorInfo(0, "Primary", screen, is_primary=True)
    snap = UISnapshot(
        elements=pruned,
        foreground_window="Demo App",
        foreground_process="demo.exe",
        tree_hash=compute_tree_hash(pruned, "Demo App"),
    )
    table = format_uia_table(snap, mon, coordinate_space=CoordinateSpace.PIXELS)
    assert '#1 menuitem "Export PDF"' in table
    assert "[PASSWORD]" in table
    assert "SuperSecret123!" not in table


def test_overlay_dynamic_multi_monitor_update_virtual_rect(qt_app: Any) -> None:
    win = SightlineOverlayWindow(virtual_rect=Rect(0, 0, 1920, 1080))
    try:
        # Simulate plugging in a 2560x1440 monitor on the left
        expanded = Rect(-2560, 0, 4480, 1440)
        win.update_virtual_rect(expanded)
        assert win._virtual_rect == expanded
        g = win.geometry()
        assert g.width() == 4480 and g.height() == 1440
        # Calling again with identical rect is a clean no-op
        win.update_virtual_rect(expanded)
        assert win._virtual_rect == expanded
    finally:
        win.close()
        win.deleteLater()
        qt_app.processEvents()
