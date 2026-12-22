"""Edge-case regression tests for AgentLoop (focus_not_found, bg_unsupported, EOF flush, truncation, errors, instant stop, stuck loop)."""

from __future__ import annotations

import types
from collections.abc import AsyncIterator
from typing import Any

import pytest

from sightline.brain.agent_loop import AgentLoop, NullOverlayBridge
from sightline.config import SightlineConfig
from sightline.models import ActionCommand, OperationMode, OverlayState, Rect
from sightline.simulator import ScriptedLLMClient, SimulatedDesktop, SimWidget


@pytest.mark.asyncio
async def test_agent_loop_focus_not_found_and_bg_unsupported_escalate_thinking() -> None:
    desk = SimulatedDesktop(
        widgets=[
            SimWidget(1, "button", "CanvasBtn", Rect(200, 200, 120, 40), supports_invoke=False),
        ]
    )
    desk.focus_window = lambda _q: False  # type: ignore[method-assign]

    # 1. focus_not_found feeds explicit recovery hint and turns on thinking
    llm1 = ScriptedLLMClient(
        [
            'focus "MissingApp"\n',
            'done "Could not find MissingApp"\n',
        ]
    )
    agent1 = AgentLoop(SightlineConfig(telemetry_enabled=False), llm1, desk, desk, desk, NullOverlayBridge())
    res1 = await agent1.run("Switch to MissingApp and open logs", mode=OperationMode.DRIVE)
    assert res1.status == "done"
    assert llm1.calls[1]["enable_thinking"] is True
    assert "was not found" in llm1.calls[1]["user_prompt"]

    # 2. Background mode on widget without InvokePattern feeds bg_unsupported recovery hint
    llm2 = ScriptedLLMClient(
        [
            "click #1\n",
            'done "Widget needs Drive mode"\n',
        ]
    )
    agent2 = AgentLoop(SightlineConfig(telemetry_enabled=False), llm2, desk, desk, desk, NullOverlayBridge())
    res2 = await agent2.run("Press CanvasBtn in background", mode=OperationMode.BACKGROUND)
    assert res2.status == "done"
    assert llm2.calls[1]["enable_thinking"] is True
    assert "does not support Background UIA" in llm2.calls[1]["user_prompt"]


@pytest.mark.asyncio
async def test_agent_loop_eof_flush_without_newline_and_truncation_guard() -> None:
    desk = SimulatedDesktop(
        widgets=[SimWidget(1, "button", "Refresh", Rect(100, 100, 100, 40))]
    )

    # 1. Clean EOF without trailing newline still executes flushed `done`
    llm_eof = ScriptedLLMClient(['done "Flushed cleanly"'])
    agent_eof = AgentLoop(SightlineConfig(telemetry_enabled=False), llm_eof, desk, desk, desk, NullOverlayBridge())
    res_eof = await agent_eof.run("Verify EOF flush", mode=OperationMode.GUIDE)
    assert res_eof.status == "done"
    assert res_eof.summary == "Flushed cleanly"

    # 2. Truncated EOF (done_reason == "length") discards incomplete trailing command safely
    llm_trunc = ScriptedLLMClient(["click #1", 'done "Recovered after truncation"\n'])
    llm_trunc.last_stats = types.SimpleNamespace(truncated=True)  # type: ignore[attr-defined]
    agent_trunc = AgentLoop(SightlineConfig(telemetry_enabled=False), llm_trunc, desk, desk, desk, NullOverlayBridge())
    res_trunc = await agent_trunc.run("Press Refresh safely", mode=OperationMode.DRIVE)
    assert res_trunc.status == "done"
    assert len(desk.events_log) == 0


