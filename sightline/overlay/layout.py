"""Smart collision-avoidance layout solver for overlay callouts and badges."""

from __future__ import annotations

from sightline.models import Rect


def clamp_rect_to_bounds(rect: Rect, bounds: Rect, margin: int = 12) -> Rect:
    """Clamp a rectangle so it stays completely within `bounds` with `margin` padding."""
    eff_mx = min(max(0, margin), max(0, (bounds.width - 1) // 2))
    eff_my = min(max(0, margin), max(0, (bounds.height - 1) // 2))
    max_w = max(1, bounds.width - 2 * eff_mx)
    max_h = max(1, bounds.height - 2 * eff_my)
    w = max(1, min(rect.width, max_w))
    h = max(1, min(rect.height, max_h))
    min_x = bounds.x + eff_mx
    min_y = bounds.y + eff_my
    max_x = bounds.right - eff_mx - w
    max_y = bounds.bottom - eff_my - h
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

    Evaluates 8 cardinal/diagonal placements around the target rect (or anchor point) plus
    stacked offsets in all four directions for dense Guide-mode panels, choosing the closest
    zero-overlap placement (or minimal-overlap placement if the screen is completely packed).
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

    if target_rect and anchor_y == ref.y and anchor_x == ref.right:
        # Keep notes above wide fields clear of adjacent actions.
        candidates.append(Rect(ref.right - card_width, ref.y - gap - card_height, card_width, card_height))

    # Add symmetric stacked offsets in all four directions for dense Guide-mode panels
    for mult in (1, 2, 3):
        shift = (card_height + 10) * mult
        candidates.append(Rect(ref.right + gap, ref.y + shift, card_width, card_height))
        candidates.append(Rect(ref.right + gap, ref.y - shift, card_width, card_height))
        candidates.append(
            Rect(ref.center_x - card_width // 2, ref.bottom + gap + shift, card_width, card_height)
        )
        candidates.append(
            Rect(
                ref.center_x - card_width // 2,
                ref.y - card_height - gap - shift,
                card_width,
                card_height,
            )
        )
        candidates.append(Rect(ref.x - card_width - gap, ref.y + shift, card_width, card_height))
        candidates.append(Rect(ref.x - card_width - gap, ref.y - shift, card_width, card_height))

    avoid_rects = list(occupied)
    if target_rect is not None:
        avoid_rects.append(target_rect.expanded(4))

    best_rect = clamp_rect_to_bounds(candidates[0], screen_bounds, margin=margin)
    best_key: tuple[int, int, int] = (1, 10**12, 10**12)

    for cand in candidates:
        clamped = clamp_rect_to_bounds(cand, screen_bounds, margin=margin)
        overlap = sum(_overlap_area(clamped, occ) for occ in avoid_rects)
        dist_penalty = abs(clamped.center_x - anchor_x) + abs(clamped.center_y - anchor_y)
        # Strictly prefer zero-overlap placements, then minimize overlap area, then distance to anchor.
        key = (1 if overlap > 0 else 0, overlap, dist_penalty)
        if key < best_key:
            best_key = key
            best_rect = clamped

    if best_key[0]:
        # A free rectangle can slide up/left until it meets an obstacle or the edge.
        xs = {screen_bounds.x + margin, *(r.right + 1 for r in avoid_rects)}
        ys = {screen_bounds.y + margin, *(r.bottom + 1 for r in avoid_rects)}
        for x in sorted(xs):
            for y in sorted(ys):
                trial = Rect(x, y, card_width, card_height)
                if (
                    trial.right > screen_bounds.right - margin
                    or trial.bottom > screen_bounds.bottom - margin
                ):
                    continue
                if x < screen_bounds.x + margin or y < screen_bounds.y + margin:
                    continue
                dist = abs(trial.center_x - anchor_x) + abs(trial.center_y - anchor_y)
                if (0, 0, dist) < best_key and not any(trial.intersects(r) for r in avoid_rects):
                    best_key, best_rect = (0, 0, dist), trial
    return best_rect
