from __future__ import annotations

from datetime import time
from typing import Literal

from jev_quant_lab.analysis.statistics import distribution_summary
from jev_quant_lab.data.models import MinuteBar
from jev_quant_lab.data.pit_store import EASTERN, InMemoryPITStore
from jev_quant_lab.domain.universe import UniverseEvent


def _pct(end: float, start: float) -> float:
    return 100.0 * (end / start - 1.0)


def _phase(bar: MinuteBar) -> str:
    at = bar.window_start_utc.astimezone(EASTERN).time()
    if at < time(9, 30):
        return "PH"
    if at < time(16, 0):
        return "MH"
    return "AH"


def _path_label(*, new_hod: bool, close_above_anchor: bool) -> str:
    if new_hod and close_above_anchor:
        return "continuation_hold"
    if new_hod:
        return "spike_and_fade"
    if close_above_anchor:
        return "hold_without_new_hod"
    return "failed_follow_through"


def _first_session_vwap_loss(
    before: list[MinuteBar], after: list[MinuteBar]
) -> MinuteBar | None:
    cumulative_volume = sum(bar.volume for bar in before)
    cumulative_dollar_volume = sum(
        ((bar.high + bar.low + bar.close) / 3.0) * bar.volume for bar in before
    )
    for bar in after:
        cumulative_volume += bar.volume
        cumulative_dollar_volume += (
            (bar.high + bar.low + bar.close) / 3.0
        ) * bar.volume
        if cumulative_volume and bar.close < cumulative_dollar_volume / cumulative_volume:
            return bar
    return None