@pytest.mark.asyncio
async def test_agent_loop_instant_stop_llm_error_and_stuck_breaker() -> None:
    desk = SimulatedDesktop()
    overlay = NullOverlayBridge()

    # 1. Instant stop command stops immediately without calling LLM
    llm_unused = ScriptedLLMClient([])
    agent_stop = AgentLoop(SightlineConfig(telemetry_enabled=False), llm_unused, desk, desk, desk, overlay)
    res_stop = await agent_stop.run("stop", mode=OperationMode.DRIVE)
    assert res_stop.status == "stopped"
    assert res_stop.used_instant_router is True
    assert len(llm_unused.calls) == 0

    # 2. LLM transport failure returns status="error" and updates overlay pill
    class _BrokenLLM:
        async def warm_up(self) -> bool:
            return False

        async def stream_chat(
            self,
            system_prompt: str,
            user_prompt: str,
            image_jpeg: bytes | None = None,
            enable_thinking: bool = False,
            temperature: float | None = None,
        ) -> AsyncIterator[str]:
            raise RuntimeError("Ollama crashed")
            yield ""  # pragma: no cover

    ov_err = NullOverlayBridge()
    agent_err = AgentLoop(SightlineConfig(telemetry_enabled=False), _BrokenLLM(), desk, desk, desk, ov_err)
    res_err = await agent_err.run("Check calendar", mode=OperationMode.GUIDE)
    assert res_err.status == "error"
    assert "Ollama crashed" in (res_err.error or "")
    assert any(ev["type"] == "status" and ev["state"] == OverlayState.ERROR.value for ev in ov_err.events)

    # 3. Repeated invalid syntax trips max_consecutive_noops stuck breaker
    cfg_stuck = SightlineConfig(telemetry_enabled=False)
    cfg_stuck.safety.max_consecutive_noops = 2
    llm_junk = ScriptedLLMClient(["not a valid command\n", "still invalid prose\n"])
    agent_stuck = AgentLoop(cfg_stuck, llm_junk, desk, desk, desk, NullOverlayBridge())
    res_stuck = await agent_stuck.run("Do something unclear", mode=OperationMode.DRIVE)
    assert res_stuck.status == "stuck"
    assert res_stuck.turns == 2


@pytest.mark.asyncio
async def test_instant_skips_capture_and_turn_zero_reuses_uia_snapshot() -> None:
    desk = SimulatedDesktop(window_title="Browser", process_name="chrome.exe")
    desk.widgets = [SimWidget(1, "button", "Search", Rect(100, 100, 120, 40))]
    counts = {"uia": 0, "cap": 0}
    orig_snap = desk.snapshot
    orig_cap = desk.capture

    def _counted_snap(max_elements: int = 120) -> Any:
        counts["uia"] += 1
        return orig_snap(max_elements=max_elements)

    def _counted_cap(monitor_index: int = 0, password_rects: list[Rect] | None = None) -> Any:
        counts["cap"] += 1
        return orig_cap(monitor_index=monitor_index, password_rects=password_rects)

    desk.snapshot = _counted_snap  # type: ignore[method-assign]
    desk.capture = _counted_cap  # type: ignore[method-assign]

    cfg = SightlineConfig(telemetry_enabled=False)
    llm = ScriptedLLMClient(['draw_box #1 "Search" green 4000\ndone "Done"\n'])
    agent = AgentLoop(cfg, llm, desk, desk, desk, NullOverlayBridge())

    # 1. Instant command: 1 UIA snapshot, ZERO screen captures!
    res_inst = await agent.run("scroll down 5", mode=OperationMode.DRIVE)
    assert res_inst.status == "done"
    assert res_inst.used_instant_router is True
    assert counts["uia"] == 1
    assert counts["cap"] == 0

    # 2. 1-turn VLM Guide command: reuses initial UIA snapshot on turn 0 (1 UIA walk, NOT 2!)
    counts["uia"] = 0
    counts["cap"] = 0
    res_vlm = await agent.run("Highlight search", mode=OperationMode.GUIDE)
    assert res_vlm.status == "done"
    assert res_vlm.turns == 1
    assert counts["uia"] == 1
    assert counts["cap"] == 1


@pytest.mark.asyncio
async def test_background_mode_never_hijacks_cursor_and_uipi_blocked_prompts_user() -> None:
    desk = SimulatedDesktop(window_title="Admin App", process_name="mmc.exe")
    desk.widgets = [SimWidget(1, "button", "Run", Rect(200, 200, 120, 40), supports_invoke=False)]

    # 1. Background mode must NEVER fall back to physical click/type when target is raw coords or right-click
    llm_bg = ScriptedLLMClient(
        [
            "click 500 500\n",
            'done "Cannot run in background"\n',
        ]
    )
    cfg = SightlineConfig(telemetry_enabled=False)
    agent_bg = AgentLoop(cfg, llm_bg, desk, desk, desk, NullOverlayBridge())
    res_bg = await agent_bg.run("Click center", mode=OperationMode.BACKGROUND)
    assert res_bg.status == "done"
    assert not any(ev.startswith("click(") for ev in desk.events_log)

    # 2. UIPI blocked (Administrator window) surfaces clear guidance immediately on turn 1
    desk.last_uipi_blocked = True  # type: ignore[attr-defined]
    llm_uipi = ScriptedLLMClient(["click #1\n"])
    agent_uipi = AgentLoop(cfg, llm_uipi, desk, desk, desk, NullOverlayBridge())
    res_uipi = await agent_uipi.run("Click Run", mode=OperationMode.DRIVE)
    assert res_uipi.status == "asked"
    assert res_uipi.turns == 1
    assert "Administrator" in res_uipi.summary


