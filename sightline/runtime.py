"""Live background asyncio Brain + Voice PTT + Kill-Switch controller for the Sightline desktop app."""

from __future__ import annotations

import asyncio
import logging
import threading
from concurrent.futures import Future

import numpy as np

from sightline.brain.agent_loop import AgentLoop
from sightline.brain.capture import MssScreenCapturer
from sightline.brain.ollama_client import OllamaClient
from sightline.brain.safety import KillSwitch
from sightline.brain.uia_tree import WindowsUIAProvider
from sightline.config import SightlineConfig
from sightline.interfaces import (
    InputDriver,
    LLMClient,
    OverlayBridge,
    ScreenCapturer,
    UIAProvider,
)
from sightline.models import OperationMode, OverlayState, TaskResult
from sightline.voice.stt import (
    LocalSTTEngine,
    PushToTalkRecorder,
    SpeechInterrupt,
    parakeet_ready,
    whisper_pack,
)
from sightline.win32.input_driver import Win32InputDriver

logger = logging.getLogger(__name__)


class DesktopRuntime:
    """Hosts Sightline's asyncio Brain event loop on a dedicated daemon thread.

    Connects Push-to-Talk voice recording, speculative Ollama VRAM warm-up, text commands
    from the Tray Command Palette, and instant double-Esc kill switch cancellation without
    ever blocking the PySide6 GUI thread.
    """

    def __init__(
        self,
        config: SightlineConfig,
        overlay: OverlayBridge,
        llm: LLMClient | None = None,
        capturer: ScreenCapturer | None = None,
        uia: UIAProvider | None = None,
        driver: InputDriver | None = None,
        stt: LocalSTTEngine | None = None,
    ) -> None:
        self.config = config
        self.overlay = overlay
        self.mode = config.safety.default_mode
        self.kill_switch = KillSwitch(window_s=config.safety.double_esc_window_s)
        self.llm: LLMClient = llm or OllamaClient(config.ollama)
        self.capturer: ScreenCapturer = capturer or MssScreenCapturer(config.capture)
        self.uia: UIAProvider = uia or WindowsUIAProvider()
        self.driver: InputDriver = driver or Win32InputDriver()
        self.stt = stt or LocalSTTEngine(config.voice)

        self.agent = AgentLoop(
            config=config,
            llm=self.llm,
            capturer=self.capturer,
            uia=self.uia,
            driver=self.driver,
            overlay=self.overlay,
            kill_switch=self.kill_switch,
        )
        self.recorder = PushToTalkRecorder(
            config=config.voice,
            on_start=self._on_recording_started,
        )

        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, name="sightline-brain", daemon=True)
        self._started = False
        self._active_task: asyncio.Task[TaskResult] | None = None
        self._task_lock = threading.Lock()
        self._generation = 0
        self._recording_generation = 0
        self._listener: SpeechInterrupt | None = None

    def _close_listener(self) -> None:
        if self._listener is not None:
            self._listener.closed.set()
            self._listener = None

    def _watch_voice(self, generation: int, mode: OperationMode) -> None:
        """Called under the task lock. Capture only while this voice goal owns the desktop."""
        listener = SpeechInterrupt(self.config.voice)
        self._listener = listener

        def onset() -> bool:
            nonlocal generation
            with self._task_lock:
                if (
                    self._listener is not listener
                    or generation != self._generation
                    or not self._active_task
                    or self._active_task.done()
                    or mode != self.mode
                ):
                    return False
                self._generation += 1
                generation = self._generation
                self.kill_switch.trigger("Voice interruption")
                self._loop.call_soon_threadsafe(self._active_task.cancel)
                asyncio.run_coroutine_threadsafe(self._listening(generation), self._loop)
                return True

        def finish(audio: np.ndarray) -> None:
            with self._task_lock:
                if self._listener is not listener or generation != self._generation:
                    return
                self._listener = None
                if not audio.size:
                    asyncio.run_coroutine_threadsafe(
                        self.overlay.set_status(
                            OverlayState.ERROR, mode.value, "Use push-to-talk to retry"
                        ),
                        self._loop,
                    )
                    return
                asyncio.run_coroutine_threadsafe(
                    self._transcribe_and_run(audio, generation, mode), self._loop
                )

        threading.Thread(
            target=listener.listen, args=(onset, finish), daemon=True, name="sightline-voice-interrupt"
        ).start()

    async def _listening(self, generation: int) -> None:
        if generation == self._generation:
            await self.overlay.clear_overlays()
            await self.overlay.set_status(OverlayState.LISTENING, self.mode.value, "Listening…")

    def _invalidate_pending(self) -> int:
        with self._task_lock:
            self._close_listener()
            if self._active_task is not None and not self._active_task.done():
                self.kill_switch.trigger("Superseded")
                self._loop.call_soon_threadsafe(self._active_task.cancel)
            self._generation += 1
            return self._generation

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        self._thread.start()
        self.preload_local_stt_if_present()

    def preload_local_stt_if_present(self) -> bool:
        """Warm installed local speech weights without downloading anything at startup."""
        local_dir = self.config.voice.models_dir / "parakeet-tdt-0.6b-v3"
        if not self.config.voice.enabled or not (
            whisper_pack(self.config.voice) or parakeet_ready(local_dir)
        ):
            return False

        def _load() -> None:
            try:
                self.stt.load()
            except Exception:
                logger.debug("Background STT preload skipped", exc_info=True)

        threading.Thread(target=_load, name="sightline-stt-preload", daemon=True).start()
        return True

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def _stop_recorder_if_active(self) -> None:
        if self.recorder.is_recording:
            try:
                self.recorder.stop()
            except Exception:
                logger.debug("Recorder stop during kill/shutdown failed", exc_info=True)

    def stop(self) -> None:
        if not self._started:
            return
        self._invalidate_pending()
        self.kill_switch.trigger("Sightline shutting down")
        self._stop_recorder_if_active()
        try:
            cancel_fut = asyncio.run_coroutine_threadsafe(
                self._cancel_active("Sightline shutting down"), self._loop
            )
            cancel_fut.result(timeout=1.5)
        except Exception:
            logger.warning("Could not cancel task at shutdown", exc_info=True)
        self._started = False
        if hasattr(self.llm, "aclose"):
            try:
                fut = asyncio.run_coroutine_threadsafe(self.llm.aclose(), self._loop)  # type: ignore[attr-defined]
                fut.result(timeout=2.0)
            except Exception:
                logger.warning("Runtime resource cleanup failed", exc_info=True)
        if hasattr(self.capturer, "close"):
            try:
                self._loop.call_soon_threadsafe(self.capturer.close)  # type: ignore[attr-defined]
            except Exception:
                logger.warning("Runtime resource cleanup failed", exc_info=True)
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=3.0)
        if not self._thread.is_alive() and not self._loop.is_closed():
            try:
                self._loop.close()
            except Exception:
                logger.warning("Runtime resource cleanup failed", exc_info=True)

    def set_mode(self, mode: OperationMode) -> None:
        prev = self.mode
        self.mode = mode
        if prev != mode and self._listener is not None:
            self.trigger_kill("Voice mode changed")
        elif prev != mode and mode in (OperationMode.GUIDE, OperationMode.DRY_RUN):
            with self._task_lock:
                has_active = self._active_task is not None and not self._active_task.done()
            if has_active:
                self.trigger_kill(f"Switched to {mode.value.replace('_', '-')} mode")

    def trigger_kill(self, reason: str = "Double-Esc kill switch") -> None:
        """Immediately abort active actions, stop recording, clear overlays, and show STOPPED pill."""
        with self._task_lock:
            self._close_listener()
            self._generation += 1
            self.kill_switch.trigger(reason)
        self._stop_recorder_if_active()
        if self._started:
            asyncio.run_coroutine_threadsafe(self._cancel_active(reason), self._loop)

    async def _cancel_active(self, reason: str) -> None:
        with self._task_lock:
            task = self._active_task
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                logger.debug("Cancelled previous goal")
            except Exception:
                logger.warning("Previous goal failed during cancellation", exc_info=True)
        await self.overlay.clear_overlays()
        await self.overlay.set_status(OverlayState.STOPPED, self.mode.value, reason[:50])

    def refresh_voice_settings(self) -> None:
        with self._task_lock:
            if not self.config.voice.interrupt_by_voice:
                self._close_listener()

    def _on_recording_started(self) -> None:
        if not self._started:
            return
        asyncio.run_coroutine_threadsafe(self._speculative_warmup_and_pill(), self._loop)

    async def _speculative_warmup_and_pill(self) -> None:
        await self._listening(self._recording_generation)
        self.agent.trigger_speculative_warmup()

    def on_ptt_press(self) -> None:
        """Start push-to-talk recording and speculatively warm up Ollama in VRAM."""
        if self.recorder.is_recording:
            return
        self._recording_generation = self._invalidate_pending()
        started = self.recorder.start()
        if not started and self._started:
            asyncio.run_coroutine_threadsafe(
                self.overlay.set_status(OverlayState.ERROR, self.mode.value, "Microphone unavailable"),
                self._loop,
            )

    def on_ptt_release(self) -> None:
        """Stop recording, transcribe locally on CPU, and dispatch to AgentLoop."""
        generation = self._recording_generation
        audio = self.recorder.stop()
        if generation != self._generation:
            return
        if audio.size == 0 or not self._started:
            if self._started:
                asyncio.run_coroutine_threadsafe(
                    self.overlay.set_status(OverlayState.IDLE, self.mode.value, "Ready"),
                    self._loop,
                )
            return
        asyncio.run_coroutine_threadsafe(
            self._transcribe_and_run(audio, generation, self.mode), self._loop
        )

    async def _transcribe_and_run(self, audio: object, generation: int, mode: OperationMode) -> None:
        if generation != self._generation:
            return
        await self.overlay.set_status(OverlayState.THINKING, self.mode.value, "Transcribing (CPU)…")
        try:
            res = await asyncio.to_thread(
                self.stt.transcribe_audio,
                audio,  # type: ignore[arg-type]
                self.config.voice.sample_rate,
            )
            if generation != self._generation or mode != self.mode:
                return
            if not res.speech_detected or not res.text:
                await self.overlay.set_status(OverlayState.IDLE, self.mode.value, "No speech detected")
                return
            await self._run_goal_coro(res.text, mode, generation, voice=True)
        except Exception as exc:
            if generation != self._generation:
                return
            logger.exception("Voice transcription/execution error")
            await self.overlay.set_status(OverlayState.ERROR, self.mode.value, str(exc)[:60])

    def submit_text_goal(self, goal: str, mode: OperationMode | None = None) -> Future[TaskResult]:
        """Submit a text goal from the Tray Command Palette or tests asynchronously."""
        if not self._started:
            self.start()
        return asyncio.run_coroutine_threadsafe(
            self._run_goal_coro(goal, mode or self.mode, self._invalidate_pending()),
            self._loop,
        )

    async def _run_goal_coro(
        self, goal: str, mode: OperationMode, generation: int, *, voice: bool = False
    ) -> TaskResult:
        with self._task_lock:
            if generation != self._generation:
                return TaskResult(status="stopped", summary="Superseded", mode=mode)
            prev = self._active_task
        if prev is not None and not prev.done():
            prev.cancel()
            try:
                await prev
            except asyncio.CancelledError:
                logger.debug("Cancelled previous goal")
            except Exception:
                logger.warning("Previous goal failed during cancellation", exc_info=True)
        with self._task_lock:
            if generation != self._generation:
                return TaskResult(status="stopped", summary="Superseded", mode=mode)
            self.kill_switch.reset()
            task = asyncio.create_task(self.agent.run(goal=goal, mode=mode))
            self._active_task = task
            if voice and self.config.voice.enabled and self.config.voice.interrupt_by_voice:
                self._watch_voice(generation, mode)
        try:
            return await task
        except asyncio.CancelledError:
            return TaskResult(status="stopped", summary="Cancelled", mode=mode)
        finally:
            with self._task_lock:
                if self._active_task is task:
                    self._active_task = None
                    if generation == self._generation:
                        self._close_listener()
