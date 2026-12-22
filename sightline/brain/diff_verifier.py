"""Post-action DiffVerifier combining UIA tree hash, target-crop diff, global frame diff, and oscillation breaking."""

from __future__ import annotations

from dataclasses import dataclass

from sightline.brain.capture import CoordinateMapper, compute_diff_score, compute_local_crop_diff
from sightline.config import CaptureConfig
from sightline.models import (
    ActionCommand,
    ScreenFrame,
    UIElement,
    UISnapshot,
    VerificationResult,
)


@dataclass(frozen=True, slots=True)
class ActionFingerprint:
    """Spatial & semantic fingerprint of an executed mutating action for loop breaking."""

    verb: str
    target_x: int | None
    target_y: int | None
    element_id: int | None
    detail: str
    uia_hash_before: str


class SpatialRepeatDetector:
    """Detects both exact repeats and spatial click oscillations (e.g., clicking within 16 px of a no-op)."""

    def __init__(self, spatial_radius_px: int = 16, max_repeats: int = 2) -> None:
        self.spatial_radius_px = spatial_radius_px
        self.max_repeats = max_repeats
        self._history: list[ActionFingerprint] = []

    def reset(self) -> None:
        self._history.clear()

    def record_and_check(self, fp: ActionFingerprint) -> tuple[bool, str]:
        """Record an action fingerprint and return (is_looping, diagnostic_message)."""
        matches = 0
        for prev in self._history[-6:]:
            if prev.verb != fp.verb or prev.uia_hash_before != fp.uia_hash_before:
                continue
            if (fp.element_id is not None and prev.element_id == fp.element_id) or (
                fp.target_x is not None
                and fp.target_y is not None
                and prev.target_x is not None
                and prev.target_y is not None
                and abs(fp.target_x - prev.target_x) <= self.spatial_radius_px
                and abs(fp.target_y - prev.target_y) <= self.spatial_radius_px
            ) or (fp.detail and prev.detail == fp.detail):
                matches += 1

        self._history.append(fp)
        if matches >= self.max_repeats:
            return (
                True,
                f"Detected repeated ineffective '{fp.verb}' on unchanged UI state "
                f"(attempt #{matches + 1}); changing strategy.",
            )
        return (False, "")


def _resolve_target_after(
    uia_after: UISnapshot,
    target_element_before: UIElement | None,
    target_id: int | None,
) -> UIElement | None:
    """Find the post-action UIElement corresponding to the pre-action typing target.

    Immune to mid-turn focus-first UIA renumbering (e.g., clicking `#2` Search
    renumbers it to `#1` in ``uia_after`` while another element moves into `#2`).
    """
    if target_element_before is not None:
        if target_element_before.runtime_id:
            for el in uia_after.elements:
                if el.runtime_id == target_element_before.runtime_id and (
                    not target_element_before.window_handle
                    or not el.window_handle
                    or el.window_handle == target_element_before.window_handle
                ):
                    return el
        for el in uia_after.elements:
            if (
                el.role == target_element_before.role
                and el.name == target_element_before.name
                and el.rect == target_element_before.rect
            ):
                return el
    if target_id is not None:
        by_id = uia_after.by_id(int(target_id))
        if by_id is not None:
            return by_id
    if uia_after.focused_element_id is not None:
        return uia_after.by_id(uia_after.focused_element_id)
    return None


