import sys
from contextlib import nullcontext
from types import SimpleNamespace

import httpx
import pytest

from bench.router_latency import bench
from sightline.brain.agent_loop import AgentLoop, NullOverlayBridge
from sightline.brain.instant import InstantRouter
from sightline.brain.ollama_client import OllamaClient, OllamaError
from sightline.brain.parser import ParseError, parse_line
from sightline.brain.uia_tree import WindowsUIAProvider, prune_and_number_elements
from sightline.config import SightlineConfig
from sightline.models import OperationMode, Rect, UIElement
from sightline.simulator import ScriptedLLMClient, SimulatedDesktop


def test_latency():
    assert bench()["p99_ms"] < 2
    assert InstantRouter().match("quick settings")[0].args["keys"] == ["win", "a"]
    assert not InstantRouter().match("open bookmark manager", "notepad.exe")


@pytest.mark.parametrize(
    "bad",
    ["{", "[]", '{"message":1}', '{"message":{"content":3}}', '{"done":"true"}', '{"eval_count":[]}'],
)
async def test_malformed_stream(bad):
    client = OllamaClient()
    frames = '{"message":{"content":"cli"}}\n' + bad + '\n{"message":{"content":"ck #2"},"done":true}\n'
    async with httpx.AsyncClient(
        base_url="http://localhost",
        transport=httpx.MockTransport(lambda req: httpx.Response(200, text=frames)),
    ) as http:
        client._client = http
        parts = []
        with pytest.raises(OllamaError):
            async for delta in client.stream_chat("", ""):
                parts.append(delta)
        assert parts == ["cli"] and client.last_stats.truncated


@pytest.mark.parametrize(
    "line", ["hotkey ctrl+t", "scroll down 2", 'focus "Browser"', 'type "hello" target=#99']
)
async def test_no_stray_input(line):
    desk = SimulatedDesktop(window_title="Browser", process_name="chrome.exe")
    agent = AgentLoop(
        SightlineConfig(telemetry_enabled=False),
        ScriptedLLMClient([]),
        desk,
        desk,
        desk,
        NullOverlayBridge(),
    )
    status, *_ = await agent._execute_command(
        parse_line(line),
        OperationMode.DRIVE if line.startswith("type") else OperationMode.BACKGROUND,
        desk.snapshot(),
        None,
    )
    assert status != "ok" and not desk.events_log
    assert isinstance(parse_line('type "hello" target=#bad'), ParseError)


def test_reverify_identity(monkeypatch):
    ctrl = SimpleNamespace(
        BoundingRectangle=SimpleNamespace(left=0, top=0, right=100, bottom=40),
        Name="OK",
        ControlTypeName="ButtonControl",
        IsEnabled=True,
        IsPassword=False,
        IsOffscreen=False,
        AutomationId="",
        GetRuntimeId=lambda: [1],
    )
    fg = SimpleNamespace(NativeWindowHandle=123)
    auto = SimpleNamespace(
        UIAutomationInitializerInThread=nullcontext,
        GetForegroundControl=lambda: fg,
        ControlFromPoint=lambda x, y: ctrl,
    )
    monkeypatch.setitem(sys.modules, "uiautomation", auto)
    verify = WindowsUIAProvider().reverify_element
    monkeypatch.setattr(sys, "platform", "win32")
    el = prune_and_number_elements(
        [UIElement(1, "button", "OK", Rect(0, 0, 100, 40), window_handle=123, runtime_id=(1,))]
    )[0]
    assert verify(el) == el
    fg.NativeWindowHandle = 124
    assert verify(el) is None
    fg.NativeWindowHandle = 123
    ctrl.BoundingRectangle.left = 20
    assert verify(el) is None
    del ctrl.BoundingRectangle
    assert verify(el) is None


def test_no_cli_blanket_approval():
    from sightline.cli import _build_parser
    with pytest.raises(SystemExit):
        _build_parser().parse_args(["run", "--text", "delete", "--yes"])


def test_installer_failure_propagation():
    from pathlib import Path
    runtime = Path("installer/setup_runtime.ps1").read_text(encoding="utf-8")
    assert "if ($failedSteps.Count)" in runtime and "exit 1" in runtime
    assert runtime.index("SHA256 mismatch") < runtime.index("Move-Item")
    setup = Path("installer/SightlineSetup.iss").read_text(encoding="utf-8")
    assert "GetCustomSetupExitCode" in setup and "ResultCode <> 0" in setup
