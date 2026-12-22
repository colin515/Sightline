"""Global keyboard listener for double-Esc kill switch and configurable push-to-talk."""

from __future__ import annotations

import logging
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

from sightline.win32.input_driver import SIGHTLINE_INPUT_TAG

logger = logging.getLogger(__name__)
_MODIFIER_KEYS = frozenset({"ctrl", "alt", "shift", "win"})


class GlobalHotkeyListener:
    """Listens globally for double-Esc kill switch and push-to-talk (e.g., Ctrl+Space).

    Uses pynput in a dedicated daemon thread (never blocking asyncio event loops), filters out
    Sightline's own synthetic SendInput events (`SIGHTLINE_INPUT_TAG`) on Windows so automated
    keystrokes never self-trigger hotkeys or the kill switch, and degrades cleanly in headless
    environments where no display server / input hook exists.
    """

    def __init__(
        self,
        on_double_esc: Callable[[], None],
        on_ptt_press: Callable[[], None] | None = None,
        on_ptt_release: Callable[[], None] | None = None,
        on_palette_trigger: Callable[[], None] | None = None,
        ptt_hotkey: str = "ctrl+space",
        palette_hotkey: str = "ctrl+shift+space",
        double_esc_window_s: float = 1.0,
    ) -> None:
        self._on_double_esc = on_double_esc
        self._on_ptt_press = on_ptt_press
        self._on_ptt_release = on_ptt_release
        self._on_palette_trigger = on_palette_trigger
        self._ptt_keys = {part.strip().lower() for part in ptt_hotkey.split("+") if part.strip()}
        self._palette_keys = {part.strip().lower() for part in palette_hotkey.split("+") if part.strip()}
        self._double_esc_window_s = double_esc_window_s

        self._pressed: set[str] = set()
        self._ptt_active = False
        self._palette_fired = False
        self._last_esc_t = 0.0
        self._lock = threading.Lock()
        self._listener: object | None = None
        self._running = False

    def update_ptt_hotkey(self, ptt_hotkey: str) -> None:
        """Update the Push-to-Talk key chord live without restarting the hook thread."""
        parsed = {part.strip().lower() for part in ptt_hotkey.split("+") if part.strip()}
        if not parsed:
            return
        with self._lock:
            self._ptt_keys = parsed
            self._ptt_active = False

    @staticmethod
    def _is_synthetic_sightline_event(data: Any) -> bool:
        """Return True if a Windows KBDLLHOOKSTRUCT event originated from Sightline's SendInput."""
        return getattr(data, "dwExtraInfo", None) == SIGHTLINE_INPUT_TAG

    def _normalize_key(self, key: object) -> str:
        name = getattr(key, "name", None)
        if isinstance(name, str):
            low = name.lower()
            if low in ("ctrl_l", "ctrl_r"):
                return "ctrl"
            if low in ("alt_l", "alt_r", "alt_gr"):
                return "alt"
            if low in ("shift_l", "shift_r"):
                return "shift"
            if low in ("cmd", "cmd_l", "cmd_r"):
                return "win"
            return low
        char = getattr(key, "char", None)
        if isinstance(char, str) and char:
            code = ord(char[0])
            if 1 <= code <= 26:
                return chr(code + 96)
            return char.lower()
        return ""

    def handle_key_press(self, key_name: str, now: float | None = None) -> None:
        """Process a normalized key-down event (also directly testable without OS hooks)."""
        ts = time.monotonic() if now is None else now
        fire_kill = False
        fire_ptt_press = False
        fire_palette = False

        with self._lock:
            if not key_name:
                return
            # Ignore OS key auto-repeat while a key is already held down
            if key_name in self._pressed:
                return

            if key_name == "esc":
                if self._last_esc_t > 0 and (ts - self._last_esc_t) <= self._double_esc_window_s:
                    self._last_esc_t = 0.0
                    self._pressed.clear()
                    self._ptt_active = False
                    self._palette_fired = False
                    fire_kill = True
                else:
                    self._last_esc_t = ts

            if not fire_kill:
                self._pressed.add(key_name)
                held_mods = self._pressed & _MODIFIER_KEYS
                if (
                    self._palette_keys
                    and not self._palette_fired
                    and not self._ptt_active
                    and self._palette_keys.issubset(self._pressed)
                    and not (held_mods - self._palette_keys)
                ):
                    self._palette_fired = True
                    fire_palette = True
                elif (
                    self._ptt_keys
                    and not self._ptt_active
                    and not self._palette_fired
                    and self._ptt_keys.issubset(self._pressed)
                    and not (held_mods - self._ptt_keys)
                    and not (self._palette_keys and self._palette_keys.issubset(self._pressed))
                ):
                    self._ptt_active = True
                    fire_ptt_press = True

        if fire_kill:
            try:
                self._on_double_esc()
            except Exception:
                logger.exception("Error in double-Esc kill switch callback")
        if fire_palette and self._on_palette_trigger is not None:
            try:
                self._on_palette_trigger()
            except Exception:
                logger.exception("Error in Command Palette hotkey callback")
        if fire_ptt_press and self._on_ptt_press is not None:
            try:
                self._on_ptt_press()
            except Exception:
                logger.exception("Error in PTT press callback")

    def handle_key_release(self, key_name: str) -> None:
        """Process a normalized key-up event."""
        fire_ptt_release = False
        with self._lock:
            if key_name:
                self._pressed.discard(key_name)
            if self._palette_fired and not self._palette_keys.issubset(self._pressed):
                self._palette_fired = False
            if self._ptt_active and not self._ptt_keys.issubset(self._pressed):
                self._ptt_active = False
                fire_ptt_release = True

        if fire_ptt_release and self._on_ptt_release is not None:
            try:
                self._on_ptt_release()
            except Exception:
                logger.exception("Error in PTT release callback")

    def start(self) -> bool:
        """Start the global OS keyboard hook listener. Returns False if unavailable."""
        if self._running:
            return True
        try:
            from pynput import keyboard

            def _on_press(key: object) -> None:
                norm = self._normalize_key(key)
                if norm:
                    self.handle_key_press(norm)

            def _on_release(key: object) -> None:
                norm = self._normalize_key(key)
                if norm:
                    self.handle_key_release(norm)

            kwargs: dict[str, Any] = {"on_press": _on_press, "on_release": _on_release}
            if sys.platform == "win32":
                kwargs["win32_event_filter"] = (
                    lambda _msg, data: not self._is_synthetic_sightline_event(data)
                )

            listener = keyboard.Listener(**kwargs)
            listener.daemon = True
            listener.start()
            self._listener = listener
            self._running = True
            return True
        except Exception as exc:
            logger.warning("Global hotkey listener unavailable in this environment: %s", exc)
            return False

    def stop(self) -> None:
        """Stop the global OS keyboard hook cleanly."""
        self._running = False
        listener = self._listener
        self._listener = None
        if listener is not None and hasattr(listener, "stop"):
            try:
                listener.stop()
            except Exception:
                logging.getLogger(__name__).debug("Hotkey cleanup failed", exc_info=True)
