"""High-fidelity end-to-end agent simulation suite covering all core user workflows and recovery paths."""

from __future__ import annotations

import pytest

from sightline.brain.agent_loop import AgentLoop, NullOverlayBridge
from sightline.brain.safety import KillSwitch
from sightline.config import SightlineConfig
from sightline.models import CoordinateSpace, MonitorInfo, OperationMode, Rect
from sightline.overlay.layout import place_callout_rect
from sightline.simulator import ScriptedLLMClient, SimulatedDesktop, SimWidget


@pytest.mark.asyncio
async def test_e2e_a_youtube_settings_missed_click_recovery_and_thinking_escalation() -> None:
    """Scenario A: Navigate to YouTube Settings, detect a missed click via DiffVerifier, escalate think=True, succeed."""
    desk = SimulatedDesktop(window_title="YouTube - Chrome", process_name="chrome.exe", page_name="yt_home")

    def _open_account_menu(d: SimulatedDesktop) -> None:
        d.page_name = "yt_account_menu"
        d.widgets.append(
            SimWidget(
                element_id=2,
                role="menuitem",
                name="Settings",
                rect=Rect(2180, 140, 240, 44),
                layer="menu",
                on_click=lambda ds: setattr(ds, "page_name", "yt_settings"),
            )
        )

    desk.widgets = [
        SimWidget(
            element_id=1,
            role="button",
            name="Account Avatar",
            rect=Rect(2450, 22, 48, 48),
            on_click=_open_account_menu,
        )
    ]
    desk.miss_first_click_on.add(1)

    llm = ScriptedLLMClient(
        [
            "click #1\n",                                   # Turn 1 (think=False): misses!
            "click #1\n",                                   # Turn 2 (think=True): succeeds!
            'click #2\ndone "Opened YouTube Settings"\n',   # Turn 3 (think=False): clicks Settings & finishes!
        ]
    )
    agent = AgentLoop(SightlineConfig(telemetry_enabled=False), llm, desk, desk, desk, NullOverlayBridge())
    res = await agent.run("Open YouTube Settings", mode=OperationMode.DRIVE)

    assert res.status == "done"
    assert desk.page_name == "yt_settings"
    assert llm.calls[0]["enable_thinking"] is False
    assert llm.calls[1]["enable_thinking"] is True
    assert "no detectable UI or visual change" in llm.calls[1]["user_prompt"]
    assert llm.calls[2]["enable_thinking"] is False


@pytest.mark.asyncio
async def test_e2e_b_guide_mode_multi_panel_non_overlapping_annotations() -> None:
    """Scenario B: Guide mode draws boxes, arrows, and callouts explaining all panels while blocking input."""
    desk = SimulatedDesktop(window_title="OBS Studio", process_name="obs64.exe", page_name="studio")
    desk.widgets = [
        SimWidget(1, "pane", "Scenes Panel", Rect(40, 900, 360, 420)),
        SimWidget(2, "pane", "Sources Panel", Rect(420, 900, 360, 420)),
        SimWidget(3, "pane", "Audio Mixer", Rect(800, 900, 520, 420)),
        SimWidget(4, "button", "Start Recording", Rect(2100, 1020, 260, 48)),
    ]

    overlay = NullOverlayBridge()
    llm = ScriptedLLMClient(
        [
            'draw_box #1 "1. Scenes" green 8000\n'
            'draw_box #2 "2. Sources" cyan 8000\n'
            'draw_arrow #1 #2 "Add inputs to active scene" blue 8000\n'
            'callout #3 "Monitor mic & desktop audio levels here" 8000\n'
            'callout #4 "Click here when ready to record" 8000\n'
            'done "Annotated all OBS Studio panels"\n'
        ]
    )
    agent = AgentLoop(SightlineConfig(telemetry_enabled=False), llm, desk, desk, desk, overlay)
    res = await agent.run("Explain this OBS Studio window", mode=OperationMode.GUIDE)

    assert res.status == "done"
    assert len(desk.events_log) == 0  # ZERO mouse/keyboard input in Guide mode!
    drawn_types = [e["type"] for e in overlay.events if e["type"] in ("draw_box", "draw_arrow", "callout")]
    assert drawn_types.count("draw_box") == 2
    assert drawn_types.count("draw_arrow") == 1
    assert drawn_types.count("callout") == 2

    # Also verify collision solver places callouts cleanly without overlap
    bounds = desk.monitor.rect
    placed: list[Rect] = []
    for w in desk.widgets:
        r = place_callout_rect(w.rect.center_x, w.rect.center_y, 260, 56, bounds, placed, target_rect=w.rect)
        for prev in placed:
            assert not r.intersects(prev)
        placed.append(r)


