"""Unit tests for Sightline CLI commands (`doctor`, `simulate`, `run`) and diagnostics (`doctor.py`)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from sightline import cli
from sightline.config import SightlineConfig
from sightline.simulator import SimulatedDesktop
from sightline.ui import doctor


def test_detect_nvidia_gpu_parses_rtx_3060_ti_and_handles_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doctor.shutil, "which", lambda _cmd: "/usr/bin/nvidia-smi")
    monkeypatch.setattr(
        doctor.subprocess,
        "check_output",
        lambda *_args, **_kwargs: "NVIDIA GeForce RTX 3060 Ti, 8192\n",
    )
    assert doctor._detect_nvidia_gpu() == ("NVIDIA GeForce RTX 3060 Ti", 8192)

    # Error falls back safely
    def _boom(*_args: Any, **_kwargs: Any) -> str:
        raise subprocess.CalledProcessError(1, "nvidia-smi")

    monkeypatch.setattr(doctor.subprocess, "check_output", _boom)
    assert doctor._detect_nvidia_gpu() == ("", 0)

    monkeypatch.setattr(doctor.shutil, "which", lambda _cmd: None)
    assert doctor._detect_nvidia_gpu() == ("", 0)


@pytest.mark.asyncio
async def test_run_doctor_online_vram_resident_and_cpu_spill(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cfg = SightlineConfig(data_dir=tmp_path)
    cfg.voice.models_dir = tmp_path / "stt"
    parakeet_dir = cfg.voice.models_dir / "parakeet-tdt-0.6b-v3"
    parakeet_dir.mkdir(parents=True)
    for name in ("encoder-model.int8.onnx", "decoder_joint-model.int8.onnx", "config.json", "vocab.txt"):
        (parakeet_dir / name).write_bytes(b"fake")

    monkeypatch.setenv("OLLAMA_KV_CACHE_TYPE", "q4_0")
    monkeypatch.setenv("OLLAMA_NUM_PARALLEL", "1")
    monkeypatch.setenv("OLLAMA_MAX_LOADED_MODELS", "1")
    monkeypatch.setattr(doctor, "_detect_nvidia_gpu", lambda: ("NVIDIA GeForce RTX 3060 Ti", 8192))

    # Case 1: Model installed and 100% VRAM resident
    class _HealthyOllama:
        def __init__(self, _cfg: Any) -> None:
            pass

        async def health(self) -> dict[str, Any]:
            return {
                "reachable": True,
                "installed_models": ["qwen3.5:9b"],
                "model_installed": True,
                "vram_fully_resident": True,
                "vram_bytes": 6800 * 1024 * 1024,
                "total_bytes": 6800 * 1024 * 1024,
            }

        async def aclose(self) -> None:
            pass

    monkeypatch.setattr(doctor, "OllamaClient", _HealthyOllama)
    rep = await doctor.run_doctor(cfg, offline=False)
    assert rep.ok is True
    assert rep.gpu_name == "NVIDIA GeForce RTX 3060 Ti"
    assert any(c.name == "8 GB VRAM Ollama Env Vars" and c.status == "ok" for c in rep.checks)
    assert any("100% VRAM resident" in c.detail for c in rep.checks)
    text = doctor.format_doctor_report(rep)
    assert "Overall Status: READY" in text

    # Case 2: Model installed with partial CPU spill -> warn
    class _SpillOllama(_HealthyOllama):
        async def health(self) -> dict[str, Any]:
            return {
                "reachable": True,
                "installed_models": ["qwen3.5:9b"],
                "model_installed": True,
                "vram_fully_resident": False,
                "vram_bytes": 5000 * 1024 * 1024,
                "total_bytes": 6800 * 1024 * 1024,
            }

    monkeypatch.setattr(doctor, "OllamaClient", _SpillOllama)
    rep_spill = await doctor.run_doctor(cfg, offline=False)
    assert any("partial CPU spill" in c.detail and c.status == "warn" for c in rep_spill.checks)

    # Case 3: Model missing -> fail
    class _MissingModelOllama(_HealthyOllama):
        async def health(self) -> dict[str, Any]:
            return {
                "reachable": True,
                "installed_models": [],
                "model_installed": False,
                "vram_fully_resident": None,
                "vram_bytes": 0,
                "total_bytes": 0,
            }

    monkeypatch.setattr(doctor, "OllamaClient", _MissingModelOllama)
    rep_missing = await doctor.run_doctor(cfg, offline=False)
    assert rep_missing.ok is False
    assert any(c.status == "fail" and "not pulled" in c.detail for c in rep_missing.checks)


def test_cli_doctor_simulate_and_instant_run(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # 1. doctor --offline (human text + JSON)
    rc = cli.main(["doctor", "--offline"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Sightline Doctor" in out

    rc_json = cli.main(["doctor", "--offline", "--json"])
    assert rc_json == 0
    data = json.loads(capsys.readouterr().out)
    assert "checks" in data and len(data["checks"]) >= 5

    # 2. simulate (human text + JSON)
    rc_sim = cli.main(["simulate", "--headless"])
    assert rc_sim == 0
    sim_out = capsys.readouterr().out
    assert "[PASS]" in sim_out

    rc_sim_json = cli.main(["simulate", "--headless", "--json"])
    assert rc_sim_json == 0
    sim_data = json.loads(capsys.readouterr().out)
    assert sim_data["all_passed"] is True

    # 3. run --mode drive --text "scroll down" (hits InstantRouter with simulated desktop)
    desk = SimulatedDesktop()
    monkeypatch.setattr(cli, "MssScreenCapturer", lambda _cfg: desk)
    monkeypatch.setattr(cli, "WindowsUIAProvider", lambda: desk)
    monkeypatch.setattr(cli, "Win32InputDriver", lambda: desk)
    rc_run = cli.main(["run", "--mode", "drive", "--text", "scroll down"])
    assert rc_run == 0
    run_data = json.loads(capsys.readouterr().out)
    assert run_data["status"] == "done"
    assert run_data["instant"] is True
    assert any("scroll(down" in e for e in desk.events_log)


@pytest.mark.asyncio
async def test_guide_mode_auto_completes_without_trailing_done() -> None:
    from sightline.brain.agent_loop import AgentLoop, NullOverlayBridge
    from sightline.models import OperationMode, Rect
    from sightline.simulator import ScriptedLLMClient, SimWidget

    desk = SimulatedDesktop(
        widgets=[SimWidget(1, "search", "Search", Rect(400, 120, 600, 48))]
    )
    # Model draws overlay cleanly on Turn 1 and forgets trailing `done "..."`
    llm = ScriptedLLMClient(['draw_box #1 "Search Bar" green 6000\n'])
    overlay = NullOverlayBridge()
    agent = AgentLoop(SightlineConfig(telemetry_enabled=False), llm, desk, desk, desk, overlay)
    res = await agent.run("Highlight the search bar", mode=OperationMode.GUIDE)
    assert res.status == "done"
    assert res.turns == 1
    assert len(llm.calls) == 1
    assert any(ev["type"] == "draw_box" for ev in overlay.events)


@pytest.mark.asyncio
async def test_ollama_client_xml_retry_thinking_stats_and_auto_restart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    from sightline.brain import ollama_client
    from sightline.config import OllamaConfig

    # 1. HTTP 500 XML parser glitch on attempt 1 -> automatic clean retry succeeds on attempt 2
    attempts = {"n": 0}

    def _xml_handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] == 1:
            return httpx.Response(500, text="failed to parse xml tool call")
        body = (
            json.dumps({"message": {"thinking": "check #1", "content": "click #1\n"}, "done": False})
            + "\n"
            + json.dumps(
                {
                    "message": {"content": 'done "ok"\n'},
                    "done": True,
                    "done_reason": "length",
                    "eval_count": 12,
                    "prompt_eval_count": 120,
                }
            )
            + "\n"
        )
        return httpx.Response(200, text=body)

    cfg = OllamaConfig(base_url="http://127.0.0.1:11434")
    client = ollama_client.OllamaClient(cfg, auto_restart=False)
    client._client = httpx.AsyncClient(
        base_url=cfg.base_url,
        transport=httpx.MockTransport(_xml_handler),
    )
    chunks: list[str] = []
    async for ch in client.stream_chat("sys", "user", enable_thinking=True):
        chunks.append(ch)
    await client.aclose()

    assert attempts["n"] == 2
    assert "".join(chunks) == 'click #1\ndone "ok"\n'
    assert client.last_stats.thinking_chars == len("check #1")
    assert client.last_stats.truncated is True
    assert client.last_stats.eval_count == 12

    # 2. try_restart_ollama refuses non-loopback hosts
    remote_client = ollama_client.OllamaClient(
        OllamaConfig(base_url="http://192.168.1.50:11434"), auto_restart=True
    )
    assert await remote_client.try_restart_ollama(wait_s=0.1) is False

    # 3. try_restart_ollama launches `ollama serve` with 8 GB VRAM env vars and detects /api/tags 200
    launched: list[tuple[list[str], dict[str, str]]] = []
    tag_calls = {"n": 0}

    def _restart_handler(request: httpx.Request) -> httpx.Response:
        tag_calls["n"] += 1
        if tag_calls["n"] == 1:
            raise httpx.ConnectError("refused")
        return httpx.Response(200, json={"models": []})

    monkeypatch.setattr(ollama_client, "find_ollama_binary", lambda: "/fake/ollama")
    monkeypatch.setattr(
        ollama_client.subprocess,
        "Popen",
        lambda cmd, env=None, **_kw: launched.append((list(cmd), dict(env or {}))),
    )
    local_client = ollama_client.OllamaClient(cfg, auto_restart=True)
    local_client._client = httpx.AsyncClient(
        base_url=cfg.base_url,
        transport=httpx.MockTransport(_restart_handler),
    )
    try:
        assert await local_client.try_restart_ollama(wait_s=1.0) is True
        assert len(launched) == 1
        cmd, env = launched[0]
        assert cmd == ["/fake/ollama", "serve"]
        assert env["OLLAMA_KV_CACHE_TYPE"] == "q4_0"
        assert env["OLLAMA_NUM_PARALLEL"] == "1"
        assert env["OLLAMA_MAX_LOADED_MODELS"] == "1"
    finally:
        await local_client.aclose()


def test_prune_old_telemetry_logs_keeps_recent_and_unrelated(tmp_path: Path) -> None:
    import os
    import time

    from sightline.brain.agent_loop import prune_old_telemetry_logs

    logs_dir = tmp_path / "logs"
    logs_dir.mkdir()
    old_log = logs_dir / "session-20250101.jsonl"
    recent_log = logs_dir / "session-20261221.jsonl"
    other_file = logs_dir / "notes.txt"
    old_log.write_text("{}\n", encoding="utf-8")
    recent_log.write_text("{}\n", encoding="utf-8")
    other_file.write_text("keep", encoding="utf-8")

    old_ts = time.time() - (20 * 86400.0)
    os.utime(old_log, (old_ts, old_ts))
    os.utime(other_file, (old_ts, old_ts))

    removed = prune_old_telemetry_logs(logs_dir, max_age_days=14)
    assert removed == 1
    assert not old_log.exists()
    assert recent_log.exists()
    assert other_file.exists()


@pytest.mark.asyncio
async def test_agent_loop_drive_click_ripple_ask_and_mid_wait_kill() -> None:
    import asyncio

    from sightline.brain.agent_loop import AgentLoop, NullOverlayBridge
    from sightline.brain.safety import KillSwitch
    from sightline.models import OperationMode, Rect
    from sightline.simulator import ScriptedLLMClient, SimWidget

    # 1. Drive click emits click_ripple at target coordinates
    clicked = {"ok": False}
    desk = SimulatedDesktop(
        widgets=[
            SimWidget(
                1,
                "button",
                "Export Report",
                Rect(200, 300, 100, 40),
                on_click=lambda d: (clicked.__setitem__("ok", True) or setattr(d, "page_name", "exported")),
            )
        ]
    )
    overlay = NullOverlayBridge()
    llm = ScriptedLLMClient(['click #1\ndone "Exported"\n'])
    agent = AgentLoop(SightlineConfig(telemetry_enabled=False), llm, desk, desk, desk, overlay)
    res = await agent.run("Click the Export Report button", mode=OperationMode.DRIVE)
    assert res.status == "done" and clicked["ok"] is True
    ripples = [ev for ev in overlay.events if ev["type"] == "click_ripple"]
    assert len(ripples) == 1
    assert ripples[0]["x"] == 250 and ripples[0]["y"] == 320

    # 2. `ask` command returns status="asked"
    llm_ask = ScriptedLLMClient(['ask "Which playlist should I open?"\n'])
    agent_ask = AgentLoop(SightlineConfig(telemetry_enabled=False), llm_ask, desk, desk, desk, NullOverlayBridge())
    res_ask = await agent_ask.run("Play a playlist", mode=OperationMode.DRIVE)
    assert res_ask.status == "asked"
    assert "playlist" in res_ask.summary.lower()

    # 3. `wait` aborts promptly when KillSwitch triggers mid-wait
    ks = KillSwitch()
    llm_wait = ScriptedLLMClient(["wait 3000\n"])
    agent_wait = AgentLoop(
        SightlineConfig(telemetry_enabled=False), llm_wait, desk, desk, desk, NullOverlayBridge(), kill_switch=ks
    )

    async def _trigger_soon() -> None:
        await asyncio.sleep(0.08)
        ks.trigger("Double-Esc during wait")

    task_kill = asyncio.create_task(_trigger_soon())
    res_wait = await agent_wait.run("Wait briefly", mode=OperationMode.GUIDE)
    await task_kill
    assert res_wait.status == "stopped"


def test_onboarding_copy_diagnostics_json_copies_to_clipboard(qt_app: Any, tmp_path: Path) -> None:
    from PySide6.QtWidgets import QApplication

    from sightline.ui.tray import OnboardingDoctorDialog

    cfg = SightlineConfig(data_dir=tmp_path)
    dlg = OnboardingDoctorDialog(cfg)
    try:
        dlg._last_report_json = json.dumps({"ok": True, "checks": []})
        copied = dlg.copy_diagnostics_json()
        assert json.loads(copied)["ok"] is True
        clip = QApplication.clipboard()
        if clip is not None:
            assert json.loads(clip.text())["ok"] is True
        assert "Copied" in dlg.status_banner.text()
    finally:
        dlg.close()
        dlg.deleteLater()
        qt_app.processEvents()
