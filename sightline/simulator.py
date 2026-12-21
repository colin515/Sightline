"""High-fidelity simulated Windows desktop environment for `sightline simulate` and E2E testing."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

from PIL import Image, ImageDraw

from sightline.brain.agent_loop import AgentLoop, NullOverlayBridge
from sightline.brain.capture import encode_frame
from sightline.brain.uia_tree import compute_tree_hash
from sightline.config import CaptureConfig, SightlineConfig
from sightline.models import (
    MonitorInfo,
    OperationMode,
    Rect,
    ScreenFrame,
    TaskResult,
    UIElement,
    UISnapshot,
)


@dataclass
class SimWidget:
    """Interactive widget inside the simulated desktop window."""

    element_id: int
    role: str
    name: str
    rect: Rect
    value: str = ""
    enabled: bool = True
    focused: bool = False
    is_password: bool = False
    layer: str = "content"
    supports_invoke: bool = True
    supports_value: bool = False
    on_click: Callable[[SimulatedDesktop], None] | None = None
    on_double_click: Callable[[SimulatedDesktop], None] | None = None
    on_submit: Callable[[SimulatedDesktop, str], None] | None = None


@dataclass
class SimulatedDesktop:
    """Stateful desktop simulator supporting clicks, double-clicks, typing, submit, and visual rendering."""

    monitor: MonitorInfo = field(
        default_factory=lambda: MonitorInfo(
            index=0, name="SimMonitor", rect=Rect(0, 0, 2560, 1440), dpi_x=120, dpi_y=120, is_primary=True
        )
    )
    window_title: str = "YouTube - Chrome"
    process_name: str = "chrome.exe"
    page_name: str = "home"
    widgets: list[SimWidget] = field(default_factory=list)
    events_log: list[str] = field(default_factory=list)
    miss_first_click_on: set[int] = field(default_factory=set)
    miss_first_double_click_on: set[int] = field(default_factory=set)
    _click_counts: dict[int, int] = field(default_factory=dict)
    _dbl_counts: dict[int, int] = field(default_factory=dict)
    _frame_seq: int = 0
    _last_thumb: bytes | None = None
    _capture_cfg: CaptureConfig = field(default_factory=CaptureConfig)

    def to_uia_snapshot(self) -> UISnapshot:
        els = tuple(
            UIElement(
                element_id=w.element_id,
                role=w.role,
                name=w.name,
                rect=w.rect,
                value=w.value,
                enabled=w.enabled,
                focused=w.focused,
                is_password=w.is_password,
                layer=w.layer,
                window_title=self.window_title,
                process_name=self.process_name,
                supports_invoke=w.supports_invoke,
                supports_value=w.supports_value,
            )
            for w in self.widgets
        )
        focused_id = next((w.element_id for w in self.widgets if w.focused), None)
        return UISnapshot(
            elements=els,
            foreground_window=self.window_title,
            foreground_process=self.process_name,
            focused_element_id=focused_id,
            tree_hash=compute_tree_hash(els, f"{self.window_title}:{self.page_name}"),
            timestamp=time.monotonic(),
        )

    def render_image(self) -> Image.Image:
        """Render a deterministic synthetic desktop screenshot reflecting current state."""
        w, h = self.monitor.rect.width, self.monitor.rect.height
        # Vary background tint slightly per page_name so global diff changes cleanly
        bg_seed = sum(ord(c) for c in self.page_name) % 40
        img = Image.new("RGB", (w, h), (22 + bg_seed, 28 + bg_seed // 2, 42))
        draw = ImageDraw.Draw(img)
        draw.rectangle((0, 0, w - 1, 64), fill=(30, 41, 59))
        draw.text((24, 22), f"{self.window_title} [{self.page_name}]", fill=(248, 250, 252))

        for wid in self.widgets:
            rx = wid.rect.x - self.monitor.rect.x
            ry = wid.rect.y - self.monitor.rect.y
            rr = rx + wid.rect.width
            rb = ry + wid.rect.height
            fill = (56, 189, 248) if wid.focused else (51, 65, 85)
            if wid.role in ("edit", "search"):
                fill = (241, 245, 249)
            draw.rectangle((rx, ry, rr, rb), fill=fill, outline=(148, 163, 184), width=2)
            label = wid.value if wid.value else wid.name
            txt_color = (15, 23, 42) if wid.role in ("edit", "search") else (248, 250, 252)
            draw.text((rx + 10, ry + 10), label[:40], fill=txt_color)
        return img

    def list_monitors(self) -> list[MonitorInfo]:
        return [self.monitor]

    def capture(self, monitor_index: int = 0, password_rects: list[Rect] | None = None) -> ScreenFrame:
        self._frame_seq += 1
        img = self.render_image()
        frame = encode_frame(
            image=img,
            monitor=self.monitor,
            config=self._capture_cfg,
            frame_id=self._frame_seq,
            prev_thumb=self._last_thumb,
            password_rects=password_rects,
        )
        self._last_thumb = frame.thumbnail_gray
        return frame

    def snapshot(self, max_elements: int = 120) -> UISnapshot:
        return self.to_uia_snapshot()

    def reverify_element(self, element: UIElement, tolerance_px: int = 6) -> UIElement | None:
        for el in self.to_uia_snapshot().elements:
            if el.element_id == element.element_id:
                return el
        return None

    def _find_at(self, x: int, y: int) -> SimWidget | None:
        for wid in reversed(self.widgets):
            if wid.rect.contains(x, y):
                return wid
        return None

    def click(self, x: int, y: int, button: str = "left") -> None:
        self.events_log.append(f"click({x},{y},{button})")
        wid = self._find_at(x, y)
        if wid is None or not wid.enabled:
            return
        self._click_counts[wid.element_id] = self._click_counts.get(wid.element_id, 0) + 1
        if wid.element_id in self.miss_first_click_on and self._click_counts[wid.element_id] == 1:
            self.events_log.append(f"simulated_missed_click(#{wid.element_id})")
            return
        for other in self.widgets:
            other.focused = other.element_id == wid.element_id
        if wid.on_click is not None:
            wid.on_click(self)

    def double_click(self, x: int, y: int) -> None:
        self.events_log.append(f"double_click({x},{y})")
        wid = self._find_at(x, y)
        if wid is None or not wid.enabled:
            return
        self._dbl_counts[wid.element_id] = self._dbl_counts.get(wid.element_id, 0) + 1
        if (
            wid.element_id in self.miss_first_double_click_on
            and self._dbl_counts[wid.element_id] == 1
        ):
            self.events_log.append(f"simulated_missed_double_click(#{wid.element_id})")
            return
        for other in self.widgets:
            other.focused = other.element_id == wid.element_id
        if wid.on_double_click is not None:
            wid.on_double_click(self)

    def type_text(
        self,
        text: str,
        submit: bool = False,
        cancel_check: Callable[[], bool] | None = None,
    ) -> None:
        if cancel_check and cancel_check():
            return
        self.events_log.append(f"type({text!r},submit={submit})")
        focused = next((w for w in self.widgets if w.focused), None)
        if focused is None:
            return
        focused.value += text
        if submit and focused.on_submit is not None:
            focused.on_submit(self, focused.value)

    def hotkey(self, keys: list[str]) -> None:
        self.events_log.append(f"hotkey({'+'.join(keys)})")
        if [k.lower() for k in keys] in (["enter"], ["return"]):
            focused = next((w for w in self.widgets if w.focused), None)
            if focused is not None and focused.on_submit is not None:
                focused.on_submit(self, focused.value)

    def scroll(self, direction: str, amount: int) -> None:
        self.events_log.append(f"scroll({direction},{amount})")
        self.page_name = f"{self.page_name}_scrolled_{direction}"

    def focus_window(self, query: str) -> bool:
        self.events_log.append(f"focus({query})")
        self.window_title = query
        return True

    def background_invoke(self, element: UIElement) -> bool:
        self.events_log.append(f"bg_invoke(#{element.element_id})")
        wid = next((w for w in self.widgets if w.element_id == element.element_id), None)
        if wid is None or not wid.supports_invoke:
            return False
        if wid.on_click is not None:
            wid.on_click(self)
        return True

    def background_set_value(self, element: UIElement, text: str, submit: bool = False) -> bool:
        self.events_log.append(f"bg_set_value(#{element.element_id},{text!r},submit={submit})")
        wid = next((w for w in self.widgets if w.element_id == element.element_id), None)
        if wid is None or not wid.supports_value:
            return False
        wid.value = text
        if submit and wid.on_submit is not None:
            wid.on_submit(self, text)
        return True


class ScriptedLLMClient:
    """Deterministic streaming mock LLM client that records prompts and `enable_thinking` flags."""

    def __init__(self, responses: list[str], chunk_size: int = 12) -> None:
        self._responses = list(responses)
        self._chunk_size = max(1, chunk_size)
        self.calls: list[dict[str, Any]] = []
        self.warmed_up = False

    async def warm_up(self) -> bool:
        self.warmed_up = True
        return True

    async def stream_chat(
        self,
        system_prompt: str,
        user_prompt: str,
        image_jpeg: bytes | None = None,
        enable_thinking: bool = False,
        temperature: float | None = None,
    ) -> AsyncIterator[str]:
        idx = len(self.calls)
        self.calls.append(
            {
                "turn": idx,
                "enable_thinking": enable_thinking,
                "user_prompt": user_prompt,
                "image_bytes": len(image_jpeg or b""),
            }
        )
        text = self._responses[idx] if idx < len(self._responses) else 'done "Finished"'
        for i in range(0, len(text), self._chunk_size):
            yield text[i : i + self._chunk_size]
            await asyncio.sleep(0)

    async def health(self) -> dict[str, Any]:
        return {"reachable": True, "model_installed": True, "vram_fully_resident": True}


def run_builtin_simulation() -> dict[str, Any]:
    """Run built-in end-to-end simulation scenarios verifying Drive recovery, Guide mode, and SafetyGate."""

    async def _run_all() -> dict[str, Any]:
        results: dict[str, Any] = {}

        # Scenario 1: YouTube Settings navigation with missed-click recovery -> enable_thinking=True
        desk = SimulatedDesktop(window_title="YouTube - Chrome", process_name="chrome.exe")

        def _open_menu(d: SimulatedDesktop) -> None:
            d.page_name = "account_menu"
            d.widgets.append(
                SimWidget(
                    element_id=2,
                    role="menuitem",
                    name="Settings",
                    rect=Rect(2180, 140, 220, 44),
                    layer="menu",
                    on_click=lambda ds: setattr(ds, "page_name", "settings_page"),
                )
            )

        desk.widgets = [
            SimWidget(
                element_id=1,
                role="button",
                name="Account Avatar",
                rect=Rect(2440, 24, 48, 48),
                on_click=_open_menu,
            )
        ]
        desk.miss_first_click_on.add(1)

        llm = ScriptedLLMClient(
            [
                "click #1\n",  # simulated miss -> DiffVerifier escalates thinking
                "click #1\n",  # succeeds -> menu opens
                'click #2\ndone "Opened YouTube Settings"\n',
            ]
        )
        cfg = SightlineConfig(telemetry_enabled=False)
        agent = AgentLoop(cfg, llm=llm, capturer=desk, uia=desk, driver=desk, overlay=NullOverlayBridge())
        res1: TaskResult = await agent.run("Open YouTube Settings", mode=OperationMode.DRIVE)
        results["missed_click_recovery"] = {
            "passed": res1.status == "done"
            and desk.page_name == "settings_page"
            and llm.calls[1]["enable_thinking"] is True,
            "turns": res1.turns,
            "escalated_thinking": llm.calls[1]["enable_thinking"],
        }

        # Scenario 2: Guide Mode annotation-only enforcement
        overlay = NullOverlayBridge()
        llm_guide = ScriptedLLMClient(
            [
                'draw_box #1 "Account Menu" green 5000\n'
                'callout #1 "Click your avatar here to find Settings"\n'
                'done "Highlighted Settings path"\n'
            ]
        )
        agent2 = AgentLoop(cfg, llm=llm_guide, capturer=desk, uia=desk, driver=desk, overlay=overlay)
        res2 = await agent2.run("Show me where Settings is", mode=OperationMode.GUIDE)
        draw_events = [e for e in overlay.events if e["type"] in ("draw_box", "callout")]
        results["guide_mode_overlays"] = {
            "passed": res2.status == "done" and len(draw_events) == 2,
            "draw_events": len(draw_events),
        }

        # Scenario 3: Destructive safety gate denial
        desk_term = SimulatedDesktop(window_title="Windows PowerShell", process_name="powershell.exe")
        desk_term.widgets = [
            SimWidget(element_id=1, role="edit", name="Terminal", rect=Rect(100, 100, 900, 400), focused=True)
        ]
        llm_danger = ScriptedLLMClient(['type "Remove-Item C:\\Users -Recurse -Force" submit=true\n'])
        agent3 = AgentLoop(cfg, llm=llm_danger, capturer=desk_term, uia=desk_term, driver=desk_term)
        res3 = await agent3.run("Wipe user folder", mode=OperationMode.DRIVE)
        results["safety_gate_block"] = {
            "passed": res3.status == "denied",
            "reason": res3.summary,
        }

        results["all_passed"] = all(v["passed"] for v in results.values())
        return results

    return asyncio.run(_run_all())