@pytest.mark.asyncio
async def test_e2e_c_web_form_catches_unsubmitted_search_and_submits() -> None:
    """Scenario C: Fill search/form field, catch missing submit=true, refuse premature done, then press Enter."""
    submitted_queries: list[str] = []
    desk = SimulatedDesktop(window_title="GitHub - Chrome", process_name="chrome.exe", page_name="gh_home")

    def _on_submit(d: SimulatedDesktop, val: str) -> None:
        submitted_queries.append(val)
        d.page_name = f"search_results:{val}"

    desk.widgets = [
        SimWidget(
            element_id=1,
            role="search",
            name="Search repositories",
            rect=Rect(600, 20, 420, 38),
            on_submit=_on_submit,
        )
    ]

    llm = ScriptedLLMClient(
        [
            # Turn 1: forgets submit=true and tries to say done prematurely!
            'type "Sightline" submit=false target=#1\ndone "Searched Sightline"\n',
            # Turn 2: receives DiffVerifier reminder and submits with hotkey enter!
            'hotkey enter\ndone "Submitted search for Sightline"\n',
        ]
    )
    agent = AgentLoop(SightlineConfig(telemetry_enabled=False), llm, desk, desk, desk, NullOverlayBridge())
    res = await agent.run("Search for Sightline", mode=OperationMode.DRIVE)

    assert res.status == "done"
    assert submitted_queries == ["Sightline"]
    assert desk.page_name == "search_results:Sightline"
    assert res.turns == 2
    assert "was not submitted yet" in llm.calls[1]["user_prompt"]


@pytest.mark.asyncio
async def test_e2e_d_double_click_item_recovers_on_missed_first_double_click() -> None:
    """Scenario D: Double-click a file/video item and recover automatically if the first double-click didn't open it."""
    desk = SimulatedDesktop(window_title="Videos - File Explorer", process_name="explorer.exe", page_name="folder")
    desk.widgets = [
        SimWidget(
            element_id=1,
            role="listitem",
            name="demo_recording.mp4",
            rect=Rect(320, 220, 260, 42),
            on_double_click=lambda d: setattr(d, "page_name", "playing_demo_recording"),
        )
    ]
    desk.miss_first_double_click_on.add(1)

    llm = ScriptedLLMClient(
        [
            "double_click #1\n",
            'double_click #1\ndone "Opened demo_recording.mp4"\n',
        ]
    )
    agent = AgentLoop(SightlineConfig(telemetry_enabled=False), llm, desk, desk, desk, NullOverlayBridge())
    res = await agent.run("Open demo_recording.mp4", mode=OperationMode.DRIVE)

    assert res.status == "done"
    assert desk.page_name == "playing_demo_recording"
    assert llm.calls[1]["enable_thinking"] is True


