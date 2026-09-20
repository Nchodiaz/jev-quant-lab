from __future__ import annotations

from dataclasses import dataclass


@dataclass
class TradeResult:
    entry: float
    exit: float
    pnl_per_share: float
    reason: str


def resolve_same_bar_long(entry: float, stop: float, target: float, low: float, high: float, policy: str = "worst_case") -> TradeResult | None:
    hit_stop = low <= stop
    hit_target = high >= target
    if hit_stop and hit_target:
        if policy in ("worst_case", "stop_first"):
            return TradeResult(entry, stop, stop - entry, "stop_same_bar")
        if policy == "target_first":
            return TradeResult(entry, target, target - entry, "target_same_bar")
        return None
    if hit_stop:
        return TradeResult(entry, stop, stop - entry, "stop")
    if hit_target:
        return TradeResult(entry, target, target - entry, "target")
    return None


def assert_signal_after_eligibility(signal_ts, eligibility_ts) -> None:
    """Hard anti-lookahead guard for event-driven runner universes."""
    if signal_ts < eligibility_ts:
        raise PermissionError(
            f"Signal timestamp {signal_ts!s} is before runner eligibility {eligibility_ts!s}"
        )
