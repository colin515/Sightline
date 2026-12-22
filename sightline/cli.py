"""Sightline CLI entrypoint (`sightline`, `sightline doctor`, `sightline run`, `sightline simulate`)."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from sightline import __app_name__, __version__
from sightline.brain.agent_loop import AgentLoop, NullOverlayBridge
from sightline.brain.capture import MssScreenCapturer
from sightline.brain.ollama_client import OllamaClient
from sightline.brain.uia_tree import WindowsUIAProvider
from sightline.config import SightlineConfig
from sightline.interfaces import OverlayBridge
from sightline.models import OperationMode
from sightline.simulator import run_builtin_simulation
from sightline.ui.doctor import format_doctor_report, run_doctor_sync
from sightline.win32.dpi import ensure_dpi_aware, get_virtual_screen_rect
from sightline.win32.input_driver import Win32InputDriver


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sightline",
        description="Sightline — 100% local, Windows-native desktop AI assistant powered by Ollama (qwen3.5:9b).",
    )
    parser.add_argument("--version", action="version", version=f"{__app_name__} {__version__}")
    sub = parser.add_subparsers(dest="command")

    # sightline doctor
    doc_p = sub.add_parser("doctor", help="Check GPU/VRAM, Ollama, qwen3.5:9b, Parakeet STT, mic, and DPI.")
    doc_p.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")
    doc_p.add_argument("--offline", action="store_true", help="Skip live Ollama/microphone probes.")

    # sightline run
    run_p = sub.add_parser("run", help="Run a single command through Sightline.")
    run_p.add_argument(
        "--mode",
        choices=["guide", "dry-run", "dry_run", "background", "drive"],
        default="guide",
        help="Execution safety mode (default: guide).",
    )
    run_p.add_argument("--text", required=True, help="Natural language command or goal.")

    # sightline simulate
    sim_p = sub.add_parser("simulate", help="Run built-in end-to-end agent & safety simulations.")
    sim_p.add_argument("--headless", action="store_true", help="Run strictly headless without GUI.")
    sim_p.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")

    return parser


def _launch_desktop_app(config: SightlineConfig) -> int:
    ensure_dpi_aware()
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QApplication

    from sightline.overlay.overlay_app import SightlineOverlayWindow
    from sightline.overlay.qt_bridge import QtDirectOverlayBridge
    from sightline.runtime import DesktopRuntime
    from sightline.ui.tray import SightlineTrayApp
    from sightline.win32.hotkeys import GlobalHotkeyListener
    from sightline.win32.instance_lock import SingleInstanceLock

    lock = SingleInstanceLock(lock_dir=config.data_dir)
    if not lock.acquire():
        print("Sightline is already running in this session.")
        return 0

    app = QApplication(sys.argv)
    app.setApplicationName(__app_name__)
    app.setApplicationVersion(__version__)
    app.setQuitOnLastWindowClosed(False)

    vrect = get_virtual_screen_rect()
    overlay = SightlineOverlayWindow(virtual_rect=vrect)
    from sightline.win32.dpi import list_monitors
    overlay._monitors=[m.rect for m in list_monitors()]
    overlay.show()

    def _sync_screens(*_args: object) -> None:
        overlay._monitors = [m.rect for m in list_monitors()]
        overlay.update_virtual_rect(get_virtual_screen_rect())

    def _watch_screen(screen: object) -> None:
        if hasattr(screen, "geometryChanged"):
            screen.geometryChanged.connect(_sync_screens)
        if hasattr(screen, "logicalDotsPerInchChanged"):
            screen.logicalDotsPerInchChanged.connect(_sync_screens)

    for scr in app.screens():
        _watch_screen(scr)

    def _on_screen_added(screen: object) -> None:
        _watch_screen(screen)
        _sync_screens()

    app.screenAdded.connect(_on_screen_added)
    app.screenRemoved.connect(_sync_screens)
    app.primaryScreenChanged.connect(_sync_screens)

    bridge = QtDirectOverlayBridge(overlay)
    runtime = DesktopRuntime(config=config, overlay=bridge)
    overlay._on_stop_clicked = lambda: runtime.trigger_kill("STOPPED (Overlay Pill)")
    runtime.start()

    class _PaletteBus(QObject):
        open_palette = Signal()

    palette_bus = _PaletteBus()
    shutdown_done = False

    def _shutdown() -> None:
        nonlocal shutdown_done
        if shutdown_done:
            return
        shutdown_done = True
        hotkeys.stop()
        runtime.stop()
        lock.release()

    def _submit_command(txt: str) -> None:
        runtime.submit_text_goal(txt)

    def _on_settings_saved(updated_cfg: SightlineConfig) -> None:
        hotkeys.update_ptt_hotkey(updated_cfg.voice.ptt_hotkey)
        runtime.refresh_voice_settings()

    tray_app = SightlineTrayApp(
        config=config,
        overlay=overlay,
        on_mode_change=runtime.set_mode,
        on_submit_command=_submit_command,
        on_settings_saved=_on_settings_saved,
        on_quit=_shutdown,
    )
    palette_bus.open_palette.connect(tray_app.show_command_palette)

    hotkeys = GlobalHotkeyListener(
        on_double_esc=lambda: runtime.trigger_kill("STOPPED (Double-Esc)"),
        on_ptt_press=runtime.on_ptt_press,
        on_ptt_release=runtime.on_ptt_release,
        on_palette_trigger=palette_bus.open_palette.emit,
        ptt_hotkey=config.voice.ptt_hotkey,
        double_esc_window_s=config.safety.double_esc_window_s,
    )
    hotkeys.start()

    if not config.onboarding_completed:
        tray_app.show_onboarding()

    try:
        return int(app.exec())
    finally:
        _shutdown()


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    config = SightlineConfig.load()

    if args.command == "doctor":
        report = run_doctor_sync(config=config, offline=bool(args.offline))
        if args.as_json:
            print(json.dumps(report.to_dict(), indent=2))
        else:
            print(format_doctor_report(report))
        return 0 if report.ok or args.offline else 1

    if args.command == "simulate":
        results = run_builtin_simulation()
        if args.as_json:
            print(json.dumps(results, indent=2))
        else:
            for name, info in results.items():
                if name == "all_passed":
                    continue
                tag = "[PASS]" if info["passed"] else "[FAIL]"
                print(f"{tag} {name}: {info}")
        return 0 if results.get("all_passed") else 1

    if args.command == "run":
        mode_str = str(args.mode).replace("-", "_")
        mode = OperationMode(mode_str)
        llm = OllamaClient(config.ollama)
        capturer = MssScreenCapturer(config.capture)
        uia = WindowsUIAProvider()
        driver = Win32InputDriver()
        overlay: OverlayBridge = NullOverlayBridge(auto_confirm=False)
        guide_window = None
        app = None
        if mode == OperationMode.GUIDE and sys.platform == "win32":
            from PySide6.QtWidgets import QApplication

            from sightline.overlay.overlay_app import SightlineOverlayWindow
            from sightline.overlay.qt_bridge import QtDirectOverlayBridge
            from sightline.win32.dpi import list_monitors

            ensure_dpi_aware()
            app = QApplication.instance() or QApplication([])
            guide_window = SightlineOverlayWindow(get_virtual_screen_rect())
            guide_window._monitors = [m.rect for m in list_monitors()]
            overlay = QtDirectOverlayBridge(guide_window)
            guide_window.show()
        agent = AgentLoop(
            config=config,
            llm=llm,
            capturer=capturer,
            uia=uia,
            driver=driver,
            overlay=overlay,
        )

        async def _exec() -> int:
            try:
                pending = asyncio.create_task(agent.run(goal=str(args.text), mode=mode))
                if guide_window is not None and app is not None:
                    guide_window._on_stop_clicked = lambda: agent.kill_switch.trigger("Stopped")
                    while not pending.done():
                        app.processEvents()
                        await asyncio.sleep(0.016)
                res = await pending
                if guide_window is not None and app is not None:
                    deadline = asyncio.get_running_loop().time() + 10
                    while (guide_window.active_items and not agent.kill_switch.is_triggered
                           and asyncio.get_running_loop().time() < deadline):
                        app.processEvents()
                        await asyncio.sleep(0.016)
                print(
                    json.dumps(
                        {
                            "status": res.status,
                            "summary": res.summary,
                            "mode": res.mode.value,
                            "turns": res.turns,
                            "instant": res.used_instant_router,
                            "elapsed_ms": round(res.elapsed_ms, 2),
                            "actions": res.actions_run,
                        },
                        indent=2,
                    )
                )
                return 0 if res.status in ("done", "asked") else 1
            finally:
                if guide_window is not None:
                    guide_window.close()
                if hasattr(capturer, "close"):
                    capturer.close()
                await llm.aclose()

        return asyncio.run(_exec())

    # Default: launch full desktop Tray + Overlay + Hotkeys app
    return _launch_desktop_app(config)


if __name__ == "__main__":
    raise SystemExit(main())
