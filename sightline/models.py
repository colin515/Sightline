"""Core strongly-typed domain models for Sightline."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class OperationMode(StrEnum):
    """Hardcoded safety operating modes."""

    GUIDE = "guide"
    DRY_RUN = "dry_run"
    BACKGROUND = "background"
    DRIVE = "drive"


class RiskLevel(StrEnum):
    """Risk classification returned by SafetyGate."""

    SAFE = "safe"
    CONFIRM = "confirm"
    DENY = "deny"


class CoordinateSpace(StrEnum):
    """Coordinate space emitted by the VLM."""

    NORM1000 = "norm1000"
    PIXELS = "pixels"


class OverlayState(StrEnum):
    """Visual state of the floating status pill."""

    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    ACTING = "acting"
    GUIDE = "guide"
    CONFIRM = "confirm"
    STOPPED = "stopped"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class Rect:
    """Axis-aligned rectangle in physical screen pixels."""

    x: int
    y: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    @property
    def center_x(self) -> int:
        return self.x + self.width // 2

    @property
    def center_y(self) -> int:
        return self.y + self.height // 2

    @property
    def center(self) -> tuple[int, int]:
        return (self.center_x, self.center_y)

    @property
    def area(self) -> int:
        return max(0, self.width) * max(0, self.height)

    def contains(self, px: int, py: int) -> bool:
        return self.x <= px < self.right and self.y <= py < self.bottom

    def intersects(self, other: Rect) -> bool:
        return (
            self.x < other.right
            and self.right > other.x
            and self.y < other.bottom
            and self.bottom > other.y
        )

    def expanded(self, pad: int) -> Rect:
        return Rect(
            x=self.x - pad,
            y=self.y - pad,
            width=max(1, self.width + 2 * pad),
            height=max(1, self.height + 2 * pad),
        )

    def to_dict(self) -> dict[str, int]:
        return {"x": self.x, "y": self.y, "width": self.width, "height": self.height}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Rect:
        return cls(
            x=int(data["x"]),
            y=int(data["y"]),
            width=int(data["width"]),
            height=int(data["height"]),
        )


@dataclass(frozen=True, slots=True)
class MonitorInfo:
    """Physical display geometry and per-monitor DPI scaling metadata."""

    index: int
    name: str
    rect: Rect
    dpi_x: int = 96
    dpi_y: int = 96
    is_primary: bool = False

    @property
    def scale(self) -> float:
        return round(self.dpi_x / 96.0, 4)


@dataclass(frozen=True, slots=True)
class UIElement:
    """Single interactive or structural Windows UI Automation element."""

    element_id: int
    role: str
    name: str
    rect: Rect
    value: str = ""
    enabled: bool = True
    focused: bool = False
    is_password: bool = False
    layer: str = "content"  # menu | popover | dialog | content
    automation_id: str = ""
    class_name: str = ""
    window_title: str = ""
    process_name: str = ""
    supports_invoke: bool = False
    supports_value: bool = False
    supports_toggle: bool = False
    supports_select: bool = False
    window_handle: int = 0
    runtime_id: tuple[int, ...] = ()

    @property
    def tag(self) -> str:
        return f"#{self.element_id}"


@dataclass(frozen=True, slots=True)
class UISnapshot:
    """Numbered accessibility snapshot captured for a single turn."""

    elements: tuple[UIElement, ...]
    foreground_window: str = ""
    foreground_process: str = ""
    focused_element_id: int | None = None
    tree_hash: str = ""
    timestamp: float = 0.0

    def by_id(self, element_id: int) -> UIElement | None:
        for el in self.elements:
            if el.element_id == element_id:
                return el
        return None

    def password_rects(self) -> list[Rect]:
        return [el.rect for el in self.elements if el.is_password and el.rect.area > 0]


@dataclass(frozen=True, slots=True)
class ScreenFrame:
    """Captured screen frame with both physical geometry and model-ready image bytes."""

    frame_id: int
    timestamp: float
    monitor: MonitorInfo
    model_width: int
    model_height: int
    jpeg_bytes: bytes
    thumbnail_gray: bytes  # 96x60 raw grayscale bytes for ultra-fast diffing
    changed: bool = True
    diff_score: float = 0.0
    masked_password_count: int = 0


@dataclass(frozen=True, slots=True)
class ActionCommand:
    """Parsed, validated action emitted by instant router or streaming LineParser."""

    verb: str
    args: dict[str, Any] = field(default_factory=dict)
    raw_line: str = ""
    source: str = "llm"  # "instant" | "llm" | "recovery"

    @property
    def is_overlay_only(self) -> bool:
        return self.verb in {
            "draw_box",
            "draw_arrow",
            "highlight",
            "callout",
            "clear_overlays",
            "ask",
            "done",
            "wait",
        }

    @property
    def is_mutating(self) -> bool:
        return self.verb in {
            "click",
            "double_click",
            "type",
            "hotkey",
            "scroll",
            "focus",
        }


@dataclass(frozen=True, slots=True)
class SafetyVerdict:
    """Decision returned by SafetyGate for a single ActionCommand."""

    risk: RiskLevel
    reason: str
    requires_confirmation: bool = False
    denied: bool = False
    matched_rule: str = ""
    preview_label: str = ""


@dataclass(frozen=True, slots=True)
class VerificationResult:
    """Outcome of post-action diff verification."""

    verified: bool
    reason: str
    uia_changed: bool = False
    local_diff_score: float = 0.0
    global_diff_score: float = 0.0
    suggested_recovery: str = ""
    escalate_thinking: bool = False


@dataclass(slots=True)
class TurnRecord:
    """Structured telemetry record for one completed turn (redacted before persistence)."""

    turn_index: int
    thinking_enabled: bool
    actions_executed: list[str] = field(default_factory=list)
    verification_notes: list[str] = field(default_factory=list)
    llm_first_token_ms: float = 0.0
    llm_total_ms: float = 0.0
    capture_ms: float = 0.0
    uia_ms: float = 0.0


@dataclass(slots=True)
class TaskResult:
    """Final outcome of a Sightline agent run."""

    status: str  # "done" | "asked" | "stopped" | "denied" | "stuck" | "error"
    summary: str
    mode: OperationMode
    turns: int = 0
    used_instant_router: bool = False
    actions_run: list[str] = field(default_factory=list)
    turn_records: list[TurnRecord] = field(default_factory=list)
    elapsed_ms: float = 0.0
    error: str | None = None
