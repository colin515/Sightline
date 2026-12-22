"""Thread-safe Qt6 OverlayBridge connecting an asyncio Brain worker thread directly to SightlineOverlayWindow."""

from __future__ import annotations

import asyncio
import threading
import uuid
from typing import Any

from PySide6.QtCore import QObject, Signal

from sightline.models import OverlayState, Rect
from sightline.overlay.overlay_app import SightlineOverlayWindow


class _OverlaySignalBus(QObject):
    """Qt signal emitter marshaling thread-safe messages onto the GUI main thread."""

    message_received = Signal(dict)


class QtDirectOverlayBridge:
    """In-process thread-safe OverlayBridge backed directly by a live SightlineOverlayWindow.

    Allows the asyncio Brain loop running on a worker thread to draw boxes, arrows,
    spotlights, callouts, status pill updates, and interactive safety confirmation modals
    on the Qt GUI thread with sub-millisecond latency and zero extra subprocess overhead.
    """

    def __init__(self, window: SightlineOverlayWindow) -> None:
        self.window = window
        self._bus = _OverlaySignalBus()
        self._bus.message_received.connect(self._on_gui_message)
        self._lock = threading.Lock()
        self._pending_confirms: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Future[bool]]] = {}
        self.window._on_confirm_response = self._handle_confirm_from_gui

    def _on_gui_message(self, payload: dict[str, Any]) -> None:
        self.window.apply_ipc_message(payload)

    def _handle_confirm_from_gui(self, request_id: str, approved: bool) -> None:
        with self._lock:
            entry = self._pending_confirms.pop(request_id, None)
        if entry is not None:
            loop, fut = entry
            def settle() -> None:
                if not fut.done():
                    fut.set_result(approved)
            if not loop.is_closed():
                loop.call_soon_threadsafe(settle)

    def _emit(self, msg_type: str, data: dict[str, Any]) -> None:
        self._bus.message_received.emit({"type": msg_type, "data": data})

    async def set_status(self, state: OverlayState, mode: str, text: str = "") -> None:
        self._emit("overlay.status", {"state": state.value, "mode": mode, "text": text})

    async def draw_box(
        self,
        rect: Rect,
        label: str = "",
        color: str = "#38BDF8",
        duration_ms: int = 6000,
        item_id: str | None = None,
    ) -> None:
        self._emit(
            "overlay.draw",
            {
                "id": item_id or uuid.uuid4().hex[:8],
                "kind": "box",
                "rect": rect.to_dict(),
                "text": label,
                "color": color,
                "duration_ms": duration_ms,
            },
        )

    async def draw_arrow(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        label: str = "",
        color: str = "#38BDF8",
        duration_ms: int = 6000,
        item_id: str | None = None,
    ) -> None:
        self._emit(
            "overlay.draw",
            {
                "id": item_id or uuid.uuid4().hex[:8],
                "kind": "arrow",
                "x1": x1,
                "y1": y1,
                "x2": x2,
                "y2": y2,
                "text": label,
                "color": color,
                "duration_ms": duration_ms,
            },
        )

    async def highlight(
        self,
        rect: Rect,
        note: str = "",
        duration_ms: int = 6000,
        item_id: str | None = None,
    ) -> None:
        self._emit(
            "overlay.draw",
            {
                "id": item_id or uuid.uuid4().hex[:8],
                "kind": "highlight",
                "rect": rect.to_dict(),
                "text": note,
                "color": "#38BDF8",
                "duration_ms": duration_ms,
            },
        )

    async def callout(
        self,
        x: int,
        y: int,
        text: str,
        duration_ms: int = 6000,
        target_rect: Rect | None = None,
        item_id: str | None = None,
    ) -> None:
        self._emit(
            "overlay.draw",
            {
                "id": item_id or uuid.uuid4().hex[:8],
                "kind": "callout",
                "x": x,
                "y": y,
                "text": text,
                "target_rect": target_rect.to_dict() if target_rect else None,
                "color": "#38BDF8",
                "duration_ms": duration_ms,
            },
        )

    async def clear_overlays(self) -> None:
        self._emit("overlay.clear", {})

    async def click_ripple(
        self,
        x: int,
        y: int,
        color: str = "#38BDF8",
        duration_ms: int = 550,
    ) -> None:
        self._emit(
            "overlay.draw",
            {
                "id": f"rip-{uuid.uuid4().hex[:8]}",
                "kind": "ripple",
                "x": x,
                "y": y,
                "color": color,
                "duration_ms": duration_ms,
            },
        )

    async def request_confirmation(
        self,
        title: str,
        action_summary: str,
        reason: str,
        timeout_s: float = 45.0,
    ) -> bool:
        req_id = uuid.uuid4().hex[:10]
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[bool] = loop.create_future()
        with self._lock:
            self._pending_confirms[req_id] = (loop, fut)
        self._emit(
            "overlay.confirm",
            {
                "request_id": req_id,
                "title": title,
                "action_summary": action_summary,
                "reason": reason,
                "timeout_s": timeout_s,
            },
        )
        try:
            return await asyncio.wait_for(fut, timeout=timeout_s)
        except TimeoutError:
            self._emit("overlay.confirm_cancel", {"request_id": req_id, "reason": "Timed out"})
            return False
        except asyncio.CancelledError:
            self._emit("overlay.confirm_cancel", {"request_id": req_id, "reason": "Cancelled"})
            raise
        finally:
            with self._lock:
                self._pending_confirms.pop(req_id, None)
