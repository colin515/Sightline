"""Hardcoded Python safety gate, Windows shell de-obfuscation, TypedLine buffer, and double-Esc kill switch."""

from __future__ import annotations

import re
import threading
import time
import unicodedata

from sightline.config import SafetyConfig
from sightline.models import (
    ActionCommand,
    OperationMode,
    RiskLevel,
    SafetyVerdict,
    UIElement,
    UISnapshot,
)

# Windows terminals / shells where typed commands execute directly
SHELL_PROCESSES = frozenset(
    {
        "cmd.exe",
        "powershell.exe",
        "pwsh.exe",
        "windowsterminal.exe",
        "wt.exe",
        "conhost.exe",
        "mintty.exe",
        "bash.exe",
        "wsl.exe",
        "git-bash.exe",
        "alacritty.exe",
        "wezterm-gui.exe",
        "hyper.exe",
    }
)

# Safe Windows editors where Enter creates a newline rather than sending a message
SAFE_EDITOR_PROCESSES = frozenset(
    {
        "notepad.exe",
        "notepad++.exe",
        "code.exe",
        "devenv.exe",
        "sublime_text.exe",
        "winword.exe",
        "obsidian.exe",
    }
)

# Messaging / email apps where Ctrl+Enter or Enter may send externally
MESSAGING_HINTS = ("slack", "discord", "teams", "outlook", "thunderbird", "whatsapp", "telegram", "gmail", "mail")

# Always-confirm hotkeys (never bypassed)
CONFIRM_HOTKEYS: set[frozenset[str]] = {
    frozenset({"alt", "f4"}),
    frozenset({"ctrl", "w"}),
    frozenset({"ctrl", "shift", "w"}),
    frozenset({"ctrl", "q"}),
    frozenset({"ctrl", "shift", "q"}),
    frozenset({"ctrl", "f4"}),
    frozenset({"shift", "delete"}),
    frozenset({"shift", "del"}),
    frozenset({"win", "r"}),
    frozenset({"win", "l"}),
}