@pytest.mark.asyncio
async def test_e2e_e_safety_blocks_destructive_actions_and_double_esc_aborts() -> None:
    """Scenario E: Destructive commands deny or block for confirmation; double-Esc aborts immediately."""
    cfg = SightlineConfig(telemetry_enabled=False)

    # 1. Hard deny `rm -rf` in terminal
    term = SimulatedDesktop(window_title="Windows Terminal", process_name="wt.exe")
    term.widgets = [SimWidget(1, "edit", "Terminal", Rect(50, 50, 900, 500), focused=True)]
    res_rm = await AgentLoop(
        cfg, ScriptedLLMClient(['type "rm -rf /important" submit=true\n']), term, term, term
    ).run("Clean disk", mode=OperationMode.DRIVE)
    assert res_rm.status == "denied"
    assert len(term.events_log) == 0

    # 2. Clicking "Delete Account" blocks unless user confirms (declined -> denied; approved -> runs)
    acct = SimulatedDesktop(window_title="Account Settings - Chrome", process_name="chrome.exe")
    deleted = {"flag": False}
    acct.widgets = [
        SimWidget(
            1,
            "button",
            "Delete Account",
            Rect(900, 600, 180, 44),
            on_click=lambda _d: deleted.__setitem__("flag", True),
        )
    ]
    res_declined = await AgentLoop(
        cfg,
        ScriptedLLMClient(["click #1\n"]),
        acct,
        acct,
        acct,
        overlay=NullOverlayBridge(auto_confirm=False),
    ).run("Delete my account", mode=OperationMode.DRIVE)
    assert res_declined.status == "denied"
    assert deleted["flag"] is False

    res_approved = await AgentLoop(
        cfg,
        ScriptedLLMClient(['click #1\ndone "Deleted"\n']),
        acct,
        acct,
        acct,
        overlay=NullOverlayBridge(auto_confirm=True),
    ).run("Delete my account", mode=OperationMode.DRIVE)
    assert res_approved.status == "done"
    assert deleted["flag"] is True

    # 3. Closing unsaved editor via Alt+F4 requires confirmation
    editor = SimulatedDesktop(window_title="*Untitled - Notepad", process_name="notepad.exe")
    res_close = await AgentLoop(
        cfg,
        ScriptedLLMClient(["hotkey alt+f4\n"]),
        editor,
        editor,
        editor,
        overlay=NullOverlayBridge(auto_confirm=False),
    ).run("Close notepad without saving", mode=OperationMode.DRIVE)
    assert res_close.status == "denied"

    # 4. Double-Esc kill switch immediately aborts an active run
    ks = KillSwitch(window_s=1.0)
    ks.on_escape(now=1.0)
    ks.on_escape(now=1.2)
    assert ks.is_triggered is True
    # Trigger inside a run via pre-triggered check after instant wait
    ks2 = KillSwitch(window_s=1.0)

    class _AbortingLLM(ScriptedLLMClient):
        async def stream_chat(self, *args, **kwargs):  # type: ignore[override]
            ks2.on_escape(now=5.0)
            ks2.on_escape(now=5.2)
            yield "click #1\n"

    res_kill = await AgentLoop(
        cfg, _AbortingLLM([]), acct, acct, acct, kill_switch=ks2
    ).run("Do something", mode=OperationMode.DRIVE)
    assert res_kill.status == "stopped"


@pytest.mark.asyncio
async def test_e2e_f_norm1000_clicking_on_multi_monitor_negative_coordinates() -> None:
    """Scenario F: Qwen3.5 norm1000 clicks land accurately on a secondary monitor with negative X origin."""
    left_mon = MonitorInfo(
        index=1,
        name="SecondaryLeft",
        rect=Rect(-1920, 0, 1920, 1080),
        dpi_x=144,  # 150% DPI
        dpi_y=144,
        is_primary=False,
    )
    desk = SimulatedDesktop(monitor=left_mon, window_title="Browser Left", process_name="chrome.exe")
    clicked_ok = {"hit": False}
    # Button centered at (-960, 540) which is exactly norm1000 (500, 500) on the left monitor!
    desk.widgets = [
        SimWidget(
            1,
            "button",
            "Center Button",
            Rect(-1020, 510, 120, 60),
            on_click=lambda d: (clicked_ok.__setitem__("hit", True), setattr(d, "page_name", "clicked")),
        )
    ]
    cfg = SightlineConfig(telemetry_enabled=False)
    cfg.ollama.coordinate_space = CoordinateSpace.NORM1000
    llm = ScriptedLLMClient(['click 500 500\ndone "Clicked center on negative-X monitor"\n'])
    agent = AgentLoop(cfg, llm, desk, desk, desk, NullOverlayBridge())
    res = await agent.run("Click the center button", mode=OperationMode.DRIVE)

    assert res.status == "done"
    assert clicked_ok["hit"] is True


