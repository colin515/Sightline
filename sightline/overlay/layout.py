"""Smart collision-avoidance layout solver for overlay callouts and badges."""

from __future__ import annotations

from sightline.models import Rect


def clamp_rect_to_bounds(rect: Rect, bounds: Rect, margin: int = 12) -> Rect:
    """Clamp a rectangle so it stays completely within `bounds` with `margin` padding."""
    max_w = max(1, bounds.width - 2 * margin)
    max_h = max(1, bounds.height - 2 * margin)
    w = min(rect.width, max_w)
    h = min(rect.height, max_h)
    min_x = bounds.x + margin
    min_y = bounds.y + margin
    max_x = bounds.right - margin - w
    max_y = bounds.bottom - margin - h
    x = max(min_x, min(max_x, rect.x))
    y = max(min_y, min(max_y, rect.y))
    return Rect(x=x, y=y, width=w, height=h)


def _overlap_area(a: Rect, b: Rect) -> int:
    ix1 = max(a.x, b.x)
    iy1 = max(a.y, b.y)
    ix2 = min(a.right, b.right)
    iy2 = min(a.bottom, b.bottom)
    if ix2 <= ix1 or iy2 <= iy1:
        return 0
    return (ix2 - ix1) * (iy2 - iy1)


def place_callout_rect(
    anchor_x: int,
    anchor_y: int,
    card_width: int,
    card_height: int,
    screen_bounds: Rect,
    occupied: list[Rect],
    target_rect: Rect | None = None,
    gap: int = 14,
    margin: int = 14,
) -> Rect:
    """Place a floating callout card near `(anchor_x, anchor_y)` without overlapping targets or other cards.

    Tries 8 cardinal/diagonal placements around the target rect (or anchor point), then shifts
    iteratively if dense Guide-mode annotations crowd an area.
    """
    ref = target_rect or Rect(anchor_x - 6, anchor_y - 6, 12, 12)

    candidates: list[Rect] = [
        # Right of target
        Rect(ref.right + gap, ref.center_y - card_height // 2, card_width, card_height),
        # Above target
        Rect(ref.center_x - card_width // 2, ref.y - card_height - gap, card_width, card_height),
        # Below target
        Rect(ref.center_x - card_width // 2, ref.bottom + gap, card_width, card_height),
        # Left of target
        Rect(ref.x - card_width - gap, ref.center_y - card_height // 2, card_width, card_height),
        # Top-right
        Rect(ref.right + gap, ref.y - card_height - gap // 2, card_width, card_height),
        # Bottom-right
        Rect(ref.right + gap, ref.bottom + gap // 2, card_width, card_height),
        # Top-left
        Rect(ref.x - card_width - gap, ref.y - card_height - gap // 2, card_width, card_height),
        # Bottom-left
        Rect(ref.x - card_width - gap, ref.bottom + gap // 2, card_width, card_height),
    ]

    # Add extra stacked offsets below/above/right for dense panels
    for mult in (1, 2, 3):
        shift = (card_height + 10) * mult
        candidates.append(Rect(ref.right + gap, ref.y + shift, card_width, card_height))
        candidates.append(Rect(ref.right + gap, ref.y - shift, card_width, card_height))
        candidates.append(Rect(ref.center_x - card_width // 2, ref.bottom + gap + shift, card_width, card_height))
        candidates.append(Rect(ref.x - card_width - gap, ref.y + shift, card_width, card_height))

    avoid_rects = list(occupied)
    if target_rect is not None:
        avoid_rects.append(target_rect.expanded(4))

    best_rect = clamp_rect_to_bounds(candidates[0], screen_bounds, margin=margin)
    best_cost = float("inf")

    for cand in candidates:
        clamped = clamp_rect_to_bounds(cand, screen_bounds, margin=margin)
        overlap = sum(_overlap_area(clamped, occ) for occ in avoid_rects)
        dist_penalty = abs(clamped.center_x - anchor_x) + abs(clamped.center_y - anchor_y)
        cost = overlap * 1000.0 + dist_penalty
        if overlap == 0 and cost < best_cost:
            return clamped
        if cost < best_cost:
            best_cost = cost
            best_rect = clamped

    return best_rect
