"""Ultra-fast deterministic zero-LLM command router for 60+ Windows & browser actions."""

from __future__ import annotations

import re
import time
import unicodedata
from dataclasses import dataclass

from sightline.models import ActionCommand

_POLITE_PREFIX = re.compile(
    r"^(?:uh+|um+|er+|äh+m?|ok(?:ay)?|also|hey\s+sightline|ok\s+sightline|sightline|"
    r"please|bitte|can\s+you|could\s+you|would\s+you|kannst\s+du|könntest\s+du)\b[\s,!.:]*",
    re.IGNORECASE,
)
_POLITE_SUFFIX = re.compile(r"[\s,]*(?:please|bitte|now|jetzt|thanks|danke|thank\s+you)[\s.!?]*$", re.IGNORECASE)
_TASKY_WORDS = re.compile(
    r"\b(?:and|then|after|before|into|onto|where|which|that|because|until|while|"
    r"click|type|search|find|highlight|explain|show|"
    r"und|dann|danach|bevor|klicke|tippe|suche|markiere|erkläre|erklaere|zeige)\b",
    re.IGNORECASE,
)

BROWSER_PROCESSES = frozenset(
    {
        "chrome",
        "chrome.exe",
        "msedge",
        "msedge.exe",
        "firefox",
        "firefox.exe",
        "brave",
        "brave.exe",
        "opera",
        "opera.exe",
        "vivaldi",
        "vivaldi.exe",
        "arc",
        "arc.exe",
        "zen",
        "zen.exe",
        "waterfox",
        "waterfox.exe",
        "tor",
        "tor.exe",
        "mullvad",
    }
)