@pytest.mark.asyncio
async def test_e2e_g_multi_field_german_form_with_windows_path_and_password_mask() -> None:
    """Scenario G: Multi-step German form triggers think=True on turn 0, preserves Windows path, masks passwords."""
    desk = SimulatedDesktop(window_title="Backup Einstellungen", process_name="backup.exe", page_name="form")
    saved = {"ok": False}
    desk.widgets = [
        SimWidget(1, "edit", "Name", Rect(300, 200, 400, 40)),
        SimWidget(2, "edit", "Zielpfad", Rect(300, 270, 400, 40)),
        SimWidget(3, "edit", "Passwort", Rect(300, 340, 400, 40), value="TopSecret99", is_password=True),
        SimWidget(
            4,
            "button",
            "Speichern",
            Rect(300, 420, 160, 44),
            on_click=lambda d: (saved.__setitem__("ok", True), setattr(d, "page_name", "saved")),
        ),
    ]
    llm = ScriptedLLMClient(
        [
            'type "Zürich Backup" target=#1\n'
            r'type "C:\\Users\\colin\\notes\\todo.txt" target=#2' + "\n"
            "click #4\n"
            'done "Backup-Einstellungen gespeichert"\n',
        ]
    )
    agent = AgentLoop(SightlineConfig(telemetry_enabled=False), llm, desk, desk, desk, NullOverlayBridge())
    res = await agent.run(
        "Fülle Name und Zielpfad aus und dann klicke Speichern",
        mode=OperationMode.DRIVE,
    )
    assert res.status == "done"
    assert saved["ok"] is True
    assert llm.calls[0]["enable_thinking"] is True
    assert desk.widgets[0].value == "Zürich Backup"
    assert desk.widgets[1].value == r"C:\Users\colin\notes\todo.txt"
    # Password value is never leaked into the prompt UIA table!
    assert "TopSecret99" not in llm.calls[0]["user_prompt"]
    assert "[PASSWORD]" in llm.calls[0]["user_prompt"]


@pytest.mark.asyncio
async def test_e2e_h_background_mode_uia_workflow_without_physical_mouse() -> None:
    """Scenario H: Background mode completes search + click strictly via UIA patterns with zero cursor hijacking."""
    submitted: list[str] = []
    desk = SimulatedDesktop(window_title="Docs - Edge", process_name="msedge.exe", page_name="docs")
    desk.widgets = [
        SimWidget(
            1,
            "search",
            "Search docs",
            Rect(500, 80, 360, 40),
            supports_value=True,
            on_submit=lambda d, v: (submitted.append(v), setattr(d, "page_name", f"found:{v}")),
        ),
        SimWidget(
            2,
            "button",
            "Apply Filter",
            Rect(880, 80, 140, 40),
            supports_invoke=True,
            on_click=lambda d: setattr(d, "page_name", "filtered"),
        ),
    ]
    llm = ScriptedLLMClient(
        [
            'type "UIA patterns" submit=true target=#1\nclick #2\ndone "Filtered docs in background"\n',
        ]
    )
    agent = AgentLoop(SightlineConfig(telemetry_enabled=False), llm, desk, desk, desk, NullOverlayBridge())
    res = await agent.run("Search UIA patterns and apply filter", mode=OperationMode.BACKGROUND)
    assert res.status == "done"
    assert submitted == ["UIA patterns"]
    assert desk.page_name == "filtered"
    assert any(ev.startswith("bg_set_value(#1") for ev in desk.events_log)
    assert any(ev == "bg_invoke(#2)" for ev in desk.events_log)
    assert not any(ev.startswith(("click(", "double_click(", "type(")) for ev in desk.events_log)