class CohortAnalyzer:
    def __init__(self, store: InMemoryPITStore):
        self.store = store

    def gapper_stats(
        self, events: list[UniverseEvent], *, require_complete_sessions: bool = True
    ) -> dict:
        cases = []
        for event in events:
            if event.universe_kind != "gapper_events":
                raise ValueError("gapper_stats accepts only gapper_events")
            bars = self.store.all_bars(event.ticker, event.trade_date)
            premarket = [
                bar
                for bar in bars
                if time(4, 0)
                <= bar.window_start_utc.astimezone(EASTERN).time()
                < time(9, 30)
            ]
            rth = [
                bar
                for bar in bars
                if time(9, 30)
                <= bar.window_start_utc.astimezone(EASTERN).time()
                < time(16, 0)
            ]
            session = [
                bar
                for bar in bars
                if time(4, 0)
                <= bar.window_start_utc.astimezone(EASTERN).time()
                < time(20, 0)
            ]
            if not rth or not session:
                continue
            if require_complete_sessions and rth[-1].window_end_utc.astimezone(
                EASTERN
            ).time() < time(16, 0):
                continue
            open_price = event.official_rth_open or rth[0].open
            rth_hod = max(bar.high for bar in rth)
            rth_close = rth[-1].close
            hod_bar = max(session, key=lambda bar: bar.high)
            pmh = max((bar.high for bar in premarket), default=None)
            cases.append(
                {
                    "gap": event.official_rth_gap_pct,
                    "pmh": _pct(pmh, event.prev_regular_close) if pmh else None,
                    "pmh_to_open": _pct(open_price, pmh) if pmh else None,
                    "open_to_hod": _pct(rth_hod, open_price),
                    "hod_to_close": _pct(rth_close, rth_hod),
                    "open_to_close": _pct(rth_close, open_price),
                    "red_close": rth_close < open_price,
                    "close_below_prev": rth_close < event.prev_regular_close,
                    "gap_fill": min(bar.low for bar in rth) <= event.prev_regular_close,
                    "hod_phase": _phase(hod_bar),
                }
            )
        numeric = ("gap", "pmh", "pmh_to_open", "open_to_hod", "hod_to_close", "open_to_close")
        result = {
            key: distribution_summary(
                [case[key] for case in cases if case[key] is not None]
            )
            for key in numeric
        }
        n = len(cases)
        result.update(
            {
                "sample_count": n,
                "pmh_samples": sum(case["pmh"] is not None for case in cases),
                "red_close_pct": 100.0 * sum(case["red_close"] for case in cases) / n if n else None,
                "close_below_prev_pct": 100.0 * sum(case["close_below_prev"] for case in cases) / n if n else None,
                "gap_fill_pct": 100.0 * sum(case["gap_fill"] for case in cases) / n if n else None,
                "hod_phase_pct": {
                    phase: 100.0 * sum(case["hod_phase"] == phase for case in cases) / n if n else None
                    for phase in ("PH", "MH", "AH")
                },
                "formula_version": "gapper_cohort_v2",
            }
        )
        return result

    def runner_stats(
        self,
        events: list[UniverseEvent],
        *,
        close_scope: Literal["rth", "extended"],
        horizons_minutes: tuple[int, ...] = (5, 15, 30, 60),
        require_complete_sessions: bool = True,
    ) -> dict:
        cases = []
        for event in events:
            if event.universe_kind != "runner_events":
                raise ValueError("runner_stats accepts only runner_events")
            bars = self.store.all_bars(event.ticker, event.trade_date)
            session = [
                bar
                for bar in bars
                if time(4, 0)
                <= bar.window_start_utc.astimezone(EASTERN).time()
                < time(20, 0)
            ]
            before = [
                bar for bar in session if bar.window_end_utc <= event.eligibility_ts_utc
            ]
            after = [
                bar for bar in session if bar.window_start_utc >= event.eligibility_ts_utc
            ]
            if close_scope == "rth":
                close_bars = [
                    bar
                    for bar in bars
                    if time(9, 30)
                    <= bar.window_start_utc.astimezone(EASTERN).time()
                    < time(16, 0)
                ]
            else:
                close_bars = [
                    bar
                    for bar in bars
                    if time(4, 0)
                    <= bar.window_start_utc.astimezone(EASTERN).time()
                    < time(20, 0)
                ]
            if not after or not close_bars:
                continue
            if close_bars[-1].window_end_utc <= event.eligibility_ts_utc:
                continue
            required_close = time(16, 0) if close_scope == "rth" else time(20, 0)
            if require_complete_sessions and close_bars[-1].window_end_utc.astimezone(
                EASTERN
            ).time() < required_close:
                continue
            anchor = event.qualification_price
            hod_bar = max(after, key=lambda bar: bar.high)
            lod_bar = min(after, key=lambda bar: bar.low)
            prior_hod = max((bar.high for bar in before), default=anchor)
            first_vwap_loss = _first_session_vwap_loss(before, after)
            close_above_anchor = close_bars[-1].close >= anchor
            new_hod = hod_bar.high > prior_hod
            case = {
                "move_at_eligibility": event.move_from_prev_close_pct_at_eligibility,
                "eligibility_to_hod": _pct(hod_bar.high, anchor),
                "eligibility_to_close": _pct(close_bars[-1].close, anchor),
                "peak_extension_from_prev_close": _pct(
                    hod_bar.high, event.prev_regular_close
                ),
                "peak_to_close_fade": _pct(close_bars[-1].close, hod_bar.high),
                "new_hod": new_hod,
                "lost_eligibility_price": min(bar.low for bar in after) <= anchor,
                "lost_session_vwap": first_vwap_loss is not None,
                "time_to_first_vwap_loss_minutes": (
                    (
                        first_vwap_loss.window_end_utc - event.eligibility_ts_utc
                    ).total_seconds()
                    / 60.0
                    if first_vwap_loss is not None
                    else None
                ),
                "path_label": _path_label(
                    new_hod=new_hod, close_above_anchor=close_above_anchor
                ),
                "time_to_hod_minutes": (
                    hod_bar.window_end_utc - event.eligibility_ts_utc
                ).total_seconds()
                / 60.0,
                "time_to_lod_minutes": (
                    lod_bar.window_end_utc - event.eligibility_ts_utc
                ).total_seconds()
                / 60.0,
                "hod_phase": _phase(hod_bar),
                "horizons": {},
            }
            for horizon in horizons_minutes:
                horizon_bars = [
                    bar
                    for bar in after
                    if (bar.window_end_utc - event.eligibility_ts_utc).total_seconds()
                    <= horizon * 60
                ]
                case["horizons"][horizon] = (
                    {
                        "mfe": _pct(max(bar.high for bar in horizon_bars), anchor),
                        "mae": _pct(min(bar.low for bar in horizon_bars), anchor),
                    }
                    if horizon_bars
                    else None
                )
            cases.append(case)
        n = len(cases)
        result = {
            "sample_count": n,
            "move_at_eligibility": distribution_summary(
                [case["move_at_eligibility"] for case in cases if case["move_at_eligibility"] is not None]
            ),
            "eligibility_to_hod": distribution_summary(
                [case["eligibility_to_hod"] for case in cases]
            ),
            "eligibility_to_close": distribution_summary(
                [case["eligibility_to_close"] for case in cases]
            ),
            "peak_extension_from_prev_close": distribution_summary(
                [case["peak_extension_from_prev_close"] for case in cases]
            ),
            "peak_to_close_fade": distribution_summary(
                [case["peak_to_close_fade"] for case in cases]
            ),
            "probability_new_hod_pct": 100.0 * sum(case["new_hod"] for case in cases) / n if n else None,
            "probability_losing_eligibility_price_pct": 100.0 * sum(case["lost_eligibility_price"] for case in cases) / n if n else None,
            "probability_losing_session_vwap_pct": (
                100.0 * sum(case["lost_session_vwap"] for case in cases) / n
                if n
                else None
            ),
            "time_to_first_vwap_loss_minutes": distribution_summary(
                [
                    case["time_to_first_vwap_loss_minutes"]
                    for case in cases
                    if case["time_to_first_vwap_loss_minutes"] is not None
                ]
            ),
            "path_label_pct": {
                label: 100.0 * sum(case["path_label"] == label for case in cases) / n
                if n
                else None
                for label in (
                    "continuation_hold",
                    "spike_and_fade",
                    "hold_without_new_hod",
                    "failed_follow_through",
                )
            },
            "time_to_hod_minutes": distribution_summary(
                [case["time_to_hod_minutes"] for case in cases]
            ),
            "time_to_lod_minutes": distribution_summary(
                [case["time_to_lod_minutes"] for case in cases]
            ),
            "hod_phase_pct": {
                phase: 100.0 * sum(case["hod_phase"] == phase for case in cases) / n if n else None
                for phase in ("PH", "MH", "AH")
            },
            "horizons": {},
            "close_scope": close_scope,
            "formula_version": "runner_cohort_v2",
        }
        for horizon in horizons_minutes:
            samples = [case["horizons"][horizon] for case in cases if case["horizons"][horizon]]
            result["horizons"][horizon] = {
                "mfe": distribution_summary([sample["mfe"] for sample in samples]),
                "mae": distribution_summary([sample["mae"] for sample in samples]),
            }
        return result