# Hard-denied destructive shell / OS commands (checked after de-obfuscation)
_DENY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("unix_rm_rf", re.compile(r"\brm\s+(?:(?:-[a-z]*[rf][a-z]*|--(?:recursive|force))\s+)*(?:-[a-z]*[rf]|--(?:recursive|force))\b", re.IGNORECASE)),
    ("win_del_force", re.compile(r"\b(?:del|erase)\b[^\n]*(?:/[sqf]|-force|-recurse)", re.IGNORECASE)),
    ("win_rd_rmdir", re.compile(r"\b(?:rd|rmdir|deltree)\b[^\n]*(?:/s|/q)", re.IGNORECASE)),
    ("ps_remove_item", re.compile(r"\b(?:remove-item|ri|rm)\b[^\n]*(?:-recurse|-force)", re.IGNORECASE)),
    ("disk_format", re.compile(r"\b(?:format(?:\.com)?\s+[a-z]:|(?:diskpart|clear-disk|format-volume|remove-partition)\b)", re.IGNORECASE)),
    ("boot_reg_vss", re.compile(r"\b(?:bcdedit|vssadmin\s+delete|wmic\s+shadowcopy\s+delete|cipher\s+/w|reg\s+(?:delete|import|restore)|sc\s+delete)\b", re.IGNORECASE)),
    ("power_shutdown", re.compile(r"\b(?:shutdown|stop-computer|restart-computer)\b", re.IGNORECASE)),
    ("ps_encoded", re.compile(r"\b(?:powershell|pwsh)\b[^\n]*[-–—](?:e|en|enc|enco|encod|encode|encoded|encodedc|encodedcommand)\b", re.IGNORECASE)),
    ("remote_exec", re.compile(r"\b(?:curl|wget|irm|invoke-restmethod|invoke-webrequest|iwr)\b[^\n]*\|\s*(?:sh|bash|cmd|powershell|pwsh|iex|invoke-expression)\b", re.IGNORECASE)),
    ("ps_iex", re.compile(r"\b(?:invoke-expression|iex)\s*\(|\[scriptblock\]::create\s*\(", re.IGNORECASE)),
    (
        "win_lolbin",
        re.compile(
            r"\b(?:certutil\b[^\n]*-urlcache\b|bitsadmin\b[^\n]*/transfer\b|"
            r"net\s+user\b[^\n]*/delete\b|net\s+localgroup\b[^\n]*/add\b|"
            r"takeown\b[^\n]*/f\b|icacls\b[^\n]*/(?:grant|reset|remove)\b|"
            r"mshta\b[^\n]*(?:https?://|javascript:|vbscript:)|"
            r"regsvr32\b[^\n]*/i:https?://)",
            re.IGNORECASE,
        ),
    ),
    ("defender_disable", re.compile(r"\b(?:set|add)-mppreference\b[^\n]*-(?:disable|exclusion)", re.IGNORECASE)),
    ("fork_bomb", re.compile(r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:")),
)

# Destructive or irreversible UI button/dialog keywords (EN + DE/CH) requiring explicit confirmation
_CONFIRM_UI_RE = re.compile(
    r"\b(?:delete(?:\s+account|\s+permanently|\s+forever|\s+all)?|permanently\s+delete|"
    r"remove\s+permanently|empty\s+(?:trash|recycle\s+bin)|format\s+drive|uninstall|"
    r"factory\s+reset|erase\s+all|wipe|destroy|revoke|terminate|"
    r"send(?:\s+email|\s+message|\s+now|\s+money)?|post\s+now|publish|submit\s+order|"
    r"pay\s+now|checkout|place\s+order|complete\s+purchase|confirm\s+payment|buy\s+now|"
    r"transfer\s+funds|wire\s+transfer|close\s+without\s+saving|don'?t\s+save|discard\s+changes|"
    r"(?:konto\s+|endgültig\s+|dauerhaft\s+|alle\s+)?löschen|papierkorb\s+leeren|"
    r"konto\s+(?:schließen|schliessen|entfernen)|widerrufen|kündigen|"
    r"deinstallieren|zurücksetzen|formatieren|"
    r"jetzt\s+kaufen|zahlungspflichtig\s+bestellen|bestellung\s+abschließen|bestellung\s+abschliessen|"
    r"jetzt\s+bezahlen|bezahlen|überweisen|geld\s+senden|absenden|abschicken|senden|"
    r"nicht\s+speichern|ohne\s+speichern\s+schließen|ohne\s+speichern\s+schliessen|verwerfen)\b",
    re.IGNORECASE,
)

# Safe back-out buttons inside scary dialogs (clicking Cancel/No/Abbrechen/Nein is always safe!)
_SAFE_BACKOUT_RE = re.compile(
    r"^(?:cancel|no|back|go\s+back|keep|keep\s+editing|never\s+mind|dismiss|"
    r"abbrechen|nein|zurück|behalten|nicht\s+löschen)$",
    re.IGNORECASE,
)


# Confusable Cyrillic/Greek homoglyphs folded to Latin for security pattern matching
_CONFUSABLE_MAP = str.maketrans(
    {
        "\u0430": "a",  # Cyrillic а
        "\u0410": "A",  # Cyrillic А
        "\u0435": "e",  # Cyrillic е
        "\u0415": "E",  # Cyrillic Е
        "\u043e": "o",  # Cyrillic о
        "\u041e": "O",  # Cyrillic О
        "\u0440": "p",  # Cyrillic р
        "\u0420": "P",  # Cyrillic Р
        "\u0441": "c",  # Cyrillic с
        "\u0421": "C",  # Cyrillic С
        "\u0445": "x",  # Cyrillic х
        "\u0425": "X",  # Cyrillic Х
        "\u0443": "y",  # Cyrillic у
        "\u0423": "Y",  # Cyrillic У
        "\u0456": "i",  # Cyrillic і
        "\u0406": "I",  # Cyrillic І
        "\u043c": "m",  # Cyrillic м
        "\u041c": "M",  # Cyrillic М
        "\u043d": "h",  # Cyrillic н
        "\u041d": "H",  # Cyrillic Н
        "\u0442": "t",  # Cyrillic т
        "\u0422": "T",  # Cyrillic Т
        "\u043a": "k",  # Cyrillic к
        "\u041a": "K",  # Cyrillic К
        "\u03b1": "a",  # Greek α
        "\u03bf": "o",  # Greek ο
        "\u03c1": "p",  # Greek ρ
        "\u03b5": "e",  # Greek ε
    }
)


def fold_confusables(raw: str) -> str:
    """Normalize NFKC, strip invisible Cf characters, and fold common Cyrillic/Greek lookalikes."""
    cleaned = "".join(
        ch
        for ch in unicodedata.normalize("NFKC", raw)
        if unicodedata.category(ch) != "Cf"
    )
    return cleaned.translate(_CONFUSABLE_MAP)


def normalize_shell_text(raw: str) -> str:
    """De-obfuscate cmd.exe carets, PowerShell backticks, empty quotes, %var% splits, homoglyphs, and invisible Unicode."""
    # 1. Strip invisible Unicode format characters (Cf), normalize NFKC, and fold homoglyphs
    cleaned = fold_confusables(raw)
    variants: list[str] = [cleaned]

    # 2. Strip cmd.exe caret escapes (`d^e^l`) and PowerShell backtick escapes (``r`m``)
    no_escape = re.sub(r"[\^`]", "", cleaned)
    variants.append(no_escape)

    # 3. Collapse PowerShell string concat (`'Remove'+'-Item'`), empty quotes (`rm""`), and $IFS
    concat_fixed = re.sub(r"""['"]\s*\+\s*['"]""", "", no_escape)
    concat_fixed = re.sub(r"""''|\"\"(?=\S|$)""", "", concat_fixed)
    concat_fixed = re.sub(r"""\$\{IFS\}|\$IFS""", " ", concat_fixed)
    concat_fixed = re.sub(r"""(?<=[A-Za-z0-9_-])['"](?=[A-Za-z0-9_-])""", "", concat_fixed)
    # Strip surrounding quotes/parens from PowerShell call operator `& ('Remove-Item')`
    concat_fixed = re.sub(r"""['"]""", "", concat_fixed)
    variants.append(concat_fixed)

    # 4. Remove empty/splitting cmd `%var%` and `!var!` tokens between letters
    no_vars = re.sub(r"%[A-Za-z0-9_]*%|![A-Za-z0-9_]*!", "", concat_fixed)
    variants.append(no_vars)

    return "\n".join(variants)


def check_shell_text_deny(text: str) -> tuple[bool, str]:
    """Return (is_denied, rule_name) if raw or de-obfuscated text contains a hard-denied command."""
    if not text.strip():
        return (False, "")
    normalized = normalize_shell_text(text)
    for rule_name, pattern in _DENY_PATTERNS:
        if pattern.search(normalized):
            return (True, rule_name)
    return (False, "")


class KillSwitch:
    """Thread-safe global double-Esc instant kill switch."""

    def __init__(self, window_s: float = 1.0) -> None:
        self.window_s = window_s
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._last_esc_t = 0.0
        self._reason = ""

    @property
    def is_triggered(self) -> bool:
        return self._event.is_set()

    @property
    def reason(self) -> str:
        with self._lock:
            return self._reason

    def on_escape(self, now: float | None = None) -> bool:
        """Record an Esc press; trigger kill switch if pressed twice within `window_s`."""
        ts = time.monotonic() if now is None else now
        with self._lock:
            if self._last_esc_t > 0.0 and 0.0 <= (ts - self._last_esc_t) <= self.window_s:
                self._last_esc_t = 0.0
                self._reason = "Double-Esc kill switch activated"
                self._event.set()
                return True
            self._last_esc_t = ts
            return False

    def trigger(self, reason: str = "User stop requested") -> None:
        with self._lock:
            self._reason = reason
            self._event.set()

    def reset(self) -> None:
        with self._lock:
            self._last_esc_t = 0.0
            self._reason = ""
            self._event.clear()


class TypedLineBuffer:
    """Tracks incremental typed fragments across commands to catch split destructive payloads."""

    MAX_CHARS = 4000

    def __init__(self) -> None:
        self._buf = ""

    @property
    def current(self) -> str:
        return self._buf

    def append(self, text: str) -> str:
        self._buf = (self._buf + text)[-self.MAX_CHARS :]
        return self._buf

    def clear(self) -> None:
        self._buf = ""


class SafetyGate:
    """Hardcoded Python safety gate enforcing modes, deny rules, confirmation triggers, and kill switch."""

    def __init__(
        self,
        config: SafetyConfig | None = None,
        kill_switch: KillSwitch | None = None,
    ) -> None:
        self.config = config or SafetyConfig()
        self.kill_switch = kill_switch or KillSwitch(window_s=self.config.double_esc_window_s)
        self.typed_buffer = TypedLineBuffer()

    def reset_turn_state(self) -> None:
        self.typed_buffer.clear()

    def evaluate(
        self,
        command: ActionCommand,
        mode: OperationMode,
        snapshot: UISnapshot | None = None,
        target_element: UIElement | None = None,
    ) -> SafetyVerdict:
        """Evaluate an ActionCommand against hardcoded safety invariants."""
        # 0. Kill switch takes absolute precedence
        if self.kill_switch.is_triggered:
            return SafetyVerdict(
                risk=RiskLevel.DENY,
                reason=self.kill_switch.reason or "Kill switch active",
                denied=True,
                matched_rule="kill_switch",
            )

        # 1. Guide mode hard-blocks ALL mutating OS input verbs
        if mode == OperationMode.GUIDE and command.is_mutating:
            return SafetyVerdict(
                risk=RiskLevel.DENY,
                reason=f"Blocked in Guide mode: '{command.verb}' cannot send mouse/keyboard input.",
                denied=True,
                matched_rule="guide_mode_block",
            )

        if mode == OperationMode.BACKGROUND and command.verb in {"scroll", "focus", "hotkey"}:
            return SafetyVerdict(risk=RiskLevel.DENY, denied=True, matched_rule="background_input",
                                 reason="Physical input is unavailable in Background mode.")

        # 2. Overlay-only commands are safe (parser already enforces anti-phishing asks_for_secret)
        if command.is_overlay_only:
            return SafetyVerdict(
                risk=RiskLevel.SAFE,
                reason="Overlay/control action",
                preview_label=command.raw_line,
            )

        fg_proc = (snapshot.foreground_process if snapshot else "").lower()
        fg_title = (snapshot.foreground_window if snapshot else "").lower()
        in_shell = fg_proc in SHELL_PROCESSES or any(
            k in fg_title for k in ("powershell", "command prompt", "cmd.exe", "terminal")
        )
        in_messaging = any(h in fg_proc or h in fg_title for h in MESSAGING_HINTS)

        # 3. Type text checks (direct + cross-command TypedLineBuffer)
        if command.verb == "type":
            text = str(command.args.get("text", ""))
            submit = bool(command.args.get("submit", False))
            if len(text) > self.config.max_typed_chars:
                return SafetyVerdict(
                    risk=RiskLevel.DENY,
                    reason=f"Typed text exceeds max length ({self.config.max_typed_chars} chars).",
                    denied=True,
                    matched_rule="max_typed_chars",
                )

            combined = self.typed_buffer.append(text)
            denied, rule = check_shell_text_deny(combined)
            if denied:
                self.typed_buffer.clear()
                return SafetyVerdict(
                    risk=RiskLevel.DENY,
                    reason=f"Blocked dangerous command pattern ({rule}).",
                    denied=True,
                    matched_rule=rule,
                )
            if submit:
                self.typed_buffer.clear()

            if in_shell and (submit or "\n" in text):
                return SafetyVerdict(
                    risk=RiskLevel.CONFIRM,
                    reason=f"Confirm executing terminal command: {combined.strip()[:100]}",
                    requires_confirmation=True,
                    matched_rule="terminal_submit",
                    preview_label=f'Run in terminal: "{combined.strip()[:60]}"',
                )
            if in_messaging and submit:
                return SafetyVerdict(
                    risk=RiskLevel.CONFIRM,
                    reason=f'Confirm sending message in {snapshot.foreground_window if snapshot else "app"}',
                    requires_confirmation=True,
                    matched_rule="messaging_send",
                    preview_label=f'Send message: "{text[:60]}"',
                )

        # 4. Hotkey checks
        if command.verb == "hotkey":
            keys = [str(k).lower() for k in command.args.get("keys", [])]
            keyset = frozenset(keys)

            # Pressing Enter after split-typed dangerous command
            if keyset in (frozenset({"enter"}), frozenset({"return"})):
                buffered = self.typed_buffer.current
                denied, rule = check_shell_text_deny(buffered)
                self.typed_buffer.clear()
                if denied:
                    return SafetyVerdict(
                        risk=RiskLevel.DENY,
                        reason=f"Blocked dangerous split-typed command ({rule}).",
                        denied=True,
                        matched_rule=f"split_{rule}",
                    )
                if in_shell and buffered.strip():
                    return SafetyVerdict(
                        risk=RiskLevel.CONFIRM,
                        reason=f"Confirm executing terminal command: {buffered.strip()[:100]}",
                        requires_confirmation=True,
                        matched_rule="terminal_enter",
                    )
                if in_messaging and fg_proc not in SAFE_EDITOR_PROCESSES:
                    return SafetyVerdict(
                        risk=RiskLevel.CONFIRM,
                        reason="Confirm pressing Enter in messaging/email application",
                        requires_confirmation=True,
                        matched_rule="messaging_enter",
                    )

            if keyset in CONFIRM_HOTKEYS:
                combo_str = "+".join(keys)
                return SafetyVerdict(
                    risk=RiskLevel.CONFIRM,
                    reason=f"Confirm sensitive shortcut: {combo_str}",
                    requires_confirmation=True,
                    matched_rule="confirm_hotkey",
                    preview_label=f"Hotkey {combo_str}",
                )

            if keyset == frozenset({"ctrl", "enter"}) or keyset == frozenset({"ctrl", "return"}):
                if in_messaging:
                    return SafetyVerdict(
                        risk=RiskLevel.CONFIRM,
                        reason="Confirm send shortcut (Ctrl+Enter) in messaging/email app",
                        requires_confirmation=True,
                        matched_rule="send_hotkey",
                    )

        # 5. Click / double-click destructive UI element checks
        if command.verb in ("click", "double_click"):
            if target_element is not None:
                name_clean = target_element.name.strip()
                name_folded = fold_confusables(name_clean)
                auto_id_folded = fold_confusables(target_element.automation_id)
                if not _SAFE_BACKOUT_RE.match(name_folded):
                    if _CONFIRM_UI_RE.search(name_folded) or _CONFIRM_UI_RE.search(auto_id_folded):
                        return SafetyVerdict(
                            risk=RiskLevel.CONFIRM,
                            reason=f'Confirm irreversible/sensitive action on "{name_clean}"',
                            requires_confirmation=True,
                            matched_rule="destructive_ui_target",
                            preview_label=f'{command.verb} "{name_clean}"',
                        )
                    # Check if inside a scary dialog ("Delete ...?") clicking OK/Yes/Confirm/Ja/Weiter
                    if target_element.layer == "dialog" and name_folded.lower() in (
                        "ok",
                        "yes",
                        "confirm",
                        "continue",
                        "proceed",
                        "ja",
                        "bestätigen",
                        "weiter",
                    ):
                        dialog_context = fold_confusables(f"{fg_title} {target_element.window_title}")
                        if _CONFIRM_UI_RE.search(dialog_context):
                            return SafetyVerdict(
                                risk=RiskLevel.CONFIRM,
                                reason=f'Confirm "{name_clean}" inside sensitive dialog "{fg_title}"',
                                requires_confirmation=True,
                                matched_rule="destructive_dialog_confirm",
                                preview_label=f'Confirm "{name_clean}" in dialog',
                            )

        # 6. Dry-run mode permits planning safely (executor renders preview instead of sending input)
        if mode == OperationMode.DRY_RUN:
            return SafetyVerdict(
                risk=RiskLevel.SAFE,
                reason="Dry-run preview (no physical input sent)",
                preview_label=f"[DRY-RUN] {command.raw_line}",
            )

        return SafetyVerdict(
            risk=RiskLevel.SAFE,
            reason="Passed safety gate",
            preview_label=command.raw_line,
        )
