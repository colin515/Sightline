"""Smooth PySide6 transparent, click-through, always-on-top Windows overlay renderer."""

from __future__ import annotations

import ctypes
import logging
import math
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import QWidget

from sightline.models import OverlayState, Rect
from sightline.overlay.layout import clamp_rect_to_bounds, place_callout_rect
from sightline.ui.theme import ACCENTS, ALERT

# Win32 Extended Window Style flags for click-through, non-activating overlay
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080
WDA_EXCLUDEFROMCAPTURE = 0x00000011


@dataclass(slots=True)
class OverlayItem:
    """Single rendered annotation primitive with smooth fade-in / fade-out lifecycle."""

    item_id: str
    kind: str  # box | arrow | highlight | callout | ripple
    created_at: float
    duration_ms: int = 6000
    color: str = "#38BDF8"
    text: str = ""
    rect: Rect | None = None
    x1: int = 0
    y1: int = 0
    x2: int = 0
    y2: int = 0
    target_rect: Rect | None = None
    placed_card_rect: Rect | None = None
    dashed: bool = False

    def opacity(self, now: float) -> float:
        age_ms = (now - self.created_at) * 1000.0
        if age_ms < 0:
            return 0.0
        fade_in_ms = 160.0
        fade_out_ms = 300.0
        if age_ms < fade_in_ms:
            t = max(0.0, min(1.0, age_ms / fade_in_ms))
            # Smooth cubic-out entrance curve
            return 1.0 - (1.0 - t) ** 3
        if self.duration_ms > 0:
            remaining = self.duration_ms - age_ms
            if remaining <= 0:
                return 0.0
            if remaining < fade_out_ms:
                t = max(0.0, min(1.0, remaining / fade_out_ms))
                return t * t
        return 1.0


@dataclass(slots=True)
class ConfirmationModalState:
    """Active safety confirmation dialog rendered directly on the overlay."""

    request_id: str
    title: str
    action_summary: str
    reason: str
    created_at: float
    timeout_s: float = 45.0
    approve_rect: Rect = field(default_factory=lambda: Rect(0, 0, 1, 1))
    deny_rect: Rect = field(default_factory=lambda: Rect(0, 0, 1, 1))
    card_rect: Rect = field(default_factory=lambda: Rect(0, 0, 1, 1))


MODE_BORDER_COLORS = ACCENTS


def _native_geometry(widget: QWidget, rect: Rect) -> None:
    """Win32 UIA rectangles are physical pixels, even on mixed-scale displays."""
    if sys.platform != "win32":
        return
    from ctypes import wintypes

    position = ctypes.windll.user32.SetWindowPos
    position.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    position.restype = wintypes.BOOL
    if not position(int(widget.winId()), None, rect.x, rect.y, rect.width, rect.height, 0x0014):
        raise ctypes.WinError()


class _HitSurface(QWidget):
    """Only this small native window accepts input. The desktop-sized layer stays transparent."""

    def __init__(self, owner: SightlineOverlayWindow, modal: bool) -> None:
        flags = (
            Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        )
        if not modal:
            flags |= Qt.WindowType.WindowDoesNotAcceptFocus
        super().__init__(owner, flags)
        self.owner = owner
        self.modal = modal
        self._last_rect: Rect | None = None
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, not modal)
        self.setWindowOpacity(0.01)
        self.start_pos = QPoint()
        self.origin = QPoint()
        self.dragged = False

    def keyPressEvent(self, event: QKeyEvent) -> None:
        request = self.owner.confirmation_modal
        if not self.modal or request is None or event.isAutoRepeat():
            return
        if event.key() == Qt.Key.Key_Escape:
            self.owner.resolve_confirmation(False)
        elif (
            event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and not event.modifiers()
            and time.monotonic() - request.created_at >= 0.35
        ):
            self.owner.resolve_confirmation(True)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self.start_pos = event.globalPosition().toPoint()
        self.origin = self.pos()
        self.dragged = False
        if self.modal:
            modal = self.owner.confirmation_modal
            if modal:
                pos = event.position() * self.devicePixelRatioF()
                self.owner._modal_click(
                    modal.card_rect.x + round(pos.x()), modal.card_rect.y + round(pos.y())
                )

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self.modal or not event.buttons() & Qt.MouseButton.LeftButton:
            return
        delta = event.globalPosition().toPoint() - self.start_pos
        if delta.manhattanLength() > 4:
            self.dragged = True
            pos = self.owner.mapFromGlobal(self.origin + delta)
            self.owner._pill_position = pos * self.owner.devicePixelRatioF()
            self.owner.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self.modal or event.button() != Qt.MouseButton.LeftButton:
            return
        if self.dragged:
            self.owner._snap_pill()
        elif self.owner._on_stop_clicked:
            self.owner._on_stop_clicked()