# Exact phrase -> (verb, args, browser_only)
EXACT_COMMANDS: dict[str, tuple[str, dict[str, object], bool]] = {
    # Sightline control
    "stop": ("done", {"summary": "Stopped by user", "stop_signal": True}, False),
    "cancel": ("done", {"summary": "Cancelled by user", "stop_signal": True}, False),
    "abort": ("done", {"summary": "Aborted by user", "stop_signal": True}, False),
    "clear": ("clear_overlays", {}, False),
    "clear overlay": ("clear_overlays", {}, False),
    "clear overlays": ("clear_overlays", {}, False),
    "clear screen": ("clear_overlays", {}, False),
    "hide overlay": ("clear_overlays", {}, False),
    "hide overlays": ("clear_overlays", {}, False),
    "clear annotations": ("clear_overlays", {}, False),
    # Browser tabs & navigation
    "next tab": ("hotkey", {"keys": ["ctrl", "tab"]}, True),
    "switch tab": ("hotkey", {"keys": ["ctrl", "tab"]}, True),
    "previous tab": ("hotkey", {"keys": ["ctrl", "shift", "tab"]}, True),
    "prev tab": ("hotkey", {"keys": ["ctrl", "shift", "tab"]}, True),
    "last tab": ("hotkey", {"keys": ["ctrl", "shift", "tab"]}, True),
    "new tab": ("hotkey", {"keys": ["ctrl", "t"]}, True),
    "open new tab": ("hotkey", {"keys": ["ctrl", "t"]}, True),
    "close tab": ("hotkey", {"keys": ["ctrl", "w"]}, True),
    "close this tab": ("hotkey", {"keys": ["ctrl", "w"]}, True),
    "reopen tab": ("hotkey", {"keys": ["ctrl", "shift", "t"]}, True),
    "reopen closed tab": ("hotkey", {"keys": ["ctrl", "shift", "t"]}, True),
    "undo close tab": ("hotkey", {"keys": ["ctrl", "shift", "t"]}, True),
    "reload": ("hotkey", {"keys": ["ctrl", "r"]}, True),
    "reload page": ("hotkey", {"keys": ["ctrl", "r"]}, True),
    "refresh": ("hotkey", {"keys": ["ctrl", "r"]}, True),
    "refresh page": ("hotkey", {"keys": ["ctrl", "r"]}, True),
    "hard refresh": ("hotkey", {"keys": ["ctrl", "shift", "r"]}, True),
    "hard reload": ("hotkey", {"keys": ["ctrl", "shift", "r"]}, True),
    "go back": ("hotkey", {"keys": ["alt", "left"]}, True),
    "navigate back": ("hotkey", {"keys": ["alt", "left"]}, True),
    "back": ("hotkey", {"keys": ["alt", "left"]}, True),
    "go forward": ("hotkey", {"keys": ["alt", "right"]}, True),
    "navigate forward": ("hotkey", {"keys": ["alt", "right"]}, True),
    "address bar": ("hotkey", {"keys": ["ctrl", "l"]}, True),
    "focus address bar": ("hotkey", {"keys": ["ctrl", "l"]}, True),
    "url bar": ("hotkey", {"keys": ["ctrl", "l"]}, True),
    "find on page": ("hotkey", {"keys": ["ctrl", "f"]}, True),
    "open find": ("hotkey", {"keys": ["ctrl", "f"]}, True),
    "find": ("hotkey", {"keys": ["ctrl", "f"]}, True),
    "open downloads": ("hotkey", {"keys": ["ctrl", "j"]}, True),
    "show downloads": ("hotkey", {"keys": ["ctrl", "j"]}, True),
    "open history": ("hotkey", {"keys": ["ctrl", "h"]}, True),
    "show history": ("hotkey", {"keys": ["ctrl", "h"]}, True),
    "open bookmarks": ("hotkey", {"keys": ["ctrl", "shift", "o"]}, True),
    "bookmark page": ("hotkey", {"keys": ["ctrl", "d"]}, True),
    "open devtools": ("hotkey", {"keys": ["f12"]}, True),
    "developer tools": ("hotkey", {"keys": ["f12"]}, True),
    "new private window": ("hotkey", {"keys": ["ctrl", "shift", "n"]}, True),
    "new incognito window": ("hotkey", {"keys": ["ctrl", "shift", "n"]}, True),
    # Zoom
    "zoom in": ("hotkey", {"keys": ["ctrl", "plus"]}, False),
    "zoom out": ("hotkey", {"keys": ["ctrl", "minus"]}, False),
    "reset zoom": ("hotkey", {"keys": ["ctrl", "0"]}, False),
    "actual size": ("hotkey", {"keys": ["ctrl", "0"]}, False),
    # Editing & clipboard
    "undo": ("hotkey", {"keys": ["ctrl", "z"]}, False),
    "redo": ("hotkey", {"keys": ["ctrl", "y"]}, False),
    "copy": ("hotkey", {"keys": ["ctrl", "c"]}, False),
    "cut": ("hotkey", {"keys": ["ctrl", "x"]}, False),
    "paste": ("hotkey", {"keys": ["ctrl", "v"]}, False),
    "select all": ("hotkey", {"keys": ["ctrl", "a"]}, False),
    "save": ("hotkey", {"keys": ["ctrl", "s"]}, False),
    "save file": ("hotkey", {"keys": ["ctrl", "s"]}, False),
    "print": ("hotkey", {"keys": ["ctrl", "p"]}, False),
    "new window": ("hotkey", {"keys": ["ctrl", "n"]}, False),
    "fullscreen": ("hotkey", {"keys": ["f11"]}, False),
    "toggle fullscreen": ("hotkey", {"keys": ["f11"]}, False),
    # Windows 10/11 window & desktop management
    "switch window": ("hotkey", {"keys": ["alt", "tab"]}, False),
    "next window": ("hotkey", {"keys": ["alt", "tab"]}, False),
    "alt tab": ("hotkey", {"keys": ["alt", "tab"]}, False),
    "previous window": ("hotkey", {"keys": ["alt", "shift", "tab"]}, False),
    "snap left": ("hotkey", {"keys": ["win", "left"]}, False),
    "snap window left": ("hotkey", {"keys": ["win", "left"]}, False),
    "snap right": ("hotkey", {"keys": ["win", "right"]}, False),
    "snap window right": ("hotkey", {"keys": ["win", "right"]}, False),
    "maximize": ("hotkey", {"keys": ["win", "up"]}, False),
    "maximize window": ("hotkey", {"keys": ["win", "up"]}, False),
    "minimize": ("hotkey", {"keys": ["win", "down"]}, False),
    "minimize window": ("hotkey", {"keys": ["win", "down"]}, False),
    "show desktop": ("hotkey", {"keys": ["win", "d"]}, False),
    "minimize all": ("hotkey", {"keys": ["win", "m"]}, False),
    "quick settings": ("hotkey", {"keys": ["win", "a"]}, False),
    "open bookmark manager": ("hotkey", {"keys": ["ctrl", "shift", "o"]}, True),
    "task view": ("hotkey", {"keys": ["win", "tab"]}, False),
    "new desktop": ("hotkey", {"keys": ["ctrl", "win", "d"]}, False),
    "next desktop": ("hotkey", {"keys": ["ctrl", "win", "right"]}, False),
    "previous desktop": ("hotkey", {"keys": ["ctrl", "win", "left"]}, False),
    "close window": ("hotkey", {"keys": ["alt", "f4"]}, False),
    "close app": ("hotkey", {"keys": ["alt", "f4"]}, False),
    "quit app": ("hotkey", {"keys": ["alt", "f4"]}, False),
    "open settings": ("hotkey", {"keys": ["win", "i"]}, False),
    "windows settings": ("hotkey", {"keys": ["win", "i"]}, False),
    "open explorer": ("hotkey", {"keys": ["win", "e"]}, False),
    "open file explorer": ("hotkey", {"keys": ["win", "e"]}, False),
    "open clipboard": ("hotkey", {"keys": ["win", "v"]}, False),
    "clipboard history": ("hotkey", {"keys": ["win", "v"]}, False),
    "open start search": ("hotkey", {"keys": ["win", "s"]}, False),
    "take screenshot": ("hotkey", {"keys": ["win", "shift", "s"]}, False),
    "snipping tool": ("hotkey", {"keys": ["win", "shift", "s"]}, False),
    "open task manager": ("hotkey", {"keys": ["ctrl", "shift", "esc"]}, False),
    "task manager": ("hotkey", {"keys": ["ctrl", "shift", "esc"]}, False),
    # Media & Volume
    "mute": ("hotkey", {"keys": ["volume_mute"]}, False),
    "unmute": ("hotkey", {"keys": ["volume_mute"]}, False),
    "toggle mute": ("hotkey", {"keys": ["volume_mute"]}, False),
    "volume up": ("hotkey", {"keys": ["volume_up"]}, False),
    "turn up volume": ("hotkey", {"keys": ["volume_up"]}, False),
    "louder": ("hotkey", {"keys": ["volume_up"]}, False),
    "volume down": ("hotkey", {"keys": ["volume_down"]}, False),
    "turn down volume": ("hotkey", {"keys": ["volume_down"]}, False),
    "quieter": ("hotkey", {"keys": ["volume_down"]}, False),
    "play pause": ("hotkey", {"keys": ["media_play_pause"]}, False),
    "pause media": ("hotkey", {"keys": ["media_play_pause"]}, False),
    "resume media": ("hotkey", {"keys": ["media_play_pause"]}, False),
    "next track": ("hotkey", {"keys": ["media_next"]}, False),
    "skip song": ("hotkey", {"keys": ["media_next"]}, False),
    "previous track": ("hotkey", {"keys": ["media_prev"]}, False),
    # Page navigation
    "page down": ("hotkey", {"keys": ["pagedown"]}, False),
    "page up": ("hotkey", {"keys": ["pageup"]}, False),
    "scroll to top": ("hotkey", {"keys": ["ctrl", "home"]}, False),
    "go to top": ("hotkey", {"keys": ["ctrl", "home"]}, False),
    "scroll to bottom": ("hotkey", {"keys": ["ctrl", "end"]}, False),
    "go to bottom": ("hotkey", {"keys": ["ctrl", "end"]}, False),
    # German & Swiss-German (de-DE / de-CH) zero-LLM commands
    "stopp": ("done", {"summary": "Vom Benutzer gestoppt", "stop_signal": True}, False),
    "abbrechen": ("done", {"summary": "Abgebrochen", "stop_signal": True}, False),
    "overlay löschen": ("clear_overlays", {}, False),
    "overlays löschen": ("clear_overlays", {}, False),
    "overlay ausblenden": ("clear_overlays", {}, False),
    "nächster tab": ("hotkey", {"keys": ["ctrl", "tab"]}, True),
    "vorheriger tab": ("hotkey", {"keys": ["ctrl", "shift", "tab"]}, True),
    "neuer tab": ("hotkey", {"keys": ["ctrl", "t"]}, True),
    "tab schließen": ("hotkey", {"keys": ["ctrl", "w"]}, True),
    "tab schliessen": ("hotkey", {"keys": ["ctrl", "w"]}, True),
    "neu laden": ("hotkey", {"keys": ["ctrl", "r"]}, True),
    "seite neu laden": ("hotkey", {"keys": ["ctrl", "r"]}, True),
    "aktualisieren": ("hotkey", {"keys": ["ctrl", "r"]}, True),
    "zurück": ("hotkey", {"keys": ["alt", "left"]}, True),
    "vorwärts": ("hotkey", {"keys": ["alt", "right"]}, True),
    "rückgängig": ("hotkey", {"keys": ["ctrl", "z"]}, False),
    "wiederholen": ("hotkey", {"keys": ["ctrl", "y"]}, False),
    "kopieren": ("hotkey", {"keys": ["ctrl", "c"]}, False),
    "einfügen": ("hotkey", {"keys": ["ctrl", "v"]}, False),
    "ausschneiden": ("hotkey", {"keys": ["ctrl", "x"]}, False),
    "alles markieren": ("hotkey", {"keys": ["ctrl", "a"]}, False),
    "speichern": ("hotkey", {"keys": ["ctrl", "s"]}, False),
    "stumm": ("hotkey", {"keys": ["volume_mute"]}, False),
    "ton aus": ("hotkey", {"keys": ["volume_mute"]}, False),
    "lauter": ("hotkey", {"keys": ["volume_up"]}, False),
    "leiser": ("hotkey", {"keys": ["volume_down"]}, False),
    "fenster links": ("hotkey", {"keys": ["win", "left"]}, False),
    "fenster rechts": ("hotkey", {"keys": ["win", "right"]}, False),
    "maximieren": ("hotkey", {"keys": ["win", "up"]}, False),
    "minimieren": ("hotkey", {"keys": ["win", "down"]}, False),
    "desktop anzeigen": ("hotkey", {"keys": ["win", "d"]}, False),
    "fenster schließen": ("hotkey", {"keys": ["alt", "f4"]}, False),
    "fenster schliessen": ("hotkey", {"keys": ["alt", "f4"]}, False),
    "vollbild": ("hotkey", {"keys": ["f11"]}, False),
    "screenshot": ("hotkey", {"keys": ["win", "shift", "s"]}, False),
    "bildschirmfoto": ("hotkey", {"keys": ["win", "shift", "s"]}, False),
    "zwischenablage": ("hotkey", {"keys": ["win", "v"]}, False),
    "vergrößern": ("hotkey", {"keys": ["ctrl", "plus"]}, False),
    "vergrössern": ("hotkey", {"keys": ["ctrl", "plus"]}, False),
    "verkleinern": ("hotkey", {"keys": ["ctrl", "minus"]}, False),
    "windows einstellungen": ("hotkey", {"keys": ["win", "i"]}, False),
    "task manager öffnen": ("hotkey", {"keys": ["ctrl", "shift", "esc"]}, False),
}

