"""Completion checks for launch-and-continue tasks and repeated actions."""

from __future__ import annotations

import re
from collections import Counter

from sightline.models import ActionCommand, UISnapshot

FOLLOW_UP = re.compile(
    r"\b(?:and|then|und|dann)\s+(?:then\s+)?(?:make|create|start|build|open|click|type|search|"
    r"write|save|add|select|choose|set|edit|play|find|load|draw|highlight|erstelle|öffne|klicke|suche)\b",
    re.I,
)
LAUNCH = re.compile(r"\b(?:open|launch|start|switch to|öffne|starte)\b", re.I)
STUDIO = re.compile(r"\broblox\s+studio\b", re.I)
NEW_PLACE = re.compile(r"\b(?:make|create|start|build)\b.*\b(?:game|experience|place|project)\b", re.I)


def studio_active(ui: UISnapshot) -> bool:
    if ui.foreground_process:
        return ui.foreground_process.casefold() in {"robloxstudiobeta.exe", "robloxstudio.exe"}
    return bool(STUDIO.search(ui.foreground_window))


def editor_visible(ui: UISnapshot) -> bool:
    if not studio_active(ui):
        return False
    names = {el.name.strip().casefold() for el in ui.elements if not el.is_password}
    return bool(
        re.search(r"\b(?:baseplate|untitled|place\d*|[^ ]+\.rbxlx?)\b", ui.foreground_window, re.I)
        or ("workspace" in names and names.intersection({"explorer", "properties", "terrain"}))
    )


class GoalProgress:
    """Keep action evidence local to one request. Never generate or authorize input."""

    def __init__(self, goal: str) -> None:
        self.studio = bool(STUDIO.search(goal) and NEW_PLACE.search(goal))
        self.launch_chain = bool(LAUNCH.search(goal) and FOLLOW_UP.search(goal))
        self.followed_up = False
        self.last_launch_turn = -1
        self.studio_action = False
        self.attempts: Counter[tuple[str, str, str]] = Counter()

    def repeated(self, cmd: ActionCommand, ui: UISnapshot) -> bool:
        if not cmd.is_mutating or cmd.verb == "scroll":
            return False
        key = (ui.foreground_window, ui.tree_hash, " ".join(cmd.raw_line.casefold().split()))
        self.attempts[key] += 1
        return self.attempts[key] > 2

    def record(self, cmd: ActionCommand, ui: UISnapshot, turn: int) -> None:
        if cmd.verb == "focus":
            self.last_launch_turn = turn
            self.followed_up = False
            return
        if cmd.verb not in {"click", "double_click", "hotkey", "type", "scroll"}:
            return
        if turn > max(0, self.last_launch_turn):
            self.followed_up = True
        if studio_active(ui) and cmd.verb != "scroll":
            self.studio_action = True

    def instruction(self) -> str:
        if self.studio:
            return (
                "Opening Roblox Studio is only the first step. Wait for Studio to load. "
                "Use New and the requested template (Baseplate for a blank project). "
                "Verify the new place is open in the editor. Never publish unless requested. "
                "If sign-in is needed, ask the user. Do not relaunch Studio while loading."
            )
        if self.launch_chain:
            return "Opening the app is only a prerequisite. Complete every remaining step and check the result."
        return ""

    def pending(self, ui: UISnapshot, mutated: bool) -> str:
        if self.studio:
            if not self.studio_action or not editor_visible(ui):
                return "New Studio editor not verified. Check the current screen and continue or ask for help."
        elif self.launch_chain and not self.followed_up:
            return "Only the launch step is complete. Continue the remaining request in the open app."
        if mutated and (self.studio or self.launch_chain):
            return (
                "Check the updated screen before claiming completion. Do not repeat successful actions."
            )
        return ""