class DiffVerifier:
    """Verifies whether every mutating action produced a real UI/visual effect.

    Solves Freefall's top failure modes:
    - Missed clicks (no UIA or crop change -> injects corrective guidance + triggers think=True).
    - Missed double-clicks (item selected instead of opened -> suggests retry double_click or Enter).
    - Unsubmitted text fields (detects text appeared in field without page/dialog transition).
    - Focus loss during typing (detects target input value did not receive typed text).
    """

    def __init__(self, config: CaptureConfig | None = None) -> None:
        self.config = config or CaptureConfig()
        self.repeat_detector = SpatialRepeatDetector()

    def reset(self) -> None:
        self.repeat_detector.reset()

    def verify(
        self,
        command: ActionCommand,
        frame_before: ScreenFrame,
        frame_after: ScreenFrame,
        uia_before: UISnapshot,
        uia_after: UISnapshot,
        target_point_physical: tuple[int, int] | None = None,
        target_element_before: UIElement | None = None,
    ) -> VerificationResult:
        """Compare pre- and post-action UIA state and screenshots to verify action efficacy."""
        if not command.is_mutating:
            return VerificationResult(verified=True, reason="Non-mutating command")

        uia_changed = (
            uia_before.tree_hash != uia_after.tree_hash
            or uia_before.foreground_window != uia_after.foreground_window
            or uia_before.focused_element_id != uia_after.focused_element_id
        )
        global_diff = compute_diff_score(frame_before.thumbnail_gray, frame_after.thumbnail_gray)

        local_diff = 0.0
        if target_point_physical is not None:
            mapper = CoordinateMapper(
                frame_before.monitor, frame_before.model_width, frame_before.model_height
            )
            mx, my = mapper.physical_to_model_px(target_point_physical[0], target_point_physical[1])
            local_diff = compute_local_crop_diff(
                frame_before.jpeg_bytes,
                frame_after.jpeg_bytes,
                mx,
                my,
                radius=self.config.local_crop_radius,
            )

        # Record for spatial repeat detection
        fp = ActionFingerprint(
            verb=command.verb,
            target_x=target_point_physical[0] if target_point_physical else None,
            target_y=target_point_physical[1] if target_point_physical else None,
            element_id=command.args.get("element_id") or command.args.get("target_id"),
            detail=command.raw_line,
            uia_hash_before=uia_before.tree_hash,
        )
        is_looping, loop_msg = self.repeat_detector.record_and_check(fp)

        visual_changed = (
            global_diff >= self.config.diff_threshold
            or local_diff >= self.config.local_diff_threshold
        )

        # 1. Special verification for `type`
        if command.verb == "type":
            typed_text = str(command.args.get("text", ""))
            submitted = bool(command.args.get("submit", False))
            target_id = command.args.get("target_id")

            # Check if typed text actually appeared in the target or focused input element
            matched_el_after = _resolve_target_after(
                uia_after,
                target_element_before,
                int(target_id) if target_id is not None else None,
            )

            text_in_field = bool(
                matched_el_after
                and typed_text
                and (
                    matched_el_after.is_password
                    or typed_text.lower() in matched_el_after.value.lower()
                )
            )

            if not uia_changed and not visual_changed and not text_in_field:
                return VerificationResult(
                    verified=False,
                    reason="Typing did not change any field or pixels (focus likely missed).",
                    uia_changed=False,
                    local_diff_score=local_diff,
                    global_diff_score=global_diff,
                    suggested_recovery=(
                        "The typed text did not appear in the input box. Click the exact input "
                        "element #id first, then use `type \"...\" submit=true target=#id`."
                    ),
                    escalate_thinking=True,
                )

            if (
                not submitted
                and matched_el_after is not None
                and matched_el_after.role in ("search", "edit", "textfield", "combobox")
                and text_in_field
                and any(
                    k in matched_el_after.name.lower()
                    for k in ("search", "url", "address", "query", "find", "suche", "suchen", "adresse")
                )
            ):
                return VerificationResult(
                    verified=True,
                    reason="Text entered into search/address field without submit=true.",
                    uia_changed=uia_changed,
                    local_diff_score=local_diff,
                    global_diff_score=global_diff,
                    suggested_recovery=(
                        f'Text "{typed_text}" is inside "{matched_el_after.name}" but was not '
                        "submitted yet. Emit `hotkey enter` or click the Submit/Search button next."
                    ),
                    escalate_thinking=False,
                )

            return VerificationResult(
                verified=True,
                reason="Typed text verified",
                uia_changed=uia_changed,
                local_diff_score=local_diff,
                global_diff_score=global_diff,
            )

        # 2. Special verification for `double_click`
        if command.verb == "double_click":
            if not uia_changed and not visual_changed:
                return VerificationResult(
                    verified=False,
                    reason="Double-click produced no UI or visual change.",
                    uia_changed=False,
                    local_diff_score=local_diff,
                    global_diff_score=global_diff,
                    suggested_recovery=(
                        "The double-click did not open the item. Try `double_click #id` directly "
                        "on the refreshed element or `click #id` followed by `hotkey enter`."
                    ),
                    escalate_thinking=True,
                )
            # If only tiny local highlight changed (selected item instead of opening window/view)
            if not uia_changed and global_diff < self.config.diff_threshold and local_diff < 8.0:
                return VerificationResult(
                    verified=False,
                    reason="Double-click may have only selected the item instead of opening it.",
                    uia_changed=False,
                    local_diff_score=local_diff,
                    global_diff_score=global_diff,
                    suggested_recovery=(
                        "The item appears selected but did not open. Press `hotkey enter` or "
                        "retry `double_click` on its exact #id."
                    ),
                    escalate_thinking=True,
                )

        # 3. General verification for `click`, `hotkey`, `scroll`, `focus`
        if not uia_changed and not visual_changed:
            hint = (
                loop_msg
                if is_looping
                else (
                    f"Action `{command.raw_line}` produced no detectable UI or visual change "
                    f"(global_diff={global_diff:.2f}, local_diff={local_diff:.2f}). "
                    "Re-check the refreshed #id element list or use an alternative shortcut/target."
                )
            )
            return VerificationResult(
                verified=False,
                reason=f"No-op detected after `{command.verb}`",
                uia_changed=False,
                local_diff_score=local_diff,
                global_diff_score=global_diff,
                suggested_recovery=hint,
                escalate_thinking=True,
            )

        if is_looping:
            return VerificationResult(
                verified=False,
                reason=loop_msg,
                uia_changed=uia_changed,
                local_diff_score=local_diff,
                global_diff_score=global_diff,
                suggested_recovery=f"{loop_msg} Choose a different element or hotkey.",
                escalate_thinking=True,
            )

        return VerificationResult(
            verified=True,
            reason="Action effect verified",
            uia_changed=uia_changed,
            local_diff_score=local_diff,
            global_diff_score=global_diff,
        )