_SCROLL_RE = re.compile(
    r"^scroll\s+(up|down|left|right)(?:\s+(\d+|a\s+little|slightly|a\s+lot|far|more|page|half\s+page))?$",
    re.IGNORECASE,
)
_DE_SCROLL_RE = re.compile(
    r"^(?:scrolle?|nach)\s+(?:nach\s+)?(hoch|rauf|oben|runter|hinunter|unten|links|rechts)"
    r"(?:\s+(\d+|ein\s+bisschen|wenig|viel|stark|weiter))?(?:\s+scrollen)?$",
    re.IGNORECASE,
)
_REPEAT_SCROLL_RE = re.compile(
    r"^(?:scroll\s+more|keep\s+scrolling|a\s+little\s+more|more|"
    r"weiter\s+scrollen|noch\s+mehr|noch\s+ein\s+bisschen|ein\s+bisschen\s+weiter)$",
    re.IGNORECASE,
)
_TAB_NUM_RE = re.compile(r"^(?:go\s+to|switch\s+to|open|gehe\s+zu|wechsle\s+zu)?\s*tab\s+([1-8])$", re.IGNORECASE)
_OPEN_APP_RE = re.compile(
    r"^(?:open|launch|switch\s+to|focus|öffne|starte|wechsle\s+zu)\s+(?:the\s+|my\s+|den\s+|die\s+|das\s+)?([a-z0-9äöüß][a-z0-9äöüß ._-]{0,38})$",
    re.IGNORECASE,
)
_PRESS_HOTKEY_RE = re.compile(
    r"^(?:press|hit|hotkey|drücke|druecke)\s+([a-z0-9_+-]+(?:\s*\+\s*[a-z0-9_+-]+)*)$",
    re.IGNORECASE,
)

