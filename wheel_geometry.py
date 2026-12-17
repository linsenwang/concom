"""Pure wheel layout and hit testing, shared by the editor and runtime."""

from __future__ import annotations

import math
from collections.abc import Sequence
from functools import lru_cache


def wheel_spans(weights: Sequence[float] | None, count: int) -> list[float]:
    """Angle in degrees for every petal; weights are relative shares.

    Missing, malformed or all-zero weights fall back to an even split, so a
    wheel still works when only some petals carry a custom share.  A share of
    exactly 0 leaves a petal unreachable, which is how you retire a petal.
    """
    if count <= 0:
        return []

    raw: list[float] = []
    for index in range(count):
        try:
            value = float(weights[index])  # type: ignore[index]
        except (TypeError, ValueError, IndexError):
            value = 1.0
        raw.append(value if 0.0 <= value < float("inf") else 1.0)

    total = sum(raw)
    if total <= 0.0:
        raw = [1.0] * count
        total = float(count)
    if all(value == raw[0] for value in raw):
        # Even split: divide exactly like an unweighted wheel does, so a wheel
        # whose shares are all default keeps the old geometry to the last bit.
        return [360.0 / count] * count
    return [value / total * 360.0 for value in raw]


def _petal_starts(spans: Sequence[float]) -> list[float]:
    """Start angle of every petal, in degrees clockwise from the top.

    Petal 0 is centred on top and the rest follow in order, which keeps the
    layout identical to an evenly divided wheel when all shares are equal.
    """
    # fsum keeps every edge exactly rounded instead of drifting by an ulp as
    # the spans are added up one at a time.
    return [-spans[0] / 2.0 + math.fsum(spans[:index]) for index in range(len(spans))]


@lru_cache(maxsize=64)
def wheel_layout(count: int, weights: tuple) -> tuple[tuple[float, float], ...]:
    spans = wheel_spans(weights, count)
    return tuple((start, start + span) for start, span in zip(_petal_starts(spans), spans))


def wedge_angles(
    index: int, count: int, weights: Sequence[float] | None = None
) -> tuple[float, float]:
    """Return the (start, end) of a wedge, in degrees clockwise from the top."""
    if count <= 0:
        return 0.0, 0.0
    return wheel_layout(count, tuple(weights or ()))[index % count]


def direction_to_index(
    dx: float,
    dy: float,
    count: int,
    deadzone: float,
    weights: Sequence[float] | None = None,
) -> int:
    """Map a stick vector (x right, y up) to a wedge index, -1 when centred."""
    if count <= 0:
        return -1
    if (dx == 0 and dy == 0) or math.hypot(dx, dy) < deadzone:
        return -1
    angle = math.degrees(math.atan2(dx, dy)) % 360.0  # 0 = up, clockwise
    for index, (start, end) in enumerate(wheel_layout(count, tuple(weights or ()))):
        if end > start and (angle - start) % 360.0 < end - start:
            return index
    return -1
