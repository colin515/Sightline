"""Typed platform abstraction interfaces for Sightline."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any, Protocol, runtime_checkable

from sightline.models import (
    MonitorInfo,
    OverlayState,
    Rect,
    ScreenFrame,
    UIElement,
    UISnapshot,
)


@runtime_checkable
class ScreenCapturer(Protocol):
    """Captures physical monitor frames with downscaling and diff detection."""

    def list_monitors(self) -> list[MonitorInfo]: ...

    def capture(
        self,
        monitor_index: int = 0,
        password_rects: list[Rect] | None = None,
    ) -> ScreenFrame: ...


@runtime_checkable
class UIAProvider(Protocol):
    """Extracts interactive Windows UI Automation elements and re-verifies bounds."""

    def snapshot(self, max_elements: int = 120) -> UISnapshot: ...

    def reverify_element(self, element: UIElement, tolerance_px: int = 6) -> UIElement | None: ...


@runtime_checkable
class InputDriver(Protocol):
    """Executes reliable mouse, keyboard, window focus, and UIA background actions."""

    def click(self, x: int, y: int, button: str = "left") -> None: ...

    def double_click(self, x: int, y: int) -> None: ...

    def type_text(
        self,
        text: str,
        submit: bool = False,
        cancel_check: Callable[[], bool] | None = None,
    ) -> None: ...

    def hotkey(self, keys: list[str]) -> None: ...

    def scroll(self, direction: str, amount: int) -> None: ...

    def focus_window(self, query: str) -> bool: ...

    def background_invoke(self, element: UIElement) -> bool: ...

    def background_set_value(self, element: UIElement, text: str, submit: bool = False) -> bool: ...


@runtime_checkable
class OverlayBridge(Protocol):
    """Sends visual annotations, status pill updates, and interactive confirmations to the overlay."""

    async def set_status(self, state: OverlayState, mode: str, text: str = "") -> None: ...

    async def draw_box(
        self,
        rect: Rect,
        label: str = "",
        color: str = "#38BDF8",
        duration_ms: int = 6000,
        item_id: str | None = None,
    ) -> None: ...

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
    ) -> None: ...

    async def highlight(
        self,
        rect: Rect,
        note: str = "",
        duration_ms: int = 6000,
        item_id: str | None = None,
    ) -> None: ...

    async def callout(
        self,
        x: int,
        y: int,
        text: str,
        duration_ms: int = 6000,
        target_rect: Rect | None = None,
        item_id: str | None = None,
    ) -> None: ...

    async def clear_overlays(self) -> None: ...

    async def request_confirmation(
        self,
        title: str,
        action_summary: str,
        reason: str,
        timeout_s: float = 45.0,
    ) -> bool: ...


@runtime_checkable
class LLMClient(Protocol):
    """Streaming local multimodal VLM client (Ollama qwen3.5:9b)."""

    async def warm_up(self) -> bool: ...

    def stream_chat(
        self,
        system_prompt: str,
        user_prompt: str,
        image_jpeg: bytes | None = None,
        enable_thinking: bool = False,
        temperature: float | None = None,
    ) -> AsyncIterator[str]: ...

    async def health(self) -> dict[str, Any]: ...