_FORBIDDEN_OPEN_TARGETS = frozenset(
    {
        "tab",
        "new tab",
        "window",
        "it",
        "this",
        "that",
        "link",
        "menu",
        "page",
        "video",
        "file",
        "folder",
        "settings",
        "account",
        "preferences",
        "profile",
        "options",
        "properties",
        "sidebar",
        "panel",
        "inbox",
        "notifications",
        "extensions",
        "einstellungen",
        "menü",
        "seite",
        "datei",
        "ordner",
        "konto",
        "profil",
        "fenster",
    }
)

_UI_SUBTARGET_WORDS = frozenset(
    {
        "settings",
        "preferences",
        "menu",
        "dialog",
        "modal",
        "popup",
        "panel",
        "sidebar",
        "profile",
        "account",
        "options",
        "tab",
        "page",
        "video",
        "playlist",
        "channel",
        "comments",
        "inbox",
        "notifications",
        "extensions",
        "properties",
        "history",
        "downloads",
        "bookmarks",
        "einstellungen",
        "menü",
        "seite",
        "datei",
        "ordner",
        "konto",
        "profil",
        "verlauf",
        "lesezeichen",
    }
)


@dataclass(slots=True)
class ScrollMemory:
    """Remembers last scroll direction/amount for natural follow-up phrases."""

    direction: str
    amount: int
    timestamp: float


