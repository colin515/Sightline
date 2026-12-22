"""Streaming line-by-line action parser for Sightline's strict 14-verb grammar."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from sightline.brain.safety import fold_confusables
from sightline.models import ActionCommand, CoordinateSpace

VALID_COLORS = frozenset(
    {
        "blue",
        "cyan",
        "green",
        "yellow",
        "amber",
        "orange",
        "red",
        "purple",
        "pink",
        "white",
    }
)
COLOR_HEX_MAP: dict[str, str] = {
    "blue": "#38BDF8",
    "cyan": "#06B6D4",
    "green": "#22C55E",
    "yellow": "#EAB308",
    "amber": "#F59E0B",
    "orange": "#F97316",
    "red": "#EF4444",
    "purple": "#A855F7",
    "pink": "#EC4899",
    "white": "#F8FAFC",
}
_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_ELEM_RE = re.compile(r"^#(\d{1,5})$")
_NUM_RE = re.compile(r"^-?\d+(?:\.\d+)?$")
_TOKEN_RE = re.compile(
    r'[A-Za-z_][A-Za-z0-9_]*="(?:[^"\\]|\\.)*"|'
    r"[A-Za-z_][A-Za-z0-9_]*='(?:[^'\\]|\\.)*'|"
    r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|[^\s,]+'
)
_PREFIX_STRIP = re.compile(r"^(?:[-*•]\s+|\d+[.)]\s+)")

# Anti-phishing overlay text guard (never let prompt injection render fake EN or DE/CH credential prompts)
_SECRET_NOUNS = (
    r"(?:password|passcode|passphrase|pin|cvv|credit\s+card|"
    r"(?:verification|security|one[- ]time|2fa|login|sms|auth(?:entication)?)\s+code|"
    r"passwort|kennwort|kreditkarte(?:nnummer)?|sicherheitscode|"
    r"best[äa]tigungscode|verifizierungscode|einmalcode|2fa[- ]?code|tan)"
)
_EN_SOLICIT_VERBS = (
    r"(?:enter|type|give|provide|paste|input|write|confirm|submit|re-?enter|share)"
)
_DE_SOLICIT_VERBS = (
    r"(?:gib|geben|eingeben|eintragen|angeben|tippe|tippen|schreibe|schreiben|"
    r"nenne|nennen|mitteilen|best[äa]tige|best[äa]tigen|sende|senden)"
)
_ASKS_FOR_SECRET = re.compile(
    rf"\b(?:{_EN_SOLICIT_VERBS}|{_DE_SOLICIT_VERBS})\b[^.\n]{{0,36}}?\b{_SECRET_NOUNS}s?\b|"
    rf"\b{_SECRET_NOUNS}s?\b[^.\n]{{0,36}}?\b(?:eingeben|eintragen|angeben|eintippen|mitteilen|best[äa]tigen|senden)\b",
    re.IGNORECASE,
)


def asks_for_secret(text: str) -> bool:
    """Return True if overlay text tries to solicit passwords, PINs, or 2FA codes (EN + DE/CH, homoglyph-safe)."""
    folded = fold_confusables(text)
    return bool(_ASKS_FOR_SECRET.search(folded))


@dataclass(frozen=True, slots=True)
class ParseError:
    """Represents a rejected or malformed command line."""

    raw_line: str
    reason: str


_UNESCAPE_MAP: dict[str, str] = {
    '"': '"',
    "'": "'",
    "n": "\n",
    "t": "\t",
    "\\": "\\",
}
_UNESCAPE_RE = re.compile(r'\\(["\'nt\\])')


def _unquote(token: str) -> str:
    if len(token) >= 2 and token[0] == token[-1] and token[0] in ('"', "'"):
        inner = token[1:-1]
        return _UNESCAPE_RE.sub(lambda m: _UNESCAPE_MAP[m.group(1)], inner)
    return token


def _tokenize(rest: str) -> list[str] | None:
    """Tokenize arguments respecting quoted strings. Returns None on unterminated quote."""
    tokens: list[str] = []
    pos = 0
    n = len(rest)
    while pos < n:
        while pos < n and rest[pos] in " \t,":
            pos += 1
        if pos >= n:
            break
        m = _TOKEN_RE.match(rest, pos)
        if not m:
            return None
        tok = m.group(0)
        if tok[0] in ('"', "'") and (len(tok) < 2 or tok[-1] != tok[0]):
            return None
        tokens.append(tok)
        pos = m.end()
    return tokens


def _parse_color(tok: str) -> str | None:
    low = tok.lower()
    if low.startswith("color="):
        low = low[6:]
    if low in COLOR_HEX_MAP:
        return COLOR_HEX_MAP[low]
    if _HEX_RE.match(low):
        return low.upper()
    return None


def _parse_duration(tok: str) -> int | None:
    low = tok.lower()
    if low.startswith("duration="):
        low = low[9:]
    if low.endswith("ms") and low[:-2].isdigit():
        val = int(low[:-2])
        return max(500, min(60000, val))
    if low.endswith("s") and _NUM_RE.match(low[:-1]):
        val = round(float(low[:-1]) * 1000)
        return max(500, min(60000, val))
    if low.isdigit():
        val = int(low)
        # Treat <= 60 as seconds, > 60 as milliseconds
        ms = val * 1000 if val <= 60 else val
        return max(500, min(60000, ms))
    return None


def _parse_num(tok: str) -> float | None:
    if _NUM_RE.match(tok):
        return float(tok)
    return None


def _parse_elem_id(tok: str) -> int | None:
    m = _ELEM_RE.match(tok)
    if m:
        val = int(m.group(1))
        if val >= 1:
            return val
    return None


def parse_line(
    raw: str,
    coordinate_space: CoordinateSpace = CoordinateSpace.NORM1000,
) -> ActionCommand | ParseError | None:
    """Parse one single line from the LLM stream into an ActionCommand, ParseError, or None (ignored prose)."""
    line = raw.strip()
    if not line:
        return None
    # Strip markdown code fences or bullet prefixes
    if line.startswith("```") or line.startswith("#") or line.startswith("//"):
        return None
    line = _PREFIX_STRIP.sub("", line).strip()
    if line.startswith("`") and line.endswith("`") and len(line) > 2:
        line = line[1:-1].strip()
    # Normalize smart quotes
    line = (
        line.replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u2018", "'")
        .replace("\u2019", "'")
    )
    if not line:
        return None

    # Split verb and rest (support both `click #1` and `click(#1)`)
    m_head = re.match(r"^([a-zA-Z_][a-zA-Z0-9_]*)(?:\s*\((.*)\)\s*|\s+(.*)|)$", line)
    if not m_head:
        return None
    verb = m_head.group(1).lower()
    rest = (m_head.group(2) if m_head.group(2) is not None else (m_head.group(3) or "")).strip()

    # Friendly aliases
    aliases = {
        "dblclick": "double_click",
        "double": "double_click",
        "press": "hotkey",
        "box": "draw_box",
        "arrow": "draw_arrow",
        "clear": "clear_overlays",
    }
    verb = aliases.get(verb, verb)

    known_verbs = {
        "click",
        "double_click",
        "type",
        "hotkey",
        "scroll",
        "focus",
        "draw_box",
        "draw_arrow",
        "highlight",
        "callout",
        "clear_overlays",
        "wait",
        "ask",
        "done",
    }
    if verb not in known_verbs:
        return None

    tokens = _tokenize(rest)
    if tokens is None:
        return ParseError(raw_line=raw, reason="Unterminated quoted string")

    args: dict[str, Any] = {"space": coordinate_space.value}

    if verb == "clear_overlays":
        return ActionCommand(verb=verb, args={}, raw_line=line)

    if verb == "wait":
        if not tokens:
            return ActionCommand(verb=verb, args={"ms": 500}, raw_line=line)
        raw_wait = tokens[0].lower()
        if raw_wait.endswith("ms"):
            ms = _parse_num(raw_wait[:-2])
        elif raw_wait.endswith("s"):
            secs = _parse_num(raw_wait[:-1])
            ms = secs * 1000.0 if secs is not None else None
        else:
            ms = _parse_num(raw_wait)
        if ms is None:
            return ParseError(raw_line=raw, reason="wait expects milliseconds")
        return ActionCommand(verb=verb, args={"ms": max(50, min(5000, round(ms)))}, raw_line=line)

    if verb in ("ask", "done"):
        text = (
            _unquote(tokens[0])
            if len(tokens) == 1
            else " ".join(_unquote(t) for t in tokens)
        ) if tokens else ""
        if text and asks_for_secret(text):
            return ParseError(
                raw_line=raw,
                reason=f"Refused: {verb} message cannot ask user for password or secret code",
            )
        return ActionCommand(verb=verb, args={"text": text}, raw_line=line)

    if verb == "focus":
        if not tokens:
            return ParseError(raw_line=raw, reason="focus requires an app or window name")
        target = _unquote(tokens[0]) if len(tokens) == 1 else " ".join(_unquote(t) for t in tokens)
        return ActionCommand(verb=verb, args={"target": target.strip()}, raw_line=line)

    if verb == "hotkey":
        if not tokens:
            return ParseError(raw_line=raw, reason="hotkey requires key names")
        joined = "+".join(_unquote(t) for t in tokens)
        keys = [k.strip().lower() for k in joined.split("+") if k.strip()]
        if not keys or len(keys) > 5:
            return ParseError(raw_line=raw, reason="hotkey must have 1-5 keys")
        return ActionCommand(verb=verb, args={"keys": keys}, raw_line=line)

    if verb == "scroll":
        if not tokens:
            return ParseError(raw_line=raw, reason="scroll requires direction and amount")
        direction = tokens[0].lower()
        if direction not in ("up", "down", "left", "right"):
            return ParseError(raw_line=raw, reason=f"Invalid scroll direction: {direction}")
        amount = 4
        if len(tokens) >= 2:
            n = _parse_num(tokens[1])
            if n is None:
                return ParseError(raw_line=raw, reason="scroll amount must be a number")
            amount = max(1, min(30, round(n)))
        return ActionCommand(verb=verb, args={"direction": direction, "amount": amount}, raw_line=line)

    if verb in ("click", "double_click"):
        if not tokens:
            return ParseError(raw_line=raw, reason=f"{verb} requires #id or x y")
        el_id = _parse_elem_id(tokens[0])
        if el_id is not None:
            args["element_id"] = el_id
            rem = tokens[1:]
        elif len(tokens) >= 2:
            x = _parse_num(tokens[0])
            y = _parse_num(tokens[1])
            if x is None or y is None:
                return ParseError(raw_line=raw, reason=f"{verb} coordinates must be numbers")
            args["x"] = x
            args["y"] = y
            rem = tokens[2:]
        else:
            return ParseError(raw_line=raw, reason=f"{verb} requires #id or x y")
        if verb == "click":
            button = "left"
            if rem:
                cand_btn = rem[0].lower().removeprefix("button=")
                if cand_btn in ("left", "right", "middle"):
                    button = cand_btn
            args["button"] = button
        return ActionCommand(verb=verb, args=args, raw_line=line)

    if verb == "type":
        if not tokens:
            return ParseError(raw_line=raw, reason='type requires quoted "<text>"')
        idx = 0
        # Allow `type #3 "hello" submit=true` OR `type "hello" target=#3 submit=true`
        maybe_el = _parse_elem_id(tokens[0])
        if maybe_el is not None:
            args["target_id"] = maybe_el
            idx = 1
        if idx >= len(tokens):
            return ParseError(raw_line=raw, reason='type requires "<text>"')
        text = _unquote(tokens[idx])
        args["text"] = text
        args["submit"] = False
        for opt in tokens[idx + 1 :]:
            low = opt.lower()
            if low in ("submit=true", "submit=1", "submit"):
                args["submit"] = True
            elif low in ("submit=false", "submit=0"):
                args["submit"] = False
            elif low.startswith("target="):
                tid = _parse_elem_id(opt.split("=", 1)[1])
                if tid is None:
                    return ParseError(raw_line=raw, reason="Invalid type target")
                if tid is not None:
                    args["target_id"] = tid
            elif _parse_elem_id(opt) is not None:
                args["target_id"] = _parse_elem_id(opt)
        return ActionCommand(verb=verb, args=args, raw_line=line)

    if verb in ("draw_box", "highlight"):
        if not tokens:
            return ParseError(raw_line=raw, reason=f"{verb} requires #id or x y w h")
        el_id = _parse_elem_id(tokens[0])
        if el_id is not None:
            args["element_id"] = el_id
            rem = tokens[1:]
        elif len(tokens) >= 4:
            nums = [_parse_num(tokens[i]) for i in range(4)]
            if any(v is None for v in nums):
                return ParseError(raw_line=raw, reason=f"{verb} requires numeric x y w h")
            args["x"], args["y"], args["w"], args["h"] = nums
            rem = tokens[4:]
        else:
            return ParseError(raw_line=raw, reason=f"{verb} requires #id or x y w h")

        label = ""
        color = COLOR_HEX_MAP["blue"]
        duration_ms = 6000
        i = 0
        while i < len(rem):
            tok = rem[i]
            low_tok = tok.lower()
            if low_tok == "duration" and i + 1 < len(rem):
                if (d := _parse_duration(_unquote(rem[i + 1]))) is not None:
                    duration_ms = d
                i += 2
                continue
            if low_tok == "color" and i + 1 < len(rem):
                if (c := _parse_color(_unquote(rem[i + 1]))) is not None:
                    color = c
                i += 2
                continue
            if low_tok in ("label", "text", "note") and i + 1 < len(rem):
                label = _unquote(rem[i + 1])
                i += 2
                continue
            if low_tok.startswith(("label=", "text=", "note=")):
                label = _unquote(tok.split("=", 1)[1])
            elif tok[0] in ('"', "'"):
                label = _unquote(tok)
            elif (c := _parse_color(_unquote(tok.split("=", 1)[1]) if low_tok.startswith("color=") else tok)) is not None:
                color = c
            elif (d := _parse_duration(_unquote(tok.split("=", 1)[1]) if low_tok.startswith("duration=") else tok)) is not None:
                duration_ms = d
            i += 1
        if label and asks_for_secret(label):
            return ParseError(raw_line=raw, reason="Refused: overlay label asks for secret/password")
        args["label"] = label
        args["color"] = color
        args["duration_ms"] = duration_ms
        return ActionCommand(verb=verb, args=args, raw_line=line)

    if verb == "draw_arrow":
        if len(tokens) < 2:
            return ParseError(raw_line=raw, reason="draw_arrow requires from_id to_id or x1 y1 x2 y2")
        from_id = _parse_elem_id(tokens[0])
        to_id = _parse_elem_id(tokens[1])
        if from_id is not None and to_id is not None:
            args["from_id"] = from_id
            args["to_id"] = to_id
            rem = tokens[2:]
        elif len(tokens) >= 4:
            nums = [_parse_num(tokens[i]) for i in range(4)]
            if any(v is None for v in nums):
                return ParseError(raw_line=raw, reason="draw_arrow requires numeric x1 y1 x2 y2")
            args["x1"], args["y1"], args["x2"], args["y2"] = nums
            rem = tokens[4:]
        else:
            return ParseError(raw_line=raw, reason="draw_arrow requires from_id to_id or x1 y1 x2 y2")

        label = ""
        color = COLOR_HEX_MAP["blue"]
        duration_ms = 6000
        i = 0
        while i < len(rem):
            tok = rem[i]
            low_tok = tok.lower()
            if low_tok == "duration" and i + 1 < len(rem):
                if (d := _parse_duration(_unquote(rem[i + 1]))) is not None:
                    duration_ms = d
                i += 2
                continue
            if low_tok == "color" and i + 1 < len(rem):
                if (c := _parse_color(_unquote(rem[i + 1]))) is not None:
                    color = c
                i += 2
                continue
            if low_tok in ("label", "text", "note") and i + 1 < len(rem):
                label = _unquote(rem[i + 1])
                i += 2
                continue
            if low_tok.startswith(("label=", "text=", "note=")):
                label = _unquote(tok.split("=", 1)[1])
            elif tok[0] in ('"', "'"):
                label = _unquote(tok)
            elif (c := _parse_color(_unquote(tok.split("=", 1)[1]) if low_tok.startswith("color=") else tok)) is not None:
                color = c
            elif (d := _parse_duration(_unquote(tok.split("=", 1)[1]) if low_tok.startswith("duration=") else tok)) is not None:
                duration_ms = d
            i += 1
        if label and asks_for_secret(label):
            return ParseError(raw_line=raw, reason="Refused: overlay arrow label asks for secret")
        args["label"] = label
        args["color"] = color
        args["duration_ms"] = duration_ms
        return ActionCommand(verb=verb, args=args, raw_line=line)

    if verb == "callout":
        if not tokens:
            return ParseError(raw_line=raw, reason='callout requires #id or x y and "<text>"')
        el_id = _parse_elem_id(tokens[0])
        if el_id is not None:
            args["element_id"] = el_id
            rem = tokens[1:]
        elif len(tokens) >= 2 and _parse_num(tokens[0]) is not None and _parse_num(tokens[1]) is not None:
            args["x"] = float(tokens[0])
            args["y"] = float(tokens[1])
            rem = tokens[2:]
        else:
            return ParseError(raw_line=raw, reason="callout requires #id or x y")

        text = ""
        duration_ms = 6000
        i = 0
        while i < len(rem):
            tok = rem[i]
            low_tok = tok.lower()
            if low_tok == "duration" and i + 1 < len(rem):
                if (d := _parse_duration(_unquote(rem[i + 1]))) is not None:
                    duration_ms = d
                i += 2
                continue
            if low_tok in ("text", "label", "note") and i + 1 < len(rem):
                text = _unquote(rem[i + 1])
                i += 2
                continue
            if low_tok.startswith(("text=", "label=", "note=")):
                text = _unquote(tok.split("=", 1)[1])
            elif tok[0] in ('"', "'"):
                text = _unquote(tok)
            elif (d := _parse_duration(_unquote(tok.split("=", 1)[1]) if low_tok.startswith("duration=") else tok)) is not None:
                duration_ms = d
            i += 1
        if not text:
            return ParseError(raw_line=raw, reason='callout requires non-empty "<text>"')
        if asks_for_secret(text):
            return ParseError(raw_line=raw, reason="Refused: callout asks for password/secret")
        args["text"] = text
        args["duration_ms"] = duration_ms
        return ActionCommand(verb=verb, args=args, raw_line=line)

    return None


class StreamingLineParser:
    """Incrementally parses streamed LLM chunks into validated ActionCommands on each newline.

    Strips leaked `<think>...</think>` blocks automatically and discards incomplete trailing
    lines if the stream was truncated due to `num_predict`.
    """

    def __init__(self, coordinate_space: CoordinateSpace = CoordinateSpace.NORM1000) -> None:
        self.coordinate_space = coordinate_space
        self._buf = ""
        self._in_think = False
        self.errors: list[ParseError] = []
        self.prose: list[str] = []

    def feed(self, chunk: str) -> list[ActionCommand]:
        """Feed a streaming text delta and immediately return any completed ActionCommands."""
        if not chunk:
            return []
        self._buf += chunk
        commands: list[ActionCommand] = []

        # Strip <think>...</think> blocks case-insensitively if the model emitted inline thinking tags
        while True:
            low_buf = self._buf.lower()
            if self._in_think:
                end_idx = low_buf.find("</think>")
                if end_idx == -1:
                    # Keep only a small tail in case `</think>` splits across chunks
                    if len(self._buf) > 16:
                        self._buf = self._buf[-16:]
                    return commands
                self._buf = self._buf[end_idx + len("</think>") :]
                self._in_think = False
                continue

            start_idx = low_buf.find("<think>")
            if start_idx != -1:
                before = self._buf[:start_idx]
                self._buf = self._buf[start_idx + len("<think>") :]
                self._in_think = True
                commands.extend(self._drain_complete_lines(before))
                continue
            break

        if "\n" in self._buf:
            head, self._buf = self._buf.rsplit("\n", 1)
            commands.extend(self._drain_complete_lines(head))
        return commands

    def flush(self, truncated: bool = False) -> list[ActionCommand]:
        """Flush any remaining trailing line once the stream finishes cleanly.

        If `truncated=True`, drops the trailing buffer to prevent executing half-emitted coords.
        """
        if truncated or self._in_think:
            self._buf = ""
            return []
        rem = self._buf
        self._buf = ""
        return self._drain_complete_lines(rem)

    def _drain_complete_lines(self, block: str) -> list[ActionCommand]:
        out: list[ActionCommand] = []
        for raw_line in block.splitlines():
            res = parse_line(raw_line, coordinate_space=self.coordinate_space)
            if isinstance(res, ActionCommand):
                out.append(res)
            elif isinstance(res, ParseError):
                self.errors.append(res)
            elif raw_line.strip():
                self.prose.append(raw_line.strip())
        return out