@pytest.mark.asyncio
async def test_coordinate_click_prioritizes_foreground_layer_over_smaller_content() -> None:
    """Clicking raw coordinates overlapping a foreground menu 'Delete Account' and a smaller background content label must hit the foreground menu item and require confirmation."""
    desk = SimulatedDesktop(
        window_title="Settings",
        process_name="chrome.exe",
        widgets=[
            SimWidget(1, "text", "Info", Rect(1260, 700, 40, 40), layer="content"),
            SimWidget(2, "menuitem", "Delete Account", Rect(1200, 700, 160, 40), layer="menu"),
        ],
    )
    overlay = NullOverlayBridge(auto_confirm=False)
    llm = ScriptedLLMClient(["click 500 500\n"])
    agent = AgentLoop(
        SightlineConfig(telemetry_enabled=False), llm, desk, desk, desk, overlay
    )
    frame = desk.capture()
    snap = desk.snapshot()
    cmd = ActionCommand(verb="click", raw_line="click 500 500", args={"x": 500.0, "y": 500.0})
    status, _pt, hit_el = await agent._execute_command(cmd, OperationMode.DRIVE, snap, frame)
    assert hit_el is not None
    assert hit_el.name == "Delete Account"
    assert status.startswith("denied:User declined")
    assert not any(ev.startswith("click(") for ev in desk.events_log)


@pytest.mark.asyncio
async def test_agent_loop_kill_switch_before_turn_and_eof_flush_mutating_click() -> None:
    from sightline.brain.safety import KillSwitch

    # 1. Already-triggered kill switch exits cleanly before calling LLM
    desk = SimulatedDesktop(
        widgets=[SimWidget(1, "button", "Apply", Rect(300, 300, 120, 40))]
    )
    ks = KillSwitch()
    ks.trigger("User aborted while queued")
    llm_never = ScriptedLLMClient(['click #1\ndone "should not run"\n'])
    agent_ks = AgentLoop(
        SightlineConfig(telemetry_enabled=False),
        llm_never,
        desk,
        desk,
        desk,
        NullOverlayBridge(),
        kill_switch=ks,
    )
    res_ks = await agent_ks.run("Click Apply", mode=OperationMode.DRIVE)
    assert res_ks.status == "stopped"
    assert res_ks.turns == 0
    assert llm_never.calls == []

    # 2. Mutating action flushed at EOF (no trailing newline) still runs DiffVerifier cleanly
    clicked = {"ok": False}

    def _on_apply(d: SimulatedDesktop) -> None:
        clicked["ok"] = True
        d.page_name = "applied"

    desk2 = SimulatedDesktop(
        widgets=[SimWidget(1, "button", "Apply", Rect(300, 300, 120, 40), on_click=_on_apply)]
    )
    llm_eof = ScriptedLLMClient(["click #1", 'done "Applied"'])
    agent_eof = AgentLoop(
        SightlineConfig(telemetry_enabled=False),
        llm_eof,
        desk2,
        desk2,
        desk2,
        NullOverlayBridge(),
    )
    res_eof = await agent_eof.run("Apply settings", mode=OperationMode.DRIVE)
    assert res_eof.status == "done"
    assert clicked["ok"] is True
    assert "click #1" in res_eof.actions_run