def is_browser_process(process_name: str | None) -> bool:
    """Return True if the foreground Windows process is a known web browser."""
    if not process_name:
        return False
    low = process_name.strip().lower()
    if low in BROWSER_PROCESSES:
        return True
    return any(b in low for b in ("chrome", "edge", "firefox", "brave", "opera", "vivaldi"))


def normalize_utterance(text: str) -> str:
    """Clean polite wrappers, trailing punctuation, and normalize Unicode (NFC)."""
    clean = unicodedata.normalize("NFC", text).strip()
    if not clean or "\n" in clean or len(clean) > 220:
        return ""
    for _ in range(3):
        updated = _POLITE_PREFIX.sub("", clean).strip()
        if updated == clean:
            break
        clean = updated
    clean = _POLITE_SUFFIX.sub("", clean).strip()
    clean = re.sub(r"[.!?]+$", "", clean).strip()
    clean = re.sub(r"\s+", " ", clean)
    return clean


class InstantRouter:
    """Deterministic zero-LLM router handling 60+ common Windows & browser commands in <1 ms."""

    REPEAT_WINDOW_S = 15.0

    def __init__(self) -> None:
        self._last_scroll: ScrollMemory | None = None

    def match(
        self,
        utterance: str,
        foreground_process: str | None = None,
        now: float | None = None,
    ) -> list[ActionCommand] | None:
        """Return deterministic ActionCommand list if matched, else None for LLM handoff."""
        norm = normalize_utterance(utterance)
        if not norm:
            return None
        low = norm.lower()
        ts = time.monotonic() if now is None else now

        # 1. Exact phrase table (60+ entries)
        if low in EXACT_COMMANDS:
            verb, args, browser_only = EXACT_COMMANDS[low]
            if browser_only and foreground_process and not is_browser_process(foreground_process):
                return None
            return [ActionCommand(verb=verb, args=dict(args), raw_line=low, source="instant")]

        # 2. Scroll with direction and optional magnitude
        m_scroll = _SCROLL_RE.match(low)
        if m_scroll:
            direction = m_scroll.group(1).lower()
            mag_raw = (m_scroll.group(2) or "").lower().strip()
            amount = 4
            if mag_raw.isdigit():
                amount = max(1, min(30, int(mag_raw)))
            elif mag_raw in ("a little", "slightly"):
                amount = 2
            elif mag_raw in ("a lot", "far"):
                amount = 10
            elif mag_raw == "half page":
                amount = 6
            elif mag_raw == "page":
                amount = 12
            elif mag_raw == "more":
                amount = 5
            self._last_scroll = ScrollMemory(direction=direction, amount=amount, timestamp=ts)
            return [
                ActionCommand(
                    verb="scroll",
                    args={"direction": direction, "amount": amount},
                    raw_line=f"scroll {direction} {amount}",
                    source="instant",
                )
            ]

        # 2b. German / Swiss-German scroll ("scroll runter", "nach oben 6")
        m_de_scroll = _DE_SCROLL_RE.match(low)
        if m_de_scroll:
            dir_map = {
                "hoch": "up",
                "rauf": "up",
                "oben": "up",
                "runter": "down",
                "hinunter": "down",
                "unten": "down",
                "links": "left",
                "rechts": "right",
            }
            direction = dir_map[m_de_scroll.group(1).lower()]
            mag_raw = (m_de_scroll.group(2) or "").lower().strip()
            amount = 4
            if mag_raw.isdigit():
                amount = max(1, min(30, int(mag_raw)))
            elif mag_raw in ("ein bisschen", "wenig"):
                amount = 2
            elif mag_raw in ("viel", "stark"):
                amount = 10
            self._last_scroll = ScrollMemory(direction=direction, amount=amount, timestamp=ts)
            return [
                ActionCommand(
                    verb="scroll",
                    args={"direction": direction, "amount": amount},
                    raw_line=f"scroll {direction} {amount}",
                    source="instant",
                )
            ]

        # 3. Repeat last scroll within 15s window
        if _REPEAT_SCROLL_RE.match(low) and self._last_scroll is not None:
            if 0.0 <= (ts - self._last_scroll.timestamp) <= self.REPEAT_WINDOW_S:
                amount = (
                    max(1, self._last_scroll.amount // 2)
                    if ("little" in low or "bisschen" in low or "wenig" in low)
                    else self._last_scroll.amount
                )
                direction = self._last_scroll.direction
                self._last_scroll = ScrollMemory(direction=direction, amount=amount, timestamp=ts)
                return [
                    ActionCommand(
                        verb="scroll",
                        args={"direction": direction, "amount": amount},
                        raw_line=f"scroll {direction} {amount}",
                        source="instant",
                    )
                ]

        # 4. Browser tab 1..8
        m_tab = _TAB_NUM_RE.match(low)
        if m_tab:
            if foreground_process and not is_browser_process(foreground_process):
                return None
            digit = m_tab.group(1)
            return [
                ActionCommand(
                    verb="hotkey",
                    args={"keys": ["ctrl", digit]},
                    raw_line=f"hotkey ctrl+{digit}",
                    source="instant",
                )
            ]

        # 5. Direct hotkey ("press ctrl+shift+t")
        m_hk = _PRESS_HOTKEY_RE.match(low)
        if m_hk:
            raw_keys = [k.strip().lower() for k in m_hk.group(1).split("+") if k.strip()]
            if 1 <= len(raw_keys) <= 4:
                return [
                    ActionCommand(
                        verb="hotkey",
                        args={"keys": raw_keys},
                        raw_line=f"hotkey {'+'.join(raw_keys)}",
                        source="instant",
                    )
                ]

        # 6. Open/focus simple app name (reject multi-step / in-app UI navigation / file-in-app phrases)
        m_open = _OPEN_APP_RE.match(norm)
        if m_open and not _TASKY_WORDS.search(norm):
            target = m_open.group(1).strip()
            target_low = target.lower()
            words = target.split()
            words_low = [w.lower() for w in words]
            has_file_ext = any(
                bool(re.search(r"\.[a-z0-9]{2,5}$", w)) and not w.endswith(".exe")
                for w in words_low
            )
            has_prep = any(w in {"in", "with", "from", "on", "at", "mit", "aus"} for w in words_low)
            if (
                1 <= len(words) <= 3
                and not has_file_ext
                and not has_prep
                and target_low not in _FORBIDDEN_OPEN_TARGETS
                and not any(w in _UI_SUBTARGET_WORDS for w in words_low)
                and not target_low.startswith(("http", "www."))
            ):
                return [
                    ActionCommand(
                        verb="focus",
                        args={"target": target},
                        raw_line=f'focus "{target}"',
                        source="instant",
                    )
                ]

        return None