class SightlineOverlayWindow(QWidget):
    """Frameless, transparent, click-through, DPI-aware multi-monitor overlay window.

    On Windows:
    - Applies `WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW`.
    - Applies `SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)` so screen capture
      never sees Sightline's own boxes, arrows, or status pill.
    - Separate small hit surfaces receive input for the pill or confirmation only.
    """

    def __init__(
        self,
        virtual_rect: Rect | None = None,
        on_confirm_response: Callable[[str, bool], None] | None = None,
        on_stop_clicked: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(None)
        self._virtual_rect = virtual_rect or Rect(0, 0, 1280, 720)
        self._on_confirm_response = on_confirm_response
        self._on_stop_clicked = on_stop_clicked

        self._pill_position: QPoint | None = None
        self._pill_surface = _HitSurface(self, False)
        self._modal_surface = _HitSurface(self, True)
        self._monitors: list[Rect] = []
        self._items: dict[str, OverlayItem] = {}
        self._status_state = OverlayState.IDLE
        self._status_mode = "guide"
        self._status_text = "Sightline Ready"
        self._confirm_modal: ConfirmationModalState | None = None
        self._click_through = True
        self._pill_stop_rect = Rect(0, 0, 0, 0)

        self.setWindowTitle("Sightline Overlay")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setGeometry(
            self._virtual_rect.x,
            self._virtual_rect.y,
            self._virtual_rect.width,
            self._virtual_rect.height,
        )

        # 60 FPS animation tick — automatically sleeps when nothing is animating
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(16)
        self._anim_timer.timeout.connect(self._tick)

    def _to_local_x(self, px: int) -> int:
        return px - self._virtual_rect.x

    def _to_local_y(self, py: int) -> int:
        return py - self._virtual_rect.y

    def _to_local_rect(self, r: Rect) -> Rect:
        return Rect(self._to_local_x(r.x), self._to_local_y(r.y), r.width, r.height)

    def update_virtual_rect(self, virtual_rect: Rect) -> None:
        """Resize/reposition overlay cleanly when monitors are added, removed, or rescaled."""
        if virtual_rect == self._virtual_rect:
            self._recompute_callout_layout()
            _native_geometry(self, virtual_rect)
            return
        self._virtual_rect = virtual_rect
        self.setGeometry(
            virtual_rect.x,
            virtual_rect.y,
            virtual_rect.width,
            virtual_rect.height,
        )
        _native_geometry(self, virtual_rect)
        self._recompute_callout_layout()
        self.apply_win32_overlay_flags(click_through=True)
        self.update()

    def apply_win32_overlay_flags(self, click_through: bool = True) -> None:
        """Apply native Win32 click-through, no-activate, and capture-exclusion flags."""
        self._click_through = click_through
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, click_through)
        if sys.platform != "win32":
            return
        try:
            from ctypes import wintypes

            hwnd = wintypes.HWND(int(self.winId()))
            user32 = ctypes.windll.user32
            get_long = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
            set_long = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
            get_long.argtypes = [wintypes.HWND, ctypes.c_int]
            get_long.restype = ctypes.c_ssize_t
            set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
            set_long.restype = ctypes.c_ssize_t

            ex_style = int(get_long(hwnd, GWL_EXSTYLE))
            ex_style |= WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
            if click_through:
                ex_style |= WS_EX_TRANSPARENT
            else:
                ex_style &= ~WS_EX_TRANSPARENT
            set_long(hwnd, GWL_EXSTYLE, ex_style)

            # Exclude Sightline's own overlay from screenshots/DXGI capture!
            set_aff = user32.SetWindowDisplayAffinity
            set_aff.argtypes = [wintypes.HWND, wintypes.DWORD]
            set_aff.restype = wintypes.BOOL
            set_aff(hwnd, WDA_EXCLUDEFROMCAPTURE)
        except Exception:
            logging.getLogger(__name__).debug("Failed to apply native overlay flags", exc_info=True)

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        self.apply_win32_overlay_flags(click_through=True)
        _native_geometry(self, self._virtual_rect)

    @property
    def active_items(self) -> list[OverlayItem]:
        return list(self._items.values())

    @property
    def confirmation_modal(self) -> ConfirmationModalState | None:
        return self._confirm_modal

    def apply_ipc_message(self, payload: dict[str, Any], now: float | None = None) -> None:
        """Apply a decoded IPC message from Brain immediately on the Qt GUI thread."""
        ts = time.monotonic() if now is None else now
        mtype = payload.get("type", "")
        data = payload.get("data") or {}

        if mtype == "overlay.status":
            try:
                self._status_state = OverlayState(str(data.get("state", "idle")))
            except ValueError:
                self._status_state = OverlayState.IDLE
            self._status_mode = str(data.get("mode", self._status_mode))
            self._status_text = str(data.get("text", ""))
            if self._status_state != OverlayState.IDLE and not self._anim_timer.isActive():
                self._anim_timer.start()
            self.update()
            return

        if mtype == "overlay.clear":
            prev_modal = self._confirm_modal
            self._modal_surface.hide()
            self._items.clear()
            self._confirm_modal = None
            self.apply_win32_overlay_flags(click_through=True)
            self._anim_timer.stop()
            self.update()
            if prev_modal is not None and self._on_confirm_response is not None:
                self._on_confirm_response(prev_modal.request_id, False)
            return

        if mtype == "overlay.draw":
            item_id = str(data.get("id", f"item-{len(self._items) + 1}"))
            kind = str(data.get("kind", "box"))
            text = str(data.get("text", ""))
            is_dashed = bool(data.get("dashed", False)) or text.upper().startswith(("[DRY-RUN]", "DRY-RUN:"))
            default_dur = 650 if kind == "ripple" else 6000
            item = OverlayItem(
                item_id=item_id,
                kind=kind,
                created_at=ts,
                duration_ms=int(data.get("duration_ms", default_dur)),
                color=ACCENTS["dry_run"] if is_dashed else str(data.get("color", ACCENTS.get(self._status_mode, ACCENTS["guide"]))),
                text=text,
                rect=Rect.from_dict(data["rect"]) if data.get("rect") else None,
                x1=int(data.get("x1", data.get("x", 0))),
                y1=int(data.get("y1", data.get("y", 0))),
                x2=int(data.get("x2", 0)),
                y2=int(data.get("y2", 0)),
                target_rect=Rect.from_dict(data["target_rect"]) if data.get("target_rect") else None,
                dashed=is_dashed,
            )
            self._items[item_id] = item
            self._recompute_callout_layout()
            if not self._anim_timer.isActive():
                self._anim_timer.start()
            self.update()
            return

        if mtype == "overlay.confirm":
            prev_modal = self._confirm_modal
            self._confirm_modal = ConfirmationModalState(
                request_id=str(data.get("request_id", "")),
                title=str(data.get("title", "Confirm Action")),
                action_summary=str(data.get("action_summary", "")),
                reason=str(data.get("reason", "")),
                created_at=ts,
                timeout_s=float(data.get("timeout_s", 45.0)),
            )
            self._status_state = OverlayState.CONFIRM
            self._status_text = "Waiting for confirmation"
            self._pill_surface.hide()
            if not self._anim_timer.isActive():
                self._anim_timer.start()
            self.update()
            if prev_modal is not None and self._on_confirm_response is not None:
                self._on_confirm_response(prev_modal.request_id, False)
            return

        if mtype == "overlay.confirm_cancel":
            req_id = str(data.get("request_id", ""))
            if self._confirm_modal is not None and (not req_id or self._confirm_modal.request_id == req_id):
                self._confirm_modal = None
                self._modal_surface.hide()
                self.apply_win32_overlay_flags(click_through=True)
                self._status_state = OverlayState.IDLE
                self._status_text = str(data.get("reason", "Cancelled"))
                self.update()
            return

    def resolve_confirmation(self, approved: bool) -> None:
        modal = self._confirm_modal
        if modal is None:
            return
        approved = approved and time.monotonic() - modal.created_at < modal.timeout_s
        req_id = modal.request_id
        self._confirm_modal = None
        self._modal_surface.hide()
        self.apply_win32_overlay_flags(click_through=True)
        self._status_state = OverlayState.IDLE
        self._status_text = "Approved" if approved else "Cancelled"
        if self._on_confirm_response is not None:
            self._on_confirm_response(req_id, approved)
        self.update()

    def _recompute_callout_layout(self) -> None:
        """Run collision-avoidance layout across all callout and highlight notes."""
        local_bounds = Rect(0, 0, self._virtual_rect.width, self._virtual_rect.height)
        # Reserve every target before placing the first card, including later IPC items.
        # Reserve top status pill area so callouts never collide with the status pill
        occupied: list[Rect] = [Rect(max(0, local_bounds.width // 2 - 200), 8, 400, 52)]
        occupied.extend(
            self._to_local_rect(r).expanded(6)
            for it in self._items.values()
            if (r := it.target_rect or it.rect) is not None
        )
        if self._pill_stop_rect.width:
            occupied.append(self._pill_stop_rect.expanded(6))
        font = QFont("Segoe UI", 10)
        fm = QFontMetrics(font)

        for item in self._items.values():
            target = item.target_rect or item.rect
            anchor = target.center if target else (item.x1, item.y1)
            local_bounds = self._local_screen(*anchor)
            if item.kind == "callout" and item.text:
                text_w = min(320, max(120, fm.horizontalAdvance(item.text) + 28))
                wrapped = fm.boundingRect(
                    QRect(0, 0, max(40, text_w - 24), 600),
                    Qt.TextFlag.TextWordWrap,
                    item.text,
                )
                card_h = max(36, wrapped.height() + 18)
                ax = self._to_local_x(item.x1)
                ay = self._to_local_y(item.y1)
                t_rect = self._to_local_rect(item.target_rect) if item.target_rect else None
                placed = place_callout_rect(
                    anchor_x=ax,
                    anchor_y=ay,
                    card_width=text_w,
                    card_height=card_h,
                    screen_bounds=local_bounds,
                    occupied=occupied,
                    target_rect=t_rect,
                    gap=68 if t_rect else 14,
                )
                item.placed_card_rect = placed
                occupied.append(placed.expanded(6))
            elif item.kind in ("highlight", "box") and item.rect and item.text:
                local_r = self._to_local_rect(item.rect)
                text_w = min(340, max(140, fm.horizontalAdvance(item.text) + 28))
                wrapped = fm.boundingRect(
                    QRect(0, 0, max(40, text_w - 24), 600),
                    Qt.TextFlag.TextWordWrap,
                    item.text,
                )
                card_h = max(40, wrapped.height() + 18)
                placed = place_callout_rect(
                    anchor_x=local_r.center_x,
                    anchor_y=local_r.y,
                    card_width=text_w,
                    card_height=card_h,
                    screen_bounds=local_bounds,
                    occupied=occupied,
                    target_rect=local_r,
                )
                item.placed_card_rect = placed
                occupied.append(placed.expanded(6))

    def _local_screen(self, x: int, y: int) -> Rect:
        screen = next((m for m in self._monitors if m.contains(x, y)), self._virtual_rect)
        return self._to_local_rect(screen)

    def _snap_pill(self) -> None:
        pill = self._pill_stop_rect
        b = self._local_screen(
            pill.center_x + self._virtual_rect.x, pill.center_y + self._virtual_rect.y
        )
        self._pill_position = min(
            [
                QPoint(b.x + 12, pill.y),
                QPoint(b.right - pill.width - 12, pill.y),
                QPoint(pill.x, b.y + 12),
                QPoint(pill.x, b.bottom - pill.height - 12),
            ],
            key=lambda p: (p - QPoint(pill.x, pill.y)).manhattanLength(),
        )
        self.update()

    def _tick(self) -> None:
        now = time.monotonic()
        expired = [k for k, v in self._items.items() if v.opacity(now) <= 0.0]
        for k in expired:
            self._items.pop(k, None)
        if self._confirm_modal is not None:
            if (now - self._confirm_modal.created_at) >= self._confirm_modal.timeout_s:
                self.resolve_confirmation(False)
        if not self._items and self._confirm_modal is None and self._status_state not in (OverlayState.ACTING,OverlayState.THINKING,OverlayState.LISTENING):
            self._anim_timer.stop()
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        px, py = int(pos.x()), int(pos.y())
        if self._confirm_modal and event.button() == Qt.MouseButton.LeftButton:
            self._modal_click(px, py)
            return
        super().mousePressEvent(event)

    def _modal_click(self, px: int, py: int) -> None:
        if self._confirm_modal is not None:
            # Deny / Cancel always works immediately (parity with Esc key).
            if self._confirm_modal.deny_rect.contains(px, py):
                self.resolve_confirmation(False)
                return
            # 350 ms anti-typeahead guard so stray clicks right when modal appears cannot self-approve
            if (time.monotonic() - self._confirm_modal.created_at) >= 0.35:
                if self._confirm_modal.approve_rect.contains(px, py):
                    self.resolve_confirmation(True)
                    return

    def _sync_surface(self) -> None:
        if not self.isVisible() or sys.platform != "win32":
            return
        modal = self._confirm_modal
        rect = modal.card_rect if modal else self._pill_stop_rect
        surface = self._modal_surface if modal else self._pill_surface
        if rect.width <= 0 or rect.height <= 0:
            surface.hide()
            return
        new_rect = Rect(
            rect.x + self._virtual_rect.x, rect.y + self._virtual_rect.y, rect.width, rect.height
        )
        if not surface.isVisible() or getattr(surface, "_last_rect", None) != new_rect:
            _native_geometry(surface, new_rect)
            surface._last_rect = new_rect
        if not surface.isVisible():
            surface.show()
            _native_geometry(surface, new_rect)
            if modal:
                surface.activateWindow()
                surface.setFocus()

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        if sys.platform == "win32":
            painter.scale(1 / self.devicePixelRatioF(), 1 / self.devicePixelRatioF())
        self.render_overlay(painter, now=time.monotonic())
        painter.end()
        self._sync_surface()

    def render_to_image(self, now: float | None = None) -> QImage:
        """Render the complete overlay to an ARGB32 QImage (for deterministic headless GUI tests)."""
        img = QImage(
            self._virtual_rect.width,
            self._virtual_rect.height,
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        img.fill(Qt.GlobalColor.transparent)
        painter = QPainter(img)
        self.render_overlay(painter, now=now)
        painter.end()
        return img

    def render_overlay(self, painter: QPainter, now: float | None = None) -> None:
        """Paint all active boxes, curved arrows, spotlights, callouts, status pill, and confirm modal."""
        ts = time.monotonic() if now is None else now
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        local_bounds = Rect(0, 0, self._virtual_rect.width, self._virtual_rect.height)

        # 1. Dimmed spotlight backdrops first
        highlights = [it for it in self._items.values() if it.kind == "highlight" and it.rect]
        if highlights:
            full_path = QPainterPath()
            full_path.addRect(QRectF(0, 0, local_bounds.width, local_bounds.height))
            cutout = QPainterPath()
            max_op = 0.0
            for hl in highlights:
                op = hl.opacity(ts)
                max_op = max(max_op, op)
                if op > 0 and hl.rect is not None:
                    lr = self._to_local_rect(hl.rect).expanded(6)
                    cutout.addRoundedRect(QRectF(lr.x, lr.y, lr.width, lr.height), 10.0, 10.0)
            if max_op > 0:
                dim_path = full_path.subtracted(cutout)
                painter.fillPath(dim_path, QColor(8, 12, 22, int(135 * max_op)))

        # 2. Boxes, highlights, arrows, callouts, and click ripples
        for item in self._items.values():
            op = item.opacity(ts)
            if op <= 0.0:
                continue
            painter.save()
            painter.setOpacity(op)
            if item.kind in ("box", "highlight") and item.rect is not None:
                self._paint_box(painter, item, local_bounds)
            elif item.kind == "arrow":
                self._paint_arrow(painter, item, local_bounds)
            elif item.kind == "callout":
                self._paint_callout(painter, item)
            elif item.kind == "ripple":
                self._paint_ripple(painter, item, ts)
            painter.restore()

        # 3. Floating status pill (top-center)
        self._paint_status_pill(painter, local_bounds, ts)

        # 4. Interactive safety confirmation card (center screen)
        if self._confirm_modal is not None:
            self._paint_confirm_modal(painter, local_bounds, self._confirm_modal)

    def _paint_ripple(self, painter: QPainter, item: OverlayItem, now: float) -> None:
        """Render a smooth cubic-out expanding target click ripple."""
        lx = float(self._to_local_x(item.x1))
        ly = float(self._to_local_y(item.y1))
        dur_ms = max(200.0, float(item.duration_ms))
        progress = max(0.0, min(1.0, ((now - item.created_at) * 1000.0) / dur_ms))
        eased = 1.0 - (1.0 - progress) ** 3
        radius = 6.0 + 30.0 * eased
        fade = max(0.0, 1.0 - progress)

        base = QColor(item.color)
        outer = QColor(base)
        outer.setAlpha(int(220 * fade))
        painter.setPen(QPen(outer, 2.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QPointF(lx, ly), radius, radius)

        inner = QColor(base)
        inner.setAlpha(int(120 * fade))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(inner)
        painter.drawEllipse(QPointF(lx, ly), max(3.0, radius * 0.25), max(3.0, radius * 0.25))

    def _paint_box(self, painter: QPainter, item: OverlayItem, bounds: Rect) -> None:
        assert item.rect is not None
        lr = self._to_local_rect(item.rect)
        base_color = QColor(item.color)

        # Outer soft glow (3 concentric strokes; Dry-Run preview uses crisp dashed inner stroke)
        for idx, (width_px, alpha) in enumerate(((10, 35), (6, 75), (2.5, 240))):
            c = QColor(base_color)
            c.setAlpha(alpha)
            pen = QPen(c, width_px)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            if item.dashed and idx == 2:
                pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(lr.x, lr.y, lr.width, lr.height), 8.0, 8.0)

        # Subtle tinted interior fill
        fill = QColor(base_color)
        fill.setAlpha(20 if item.dashed else 28)
        painter.fillRect(QRectF(lr.x + 1, lr.y + 1, max(1, lr.width - 2), max(1, lr.height - 2)), fill)

        # Label pill clamped within bounds
        if item.text:
            if item.placed_card_rect is not None:
                self._paint_card(painter, item.placed_card_rect, item.text, base_color)
            else:
                font = QFont("Segoe UI", 9, QFont.Weight.DemiBold)
                painter.setFont(font)
                fm = QFontMetrics(font)
                tw = fm.horizontalAdvance(item.text) + 18
                th = fm.height() + 8
                badge = clamp_rect_to_bounds(Rect(lr.x, lr.y - th - 6, tw, th), bounds, margin=8)
                bg = QColor(36, 26, 12, 235) if item.dashed else QColor(15, 23, 42, 230)
                painter.setPen(QPen(base_color, 1.5))
                painter.setBrush(bg)
                painter.drawRoundedRect(QRectF(badge.x, badge.y, badge.width, badge.height), 6.0, 6.0)
                painter.setPen(QColor("#FEF3C7") if item.dashed else QColor("#F8FAFC"))
                painter.drawText(
                    QRect(badge.x + 9, badge.y, badge.width - 18, badge.height),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    item.text,
                )

    def _paint_arrow(self, painter: QPainter, item: OverlayItem, bounds: Rect) -> None:
        x1, y1 = float(self._to_local_x(item.x1)), float(self._to_local_y(item.y1))
        x2, y2 = float(self._to_local_x(item.x2)), float(self._to_local_y(item.y2))
        dx, dy = x2 - x1, y2 - y1
        dist = math.hypot(dx, dy)
        if dist < 4.0:
            return

        # Subtle curve perpendicular to line segment
        mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        curve_offset = min(48.0, dist * 0.16)
        nx, ny = -dy / dist, dx / dist
        cx, cy = mx + nx * curve_offset, my + ny * curve_offset

        path = QPainterPath(QPointF(x1, y1))
        path.quadTo(QPointF(cx, cy), QPointF(x2, y2))

        base_color = QColor(item.color)
        for width_px, alpha in ((8.0, 50), (3.2, 245)):
            c = QColor(base_color)
            c.setAlpha(alpha)
            pen = QPen(c, width_px, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)

        # Arrowhead aligned with tangent at end of quadratic Bezier (from control point -> end)
        angle = math.atan2(y2 - cy, x2 - cx)
        head_len = 15.0
        spread = math.radians(26.0)
        p1 = QPointF(x2 - head_len * math.cos(angle - spread), y2 - head_len * math.sin(angle - spread))
        p2 = QPointF(x2 - head_len * math.cos(angle + spread), y2 - head_len * math.sin(angle + spread))
        head = QPainterPath(QPointF(x2, y2))
        head.lineTo(p1)
        head.lineTo(p2)
        head.closeSubpath()
        painter.fillPath(head, base_color)

        if item.text:
            font = QFont("Segoe UI", 9, QFont.Weight.DemiBold)
            painter.setFont(font)
            fm = QFontMetrics(font)
            tw = fm.horizontalAdvance(item.text) + 18
            th = fm.height() + 8
            # Quadratic midpoint at t=0.5
            qx = int(0.25 * x1 + 0.5 * cx + 0.25 * x2)
            qy = int(0.25 * y1 + 0.5 * cy + 0.25 * y2)
            arrow_screen = self._local_screen(qx + self._virtual_rect.x, qy + self._virtual_rect.y)
            badge = clamp_rect_to_bounds(Rect(qx - tw // 2, qy - th - 6, tw, th), arrow_screen, margin=8)
            self._paint_card(painter, badge, item.text, base_color)

    def _paint_callout(self, painter: QPainter, item: OverlayItem) -> None:
        if item.placed_card_rect is None:
            return
        card = item.placed_card_rect
        ax = self._to_local_x(item.x1)
        ay = self._to_local_y(item.y1)
        base_color = QColor(item.color)

        # Leader line connecting anchor to nearest edge of callout card
        if item.target_rect:
            target = self._to_local_rect(item.target_rect)
            ax = max(target.x, min(target.right, card.center_x))
            ay = max(target.y, min(target.bottom, card.center_y))
        leader = OverlayItem(
            "leader",
            "arrow",
            item.created_at,
            color=item.color,
            x1=card.center_x + self._virtual_rect.x,
            y1=card.center_y + self._virtual_rect.y,
            x2=ax + self._virtual_rect.x,
            y2=ay + self._virtual_rect.y,
        )
        local_bounds = Rect(0, 0, self._virtual_rect.width, self._virtual_rect.height)
        self._paint_arrow(painter, leader, local_bounds)

        scale = 0.95 + 0.05 * painter.opacity()
        painter.translate(card.center_x, card.center_y)
        painter.scale(scale, scale)
        painter.translate(-card.center_x, -card.center_y)
        self._paint_card(painter, card, item.text, base_color)

    def _paint_card(self, painter: QPainter, rect: Rect, text: str, accent: QColor) -> None:
        painter.setPen(QPen(accent, 1.0))
        painter.setBrush(QColor(22, 32, 46, 253))
        painter.drawRoundedRect(QRectF(rect.x, rect.y, rect.width, rect.height), 9.0, 9.0)
        font = QFont("Segoe UI", 10)
        painter.setFont(font)
        painter.setPen(QColor("#F8FAFC"))
        painter.drawText(
            QRect(rect.x + 12, rect.y + 6, max(1, rect.width - 24), max(1, rect.height - 12)),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap,
            text,
        )

    def _paint_status_pill(self, painter: QPainter, bounds: Rect, ts: float) -> None:
        mode_tag = self._status_mode.upper().replace("_", "-")
        active_hint = (
            "  [Esc×2]"
            if self._status_state in (OverlayState.LISTENING, OverlayState.THINKING, OverlayState.ACTING)
            else ""
        )
        label = f"{mode_tag}  •  {self._status_text or self._status_state.value.title()}{active_hint}"
        font = QFont("Segoe UI", 9, QFont.Weight.DemiBold)
        painter.setFont(font)
        fm = QFontMetrics(font)
        pill_w = min(bounds.width - 32, max(190, fm.horizontalAdvance(label) + 56))
        pill_h = 34
        px = bounds.width // 2 - pill_w // 2
        py = 12
        pos = self._pill_position
        screen = self._local_screen(0, 0)
        if pos is not None:
            px, py = pos.x(), pos.y()
            screen = self._local_screen(px + self._virtual_rect.x, py + self._virtual_rect.y)
        else:
            px, py = screen.center_x - pill_w // 2, screen.y + 12
        placed = clamp_rect_to_bounds(Rect(px, py, pill_w, pill_h), screen)
        px, py, pill_w = placed.x, placed.y, placed.width
        label = fm.elidedText(label, Qt.TextElideMode.ElideRight, pill_w - 44)

        border_hex = (
            ALERT
            if self._status_state == OverlayState.CONFIRM
            else (
                "#EF4444"
                if self._status_state in (OverlayState.STOPPED, OverlayState.ERROR)
                else MODE_BORDER_COLORS.get(self._status_mode, "#38BDF8")
            )
        )
        border_col = QColor(border_hex)
        border_col.setAlpha(185)
        painter.setPen(QPen(border_col, 1.5))
        painter.setBrush(QColor(15, 23, 42, 232))
        painter.drawRoundedRect(QRectF(px, py, pill_w, pill_h), 17.0, 17.0)

        painter.setPen(Qt.PenStyle.NoPen)
        dot_color = QColor(border_hex)
        dot_color.setAlpha(int(211 + 44 * math.sin(ts * 3.4)))
        painter.setBrush(dot_color)
        painter.drawEllipse(QPointF(px + 18, py + pill_h / 2.0), 5.0, 5.0)

        painter.setPen(QColor("#F1F5F9"))
        painter.drawText(
            QRect(px + 32, py, pill_w - 44, pill_h),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            label,
        )
        if self._pill_stop_rect != placed:
            self._pill_stop_rect = placed
            self._recompute_callout_layout()

    def _paint_confirm_modal(
        self, painter: QPainter, bounds: Rect, modal: ConfirmationModalState
    ) -> None:
        # Subtle modal backdrop dim
        painter.fillRect(QRect(0, 0, bounds.width, bounds.height), QColor(8, 12, 22, 110))

        screen = self._local_screen(0, 0)
        card_w = min(480, max(280, screen.width - 40))
        body_font = QFont("Segoe UI", 10)
        body_fm = QFontMetrics(body_font)
        body_text = f"{modal.reason}\nAction: {modal.action_summary}"
        body_bounds = body_fm.boundingRect(
            QRect(0, 0, max(120, card_w - 40), 420),
            Qt.TextFlag.TextWordWrap,
            body_text,
        )
        body_h = max(68, min(260, body_bounds.height() + 10))
        card_h = min(max(190, body_h + 122), max(190, screen.height - 60))
        cx = screen.center_x - card_w // 2
        cy = screen.center_y - card_h // 2
        modal.card_rect = Rect(cx, cy, card_w, card_h)

        painter.setPen(QPen(QColor(ALERT), 2.0))
        painter.setBrush(QColor(15, 23, 42, 248))
        painter.drawRoundedRect(QRectF(cx, cy, card_w, card_h), 14.0, 14.0)

        title_font = QFont("Segoe UI", 12, QFont.Weight.Bold)
        painter.setFont(title_font)
        painter.setPen(QColor(ALERT))
        painter.drawText(
            QRect(cx + 20, cy + 16, card_w - 40, 28),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            modal.title,
        )

        painter.setFont(body_font)
        painter.setPen(QColor("#E2E8F0"))
        painter.drawText(
            QRect(cx + 20, cy + 48, card_w - 40, body_h),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
            body_text,
        )

        btn_w = min(164, (card_w - 48) // 2)
        btn_h = 38
        btn_y = cy + card_h - btn_h - 18
        deny_rect = Rect(cx + card_w - btn_w * 2 - 32, btn_y, btn_w, btn_h)
        approve_rect = Rect(cx + card_w - btn_w - 20, btn_y, btn_w, btn_h)
        modal.deny_rect = deny_rect
        modal.approve_rect = approve_rect

        # Deny button
        painter.setPen(QPen(QColor("#EF4444"), 1.5))
        painter.setBrush(QColor(127, 29, 29, 210))
        painter.drawRoundedRect(
            QRectF(deny_rect.x, deny_rect.y, deny_rect.width, deny_rect.height), 8.0, 8.0
        )
        painter.setPen(QColor("#FEE2E2"))
        painter.drawText(
            QRect(deny_rect.x, deny_rect.y, deny_rect.width, deny_rect.height),
            Qt.AlignmentFlag.AlignCenter,
            "Cancel  ·  Esc",
        )

        # Approve button
        painter.setPen(QPen(QColor("#22C55E"), 1.5))
        painter.setBrush(QColor(20, 83, 45, 220))
        painter.drawRoundedRect(
            QRectF(approve_rect.x, approve_rect.y, approve_rect.width, approve_rect.height),
            8.0,
            8.0,
        )
        painter.setPen(QColor("#DCFCE7"))
        painter.drawText(
            QRect(approve_rect.x, approve_rect.y, approve_rect.width, approve_rect.height),
            Qt.AlignmentFlag.AlignCenter,
            "Allow once  ·  Enter",
        )