@pytest.mark.asyncio
async def test_agent_loop_pins_prompt_element_ids_across_mid_turn_focus_renumbering() -> None:
    """If click #2 focuses Search Box and re-sorts it to #1 in live UIA, a follow-up `type ... target=#2` in the same turn must still target Search Box, not the renumbered #2."""
    from sightline.brain.uia_tree import prune_and_number_elements
    from sightline.models import UISnapshot

    submitted_queries: list[str] = []
    menu_clicks = {"count": 0}

    def _on_menu(_d: SimulatedDesktop) -> None:
        menu_clicks["count"] += 1

    def _on_search_submit(_d: SimulatedDesktop, text: str) -> None:
        submitted_queries.append(text)

    desk = SimulatedDesktop(
        widgets=[
            SimWidget(1, "button", "Menu", Rect(100, 100, 100, 40), on_click=_on_menu),
            SimWidget(2, "search", "Search", Rect(400, 100, 300, 40), on_submit=_on_search_submit),
        ]
    )

    # Simulate real WindowsUIAProvider focus-first renumbering on snapshot()
    orig_snap = desk.snapshot

    def _focus_renumbering_snap(max_elements: int = 100) -> UISnapshot:
        raw = orig_snap(max_elements=max_elements)
        renumbered = prune_and_number_elements(list(raw.elements), max_elements=max_elements)
        foc = next((e.element_id for e in renumbered if e.focused), None)
        return UISnapshot(
            elements=renumbered,
            foreground_window=raw.foreground_window,
            foreground_process=raw.foreground_process,
            focused_element_id=foc,
            tree_hash=raw.tree_hash,
            timestamp=raw.timestamp,
        )

    desk.snapshot = _focus_renumbering_snap  # type: ignore[method-assign]
    llm = ScriptedLLMClient(['click #2\ntype "lofi" submit=true target=#2\ndone "Searched"\n'])
    agent = AgentLoop(
        SightlineConfig(telemetry_enabled=False), llm, desk, desk, desk, NullOverlayBridge()
    )
    res = await agent.run("Search for lofi", mode=OperationMode.DRIVE)
    assert res.status == "done"
    assert menu_clicks["count"] == 0, "Renumbered #2 (Menu) must NEVER be clicked!"
    assert submitted_queries == ["lofi"]


@pytest.mark.asyncio
async def test_agent_loop_bare_done_and_ask_terminate_immediately() -> None:
    """Bare `done` or `ask` with empty text must still terminate on Turn 1 without looping."""
    desk = SimulatedDesktop(widgets=[SimWidget(1, "button", "OK", Rect(100, 100, 100, 40))])
    llm_done = ScriptedLLMClient(["done\n", "click #1\n"])
    agent = AgentLoop(
        SightlineConfig(telemetry_enabled=False), llm_done, desk, desk, desk, NullOverlayBridge()
    )
    res_done = await agent.run("Check screen", mode=OperationMode.GUIDE)
    assert res_done.status == "done"
    assert res_done.summary == "Completed"
    assert res_done.turns == 1

    llm_ask = ScriptedLLMClient(['ask ""\n', "click #1\n"])
    agent2 = AgentLoop(
        SightlineConfig(telemetry_enabled=False), llm_ask, desk, desk, desk, NullOverlayBridge()
    )
    res_ask = await agent2.run("Clarify this", mode=OperationMode.DRIVE)
    assert res_ask.status == "asked"
    assert res_ask.summary == "Need clarification"
    assert res_ask.turns == 1


@pytest.mark.asyncio
async def test_agent_loop_instant_path_handles_uipi_focus_not_found_and_stopped() -> None:
    desk = SimulatedDesktop(widgets=[SimWidget(1, "button", "OK", Rect(100, 100, 100, 40))])
    llm = ScriptedLLMClient([])

    # 1. UIPI blocked on instant scroll returns friendly Admin prompt (`status="asked"`)
    orig_scroll = desk.scroll

    def _uipi_scroll(direction: str, amount: int) -> None:
        desk.last_uipi_blocked = True  # type: ignore[attr-defined]
        orig_scroll(direction, amount)

    desk.scroll = _uipi_scroll  # type: ignore[method-assign]
    agent = AgentLoop(
        SightlineConfig(telemetry_enabled=False), llm, desk, desk, desk, NullOverlayBridge()
    )
    res_uipi = await agent.run("scroll down", mode=OperationMode.DRIVE)
    assert res_uipi.status == "asked"
    assert "Administrator" in res_uipi.summary
    desk.last_uipi_blocked = False  # type: ignore[attr-defined]

    # 2. focus_not_found on instant "open notepad" returns error
    desk.focus_window = lambda _t: False  # type: ignore[method-assign]
    res_focus = await agent.run("open notepad", mode=OperationMode.DRIVE)
    assert res_focus.status == "error"
    assert res_focus.summary == "focus_not_found"

    # 3. Pre-triggered kill switch on instant scroll returns status="stopped" (not "denied"/"error")
    agent.kill_switch.trigger("Double-Esc pressed")
    res_stop = await agent.run("scroll down", mode=OperationMode.DRIVE)
    assert res_stop.status == "stopped"
    assert "Double-Esc" in res_stop.summary


