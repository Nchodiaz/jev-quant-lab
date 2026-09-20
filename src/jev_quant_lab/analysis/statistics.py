from __future__ import annotations

from math import ceil, floor
from statistics import mean, median


def distribution_summary(values: list[float]) -> dict:
    ordered = sorted(values)
    return {
        "n": len(values),
        "mean": mean(values) if values else None,
        "median": median(values) if values else None,
        "min": ordered[0] if ordered else None,
        "p10": percentile(ordered, 10),
        "p25": percentile(ordered, 25),
        "p75": percentile(ordered, 75),
        "p90": percentile(ordered, 90),
        "max": ordered[-1] if ordered else None,
    }


def percentile(ordered: list[float], percentile_value: float) -> float | None:
    if not ordered:
        return None
    position = (len(ordered) - 1) * percentile_value / 100.0
    lower = floor(position)
    upper = ceil(position)
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] * (1.0 - weight) + ordered[upper] * weight
