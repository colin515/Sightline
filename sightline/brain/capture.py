"""Fast screen capture with frame-diff detection, smart downscaling, password masking, and DPI coordinate mapping."""

from __future__ import annotations

import io
import logging
import threading
import time
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from sightline.config import CaptureConfig
from sightline.models import CoordinateSpace, MonitorInfo, Rect, ScreenFrame
from sightline.win32.dpi import ensure_dpi_aware, list_monitors

THUMB_SIZE = (96, 60)


class CoordinateMapper:
    """Bidirectional exact coordinate mapper between norm1000, model image pixels, and physical screen pixels."""

    def __init__(self, monitor: MonitorInfo, model_width: int, model_height: int) -> None:
        self.monitor = monitor
        self.model_width = max(1, model_width)
        self.model_height = max(1, model_height)

    def norm1000_to_physical(self, gx: float, gy: float) -> tuple[int, int]:
        """Map Qwen3.5 0..1000 normalized grid coordinates to exact physical screen pixels."""
        cx = max(0.0, min(1000.0, float(gx)))
        cy = max(0.0, min(1000.0, float(gy)))
        px = self.monitor.rect.x + round((cx / 1000.0) * max(1, self.monitor.rect.width - 1))
        py = self.monitor.rect.y + round((cy / 1000.0) * max(1, self.monitor.rect.height - 1))
        return (px, py)

    def physical_to_norm1000(self, px: int, py: int) -> tuple[int, int]:
        """Map physical screen pixel coordinates back to Qwen3.5 0..1000 normalized grid."""
        rel_x = max(0, min(self.monitor.rect.width - 1, px - self.monitor.rect.x))
        rel_y = max(0, min(self.monitor.rect.height - 1, py - self.monitor.rect.y))
        gx = round((rel_x / max(1, self.monitor.rect.width - 1)) * 1000.0)
        gy = round((rel_y / max(1, self.monitor.rect.height - 1)) * 1000.0)
        return (max(0, min(1000, gx)), max(0, min(1000, gy)))

    def model_px_to_physical(self, mx: float, my: float) -> tuple[int, int]:
        """Map downscaled model image pixel coordinates to physical screen pixels."""
        sx = self.monitor.rect.width / self.model_width
        sy = self.monitor.rect.height / self.model_height
        px = self.monitor.rect.x + round((max(0.0, min(self.model_width - 1, mx)) + 0.5) * sx - 0.5)
        py = self.monitor.rect.y + round((max(0.0, min(self.model_height - 1, my)) + 0.5) * sy - 0.5)
        px = max(self.monitor.rect.x, min(self.monitor.rect.right - 1, px))
        py = max(self.monitor.rect.y, min(self.monitor.rect.bottom - 1, py))
        return (px, py)

    def physical_to_model_px(self, px: int, py: int) -> tuple[int, int]:
        """Map physical screen pixels into downscaled model image pixels."""
        rel_x = max(0, min(self.monitor.rect.width - 1, px - self.monitor.rect.x))
        rel_y = max(0, min(self.monitor.rect.height - 1, py - self.monitor.rect.y))
        mx = round((rel_x / max(1, self.monitor.rect.width - 1)) * max(1, self.model_width - 1))
        my = round((rel_y / max(1, self.monitor.rect.height - 1)) * max(1, self.model_height - 1))
        return (mx, my)

    def to_physical(self, x: float, y: float, space: CoordinateSpace) -> tuple[int, int]:
        if space == CoordinateSpace.NORM1000:
            return self.norm1000_to_physical(x, y)
        return self.model_px_to_physical(x, y)

    def rect_to_physical(
        self, x: float, y: float, w: float, h: float, space: CoordinateSpace
    ) -> Rect:
        x1, y1 = self.to_physical(x, y, space)
        x2, y2 = self.to_physical(x + w, y + h, space)
        return Rect(x=min(x1, x2), y=min(y1, y2), width=max(1, abs(x2 - x1)), height=max(1, abs(y2 - y1)))


def fit_dimensions(width: int, height: int, max_edge: int) -> tuple[int, int]:
    """Compute aspect-preserving downscaled dimensions capped at `max_edge`."""
    if max(width, height) <= max_edge:
        return (max(1, width), max(1, height))
    if width >= height:
        scale = max_edge / float(width)
    else:
        scale = max_edge / float(height)
    return (max(1, round(width * scale)), max(1, round(height * scale)))


def compute_thumbnail_bytes(image: Image.Image) -> bytes:
    """Generate a compact 96x60 grayscale thumbnail for sub-millisecond frame diffing."""
    # Resize BEFORE converting to grayscale -> 160x fewer pixels converted!
    thumb = image.resize(THUMB_SIZE, Image.Resampling.NEAREST).convert("L")
    return thumb.tobytes()


def compute_diff_score(thumb_a: bytes, thumb_b: bytes) -> float:
    """Compute mean absolute difference (0..255) between two grayscale thumbnails."""
    if not thumb_a or not thumb_b or len(thumb_a) != len(thumb_b):
        return 255.0
    arr_a = np.frombuffer(thumb_a, dtype=np.uint8).astype(np.int16)
    arr_b = np.frombuffer(thumb_b, dtype=np.uint8).astype(np.int16)
    return float(np.mean(np.abs(arr_a - arr_b)))