@pytest.mark.asyncio
async def test_agent_loop_auto_selects_secondary_monitor_for_foreground_window() -> None:
    """When foreground UIA elements live on Monitor 1 (left negative x), capture Monitor 1 automatically."""
    from sightline.models import MonitorInfo

    mon0 = MonitorInfo(0, "Primary", Rect(0, 0, 2560, 1440), is_primary=True)
    mon1 = MonitorInfo(1, "Left", Rect(-1920, 0, 1920, 1080), is_primary=False)

    clicked: list[str] = []
    desk = SimulatedDesktop(
        widgets=[
            SimWidget(
                1,
                "button",
                "Play",
                Rect(-1200, 300, 140, 44),
                on_click=lambda _d: clicked.append("play"),
            )
        ]
    )
    desk.monitor = mon1
    captured_indices: list[int] = []
    orig_capture = desk.capture

    def _multi_mon_list() -> list[MonitorInfo]:
        return [mon0, mon1]

    def _multi_mon_capture(monitor_index: int = 0, password_rects=None):
        captured_indices.append(monitor_index)
        desk.monitor = [mon0, mon1][monitor_index]
        return orig_capture(monitor_index=0, password_rects=password_rects)

    desk.list_monitors = _multi_mon_list  # type: ignore[method-assign]
    desk.capture = _multi_mon_capture  # type: ignore[method-assign]

    llm = ScriptedLLMClient(['click #1\ndone "Played on left monitor"\n'])
    agent = AgentLoop(
        SightlineConfig(telemetry_enabled=False), llm, desk, desk, desk, NullOverlayBridge()
    )
    res = await agent.run("Click Play", mode=OperationMode.DRIVE)
    assert res.status == "done"
    assert clicked == ["play"]
    assert captured_indices and all(i == 1 for i in captured_indices)


@pytest.mark.asyncio
async def test_guide_mode_skips_redundant_uia_reverify_and_double_esc_in_confirm_stops() -> None:
    # 1. Guide mode draw_box/callout must NOT call reverify_element or fail if reverify returns None
    desk = SimulatedDesktop(widgets=[SimWidget(1, "button", "Settings", Rect(120, 120, 140, 44))])
    reverify_calls = {"count": 0}

    def _strict_reverify(_el):
        reverify_calls["count"] += 1
        return None

    desk.reverify_element = _strict_reverify  # type: ignore[method-assign]
    overlay = NullOverlayBridge()
    llm = ScriptedLLMClient(['draw_box #1 "Settings" cyan\ncallout #1 "Click here"\ndone "Shown"\n'])
    agent = AgentLoop(SightlineConfig(telemetry_enabled=False), llm, desk, desk, desk, overlay)
    res = await agent.run("Show Settings", mode=OperationMode.GUIDE)
    assert res.status == "done"
    assert reverify_calls["count"] == 0
    assert any(ev["type"] == "draw_box" for ev in overlay.events)
    assert any(ev["type"] == "callout" for ev in overlay.events)

    # 2. Double-Esc triggered during confirmation modal returns status="stopped" (not "denied")
    desk2 = SimulatedDesktop(widgets=[SimWidget(1, "button", "Delete Account", Rect(120, 120, 180, 44))])

    class _KillDuringConfirm(NullOverlayBridge):
        def __init__(self, ks) -> None:
            super().__init__(auto_confirm=False)
            self._ks = ks

        async def request_confirmation(self, title, action_summary, reason, timeout_s=45.0) -> bool:
            self._ks.trigger("Double-Esc during confirm")
            return False

    llm2 = ScriptedLLMClient(["click #1\n"])
    agent2 = AgentLoop(SightlineConfig(telemetry_enabled=False), llm2, desk2, desk2, desk2, NullOverlayBridge())
    agent2.overlay = _KillDuringConfirm(agent2.kill_switch)
    res2 = await agent2.run("Delete my account", mode=OperationMode.DRIVE)
    assert res2.status == "stopped"
    assert "Double-Esc" in res2.summary