def compute_local_crop_diff(
    jpeg_before: bytes,
    jpeg_after: bytes,
    center_x_model: int,
    center_y_model: int,
    radius: int = 48,
) -> float:
    """Compute mean absolute pixel difference inside a localized crop around a target click/field."""
    try:
        img_a = Image.open(io.BytesIO(jpeg_before)).convert("RGB")
        img_b = Image.open(io.BytesIO(jpeg_after)).convert("RGB")
        if img_a.size != img_b.size:
            return 255.0
        w, h = img_a.size
        left = max(0, center_x_model - radius)
        top = max(0, center_y_model - radius)
        right = min(w, center_x_model + radius)
        bottom = min(h, center_y_model + radius)
        if right <= left or bottom <= top:
            return 0.0
        crop_a = np.asarray(img_a.crop((left, top, right, bottom)), dtype=np.int16)
        crop_b = np.asarray(img_b.crop((left, top, right, bottom)), dtype=np.int16)
        return float(np.mean(np.abs(crop_a - crop_b)))
    except Exception:
        return 0.0


def mask_password_regions(
    image: Image.Image,
    monitor: MonitorInfo,
    password_rects: list[Rect] | None,
    in_place: bool = False,
) -> tuple[Image.Image, int]:
    """Black out any UIA IsPassword bounding rectangles on the model image before inference/logging."""
    if not password_rects:
        return (image, 0)
    mapper = CoordinateMapper(monitor, image.width, image.height)
    masked = 0
    out = image if in_place else image.copy()
    draw = ImageDraw.Draw(out)
    for rect in password_rects:
        if not rect.intersects(monitor.rect):
            continue
        x1, y1 = mapper.physical_to_model_px(rect.x, rect.y)
        x2, y2 = mapper.physical_to_model_px(rect.right - 1, rect.bottom - 1)
        if x2 > x1 and y2 > y1:
            draw.rectangle((x1, y1, x2, y2), fill=(12, 12, 16), outline=(239, 68, 68))
            masked += 1
    return (out, masked)


def encode_frame(
    image: Image.Image,
    monitor: MonitorInfo,
    config: CaptureConfig,
    frame_id: int,
    prev_thumb: bytes | None = None,
    password_rects: list[Rect] | None = None,
    timestamp: float | None = None,
) -> ScreenFrame:
    """Downscale fast (<15 ms on 2560x1440), mask passwords, diff, and encode RGB JPEG for Ollama."""
    src = image if image.mode == "RGB" else image.convert("RGB")
    target_w, target_h = fit_dimensions(src.width, src.height, config.max_edge)
    owned_copy = False
    if (src.width, src.height) == (target_w, target_h):
        resized = src
    elif src.width == target_w * 2 and src.height == target_h * 2:
        # Fast C box-filter 2x reduction (ideal for 2560x1440 -> 1280x720)
        resized = src.reduce(2)
        owned_copy = True
    else:
        resized = src.resize((target_w, target_h), Image.Resampling.BILINEAR)
        owned_copy = True

    masked_count = 0
    if config.mask_password_fields and password_rects:
        resized, masked_count = mask_password_regions(
            resized, monitor, password_rects, in_place=owned_copy
        )

    thumb = compute_thumbnail_bytes(resized)
    diff = compute_diff_score(prev_thumb, thumb) if prev_thumb is not None else 255.0
    changed = prev_thumb is None or diff >= config.diff_threshold

    buf = io.BytesIO()
    resized.save(buf, format="JPEG", quality=config.jpeg_quality, optimize=False)

    return ScreenFrame(
        frame_id=frame_id,
        timestamp=time.monotonic() if timestamp is None else timestamp,
        monitor=monitor,
        model_width=target_w,
        model_height=target_h,
        jpeg_bytes=buf.getvalue(),
        thumbnail_gray=thumb,
        changed=changed,
        diff_score=diff,
        masked_password_count=masked_count,
    )


class MssScreenCapturer:
    """Thread-local persistent `mss` screen capturer with frame diffing and password masking."""

    def __init__(self, config: CaptureConfig | None = None) -> None:
        self.config = config or CaptureConfig()
        self._tls = threading.local()
        self._frame_seq = 0
        self._last_thumb: bytes | None = None
        ensure_dpi_aware()

    def _get_mss(self) -> Any:
        sct = getattr(self._tls, "sct", None)
        if sct is None:
            import mss

            sct = mss.mss()
            self._tls.sct = sct
        return sct

    def _reset_mss(self) -> None:
        sct = getattr(self._tls, "sct", None)
        if sct is not None:
            try:
                sct.close()
            except Exception:
                logging.getLogger(__name__).debug("Could not close screen capture handle", exc_info=True)
            self._tls.sct = None

    def close(self) -> None:
        """Close the thread-local mss capture handle if open."""
        self._reset_mss()

    def list_monitors(self) -> list[MonitorInfo]:
        return list_monitors()

    def capture(
        self,
        monitor_index: int = 0,
        password_rects: list[Rect] | None = None,
    ) -> ScreenFrame:
        monitors = self.list_monitors()
        mon = monitors[monitor_index] if 0 <= monitor_index < len(monitors) else monitors[0]
        region = {
            "left": mon.rect.x,
            "top": mon.rect.y,
            "width": mon.rect.width,
            "height": mon.rect.height,
        }
        try:
            raw = self._get_mss().grab(region)
        except Exception:
            # Recover once from monitor hot-plug, DPI/resolution switch, or RDP/lock-screen reset
            self._reset_mss()
            monitors = self.list_monitors()
            mon = monitors[monitor_index] if 0 <= monitor_index < len(monitors) else monitors[0]
            region = {
                "left": mon.rect.x,
                "top": mon.rect.y,
                "width": mon.rect.width,
                "height": mon.rect.height,
            }
            raw = self._get_mss().grab(region)
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        self._frame_seq += 1
        frame = encode_frame(
            image=img,
            monitor=mon,
            config=self.config,
            frame_id=self._frame_seq,
            prev_thumb=self._last_thumb,
            password_rects=password_rects,
        )
        self._last_thumb = frame.thumbnail_gray
        return frame
