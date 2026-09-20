from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, time
from statistics import mean, median, pstdev
from typing import Any

from jev_quant_lab.data.pit_store import EASTERN


class FeatureDataUnavailable(ValueError):
    code = "data_unavailable"


def _bars(state: dict) -> list[dict]:
    rows = state.get("bars", [])
    if not rows:
        raise FeatureDataUnavailable("no completed bars are available at as_of")
    return rows


def _available(rows: list[dict]) -> datetime:
    return max(datetime.fromisoformat(row["window_end_utc"]) for row in rows)


def _result(state: dict, value: Any, rows: list[dict] | None = None, **metadata) -> dict:
    rows = rows or []
    available_at = (
        _available(rows) if rows else datetime.fromisoformat(state["as_of_utc"])
    )
    return {
        "value": value,
        "available_at_utc": available_at,
        "source": state.get("_sources", []),
        "metadata": metadata,
    }


def _close_series(state: dict) -> tuple[list[dict], list[float]]:
    rows = _bars(state)
    return rows, [float(row["close"]) for row in rows]


def move_from_prev_close(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    previous = source_state.get("previous_regular_close")
    if previous is None:
        raise FeatureDataUnavailable("previous regular close is unavailable")
    field = params.get("price_field", "close")
    value = 100.0 * (float(rows[-1][field]) / float(previous) - 1.0)
    return _result(source_state, value, rows, price_field=field)


def cumulative_volume(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    return _result(source_state, sum(int(row["volume"]) for row in rows), rows)


def peak_move(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    previous = source_state.get("previous_regular_close")
    if previous is None:
        raise FeatureDataUnavailable("previous regular close is unavailable")
    value = 100.0 * (max(float(row["high"]) for row in rows) / float(previous) - 1.0)
    return _result(source_state, value, rows)


def _premarket_rows(state: dict) -> list[dict]:
    rows = [
        row
        for row in _bars(state)
        if time(4, 0)
        <= datetime.fromisoformat(row["window_start_utc"]).astimezone(EASTERN).time()
        < time(9, 30)
    ]
    if not rows:
        raise FeatureDataUnavailable("no completed premarket bars are available at as_of")
    return rows


def pm_high(source_state: dict, params: dict) -> dict:
    rows = _premarket_rows(source_state)
    return _result(source_state, max(float(row["high"]) for row in rows), rows)


def pm_low(source_state: dict, params: dict) -> dict:
    rows = _premarket_rows(source_state)
    return _result(source_state, min(float(row["low"]) for row in rows), rows)


def running_high(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    return _result(source_state, max(float(row["high"]) for row in rows), rows)


def running_low(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    return _result(source_state, min(float(row["low"]) for row in rows), rows)


def distance_to_pmh(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    premarket = _premarket_rows(source_state)
    anchor = max(float(row["high"]) for row in premarket)
    value = 100.0 * (float(rows[-1]["close"]) / anchor - 1.0)
    return _result(source_state, value, rows, anchor=anchor)


def vwap(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    total_volume = sum(float(row["volume"]) for row in rows)
    if total_volume <= 0:
        raise FeatureDataUnavailable("VWAP requires positive accumulated volume")
    value = sum(
        ((float(row["high"]) + float(row["low"]) + float(row["close"])) / 3.0)
        * float(row["volume"])
        for row in rows
    ) / total_volume
    return _result(source_state, value, rows, method="hlc3_bar_approximation")


def vwap_dashfund_30m(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    buckets: dict[str, list[dict]] = {}
    for row in rows:
        local = datetime.fromisoformat(row["window_start_utc"]).astimezone(EASTERN)
        bucket = local.replace(minute=(local.minute // 30) * 30, second=0, microsecond=0)
        buckets.setdefault(bucket.isoformat(), []).append(row)
    numerator = 0.0
    denominator = 0.0
    for bucket_rows in buckets.values():
        high = max(float(row["high"]) for row in bucket_rows)
        low = min(float(row["low"]) for row in bucket_rows)
        close = float(bucket_rows[-1]["close"])
        volume = sum(float(row["volume"]) for row in bucket_rows)
        numerator += ((high + low + close) / 3.0) * volume
        denominator += volume
    if denominator <= 0:
        raise FeatureDataUnavailable("30m VWAP approximation requires positive volume")
    return _result(
        source_state,
        numerator / denominator,
        rows,
        method="dashfund_30m_ohlc3_approximation",
    )


def distance_to_vwap(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    anchor = vwap(source_state, params)["value"]
    return _result(
        source_state,
        100.0 * (float(rows[-1]["close"]) / anchor - 1.0),
        rows,
        anchor=anchor,
    )


def vwap_slope(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    period = int(params.get("period", 5))
    if len(rows) < period + 1:
        raise FeatureDataUnavailable(f"VWAP slope requires at least {period + 1} bars")

    def through(subset):
        volume = sum(float(row["volume"]) for row in subset)
        if volume <= 0:
            raise FeatureDataUnavailable("VWAP slope requires positive volume")
        return sum(
            ((float(row["high"]) + float(row["low"]) + float(row["close"])) / 3)
            * float(row["volume"])
            for row in subset
        ) / volume

    return _result(source_state, (through(rows) - through(rows[:-period])) / period, rows)


def backward_return(source_state: dict, params: dict) -> dict:
    rows, closes = _close_series(source_state)
    lookback = int(params.get("lookback_minutes", 5))
    if len(closes) <= lookback:
        raise FeatureDataUnavailable(f"return requires {lookback + 1} completed bars")
    value = 100.0 * (closes[-1] / closes[-1 - lookback] - 1.0)
    return _result(source_state, value, rows)


def moving_average(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    period = int(params.get("period", 20))
    kind = params.get("kind", "sma").lower()
    field = params.get("source", "close")
    values = [
        (float(row["high"]) + float(row["low"]) + float(row["close"])) / 3.0
        if field == "hlc3"
        else float(row[field])
        for row in rows
    ]
    if len(values) < period:
        raise FeatureDataUnavailable(f"{kind} requires {period} completed bars")
    tail = values[-period:]
    if kind == "sma":
        value = mean(tail)
    elif kind == "wma":
        weights = range(1, period + 1)
        value = sum(v * w for v, w in zip(tail, weights)) / sum(weights)
    elif kind == "ema":
        alpha = 2.0 / (period + 1.0)
        value = tail[0]
        for item in tail[1:]:
            value = alpha * item + (1 - alpha) * value
    else:
        raise ValueError(f"unsupported moving-average kind: {kind}")
    return _result(source_state, value, rows, kind=kind, period=period, source_field=field)


def rsi(source_state: dict, params: dict) -> dict:
    rows, closes = _close_series(source_state)
    period = int(params.get("period", 14))
    if len(closes) < period + 1:
        raise FeatureDataUnavailable(f"RSI requires {period + 1} completed bars")
    changes = [b - a for a, b in zip(closes[-period - 1 : -1], closes[-period:])]
    gains = mean([max(change, 0.0) for change in changes])
    losses = mean([max(-change, 0.0) for change in changes])
    value = 100.0 if losses == 0 else 100.0 - 100.0 / (1.0 + gains / losses)
    return _result(source_state, value, rows, period=period)


def _ema(values: list[float], period: int) -> list[float]:
    alpha = 2.0 / (period + 1.0)
    out = [values[0]]
    for value in values[1:]:
        out.append(alpha * value + (1 - alpha) * out[-1])
    return out


def macd(source_state: dict, params: dict) -> dict:
    rows, closes = _close_series(source_state)
    fast, slow, signal = (
        int(params.get("fast", 12)),
        int(params.get("slow", 26)),
        int(params.get("signal", 9)),
    )
    if not (1 < fast < slow) or signal < 1:
        raise ValueError("MACD requires 1 < fast < slow and signal >= 1")
    if len(closes) < slow + signal:
        raise FeatureDataUnavailable("insufficient completed bars for MACD")
    fast_values, slow_values = _ema(closes, fast), _ema(closes, slow)
    line = [a - b for a, b in zip(fast_values, slow_values)]
    signal_line = _ema(line, signal)
    value = {"macd": line[-1], "signal": signal_line[-1], "histogram": line[-1] - signal_line[-1]}
    return _result(source_state, value, rows)


def atr(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    period = int(params.get("period", 14))
    if len(rows) < period + 1:
        raise FeatureDataUnavailable(f"ATR requires {period + 1} completed bars")
    selected = rows[-period:]
    previous_closes = [float(row["close"]) for row in rows[-period - 1 : -1]]
    ranges = [
        max(
            float(row["high"]) - float(row["low"]),
            abs(float(row["high"]) - previous),
            abs(float(row["low"]) - previous),
        )
        for row, previous in zip(selected, previous_closes)
    ]
    return _result(source_state, mean(ranges), rows, period=period)


def adr(source_state: dict, params: dict) -> dict:
    rows = source_state.get("daily_bars", [])
    period = int(params.get("period", 14))
    if len(rows) < period:
        raise FeatureDataUnavailable(f"ADR requires {period} completed daily sessions")
    selected = rows[-period:]
    value = mean(
        100.0 * (float(row["high"]) - float(row["low"])) / float(row["close"])
        for row in selected
    )
    available = datetime.fromisoformat(source_state["as_of_utc"])
    return {
        "value": value,
        "available_at_utc": available,
        "source": source_state.get("_sources", []),
        "metadata": {"period": period, "completed_sessions_only": True},
    }


def bollinger(source_state: dict, params: dict) -> dict:
    rows, closes = _close_series(source_state)
    period = int(params.get("period", 20))
    width = float(params.get("stddev", 2.0))
    if len(closes) < period:
        raise FeatureDataUnavailable(f"Bollinger bands require {period} completed bars")
    selected = closes[-period:]
    middle, sigma = mean(selected), pstdev(selected)
    value = {"middle": middle, "upper": middle + width * sigma, "lower": middle - width * sigma}
    return _result(source_state, value, rows)


def rolling_high_low(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    period = int(params.get("period", 20))
    if len(rows) < period:
        raise FeatureDataUnavailable(f"rolling high/low requires {period} completed bars")
    selected = rows[-period:]
    return _result(
        source_state,
        {"high": max(float(row["high"]) for row in selected), "low": min(float(row["low"]) for row in selected)},
        rows,
    )


def rolling_range(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    period = int(params.get("period", 20))
    if len(rows) < period:
        raise FeatureDataUnavailable(f"rolling range requires {period} completed bars")
    selected = rows[-period:]
    value = max(float(row["high"]) for row in selected) - min(
        float(row["low"]) for row in selected
    )
    return _result(source_state, value, rows, period=period)


def candle_anatomy(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    row = rows[-1]
    span = float(row["high"]) - float(row["low"])
    if span == 0:
        value = {"body_pct": 0.0, "upper_wick_pct": 0.0, "lower_wick_pct": 0.0, "close_location": None}
    else:
        top, bottom = max(float(row["open"]), float(row["close"])), min(float(row["open"]), float(row["close"]))
        value = {
            "body_pct": 100.0 * abs(float(row["close"]) - float(row["open"])) / span,
            "upper_wick_pct": 100.0 * (float(row["high"]) - top) / span,
            "lower_wick_pct": 100.0 * (bottom - float(row["low"])) / span,
            "close_location": (float(row["close"]) - float(row["low"])) / span,
        }
    return _result(source_state, value, rows)


def consecutive_candles(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    direction = params.get("direction", "green")
    count = 0
    for row in reversed(rows):
        matches = float(row["close"]) > float(row["open"]) if direction == "green" else float(row["close"]) < float(row["open"])
        if not matches:
            break
        count += 1
    return _result(source_state, count, rows, direction=direction)


def volume_stat(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    period = int(params.get("period", 20))
    statistic = params.get("statistic", "median")
    if len(rows) < period:
        raise FeatureDataUnavailable(f"volume statistic requires {period} completed bars")
    values = [float(row["volume"]) for row in rows[-period:]]
    value = median(values) if statistic == "median" else mean(values)
    return _result(source_state, value, rows, statistic=statistic)


def volume_zscore(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    period = int(params.get("period", 20))
    if len(rows) < period + 1:
        raise FeatureDataUnavailable(f"volume z-score requires {period + 1} completed bars")
    baseline = [float(row["volume"]) for row in rows[-period - 1 : -1]]
    sigma = pstdev(baseline)
    value = 0.0 if sigma == 0 else (float(rows[-1]["volume"]) - mean(baseline)) / sigma
    return _result(source_state, value, rows)


def volume_acceleration(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    fast, slow = int(params.get("fast_minutes", 5)), int(params.get("slow_minutes", 20))
    if len(rows) < slow:
        raise FeatureDataUnavailable(f"volume acceleration requires {slow} completed bars")
    fast_rate = mean(float(row["volume"]) for row in rows[-fast:])
    slow_rate = mean(float(row["volume"]) for row in rows[-slow:])
    value = None if slow_rate == 0 else fast_rate / slow_rate
    return _result(source_state, value, rows, fast_minutes=fast, slow_minutes=slow)


def volume_window(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    minutes = int(params.get("minutes", 5))
    if len(rows) < minutes:
        raise FeatureDataUnavailable(f"volume window requires {minutes} completed bars")
    return _result(
        source_state,
        sum(float(row["volume"]) for row in rows[-minutes:]),
        rows,
        minutes=minutes,
    )


def dollar_volume(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    value = sum(
        ((float(row["high"]) + float(row["low"]) + float(row["close"])) / 3.0)
        * float(row["volume"])
        for row in rows
    )
    return _result(source_state, value, rows, method="hlc3_bar_approximation")


def transaction_count(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    if any(row.get("transactions") is None for row in rows):
        raise FeatureDataUnavailable("transaction counts are missing from one or more source bars")
    return _result(source_state, sum(int(row["transactions"]) for row in rows), rows)


def opening_range(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    minutes = int(params.get("minutes", 15))
    start_text = params.get("start_et", "09:30")
    start = time.fromisoformat(start_text)
    selected = [
        row
        for row in rows
        if start <= datetime.fromisoformat(row["window_start_utc"]).astimezone(EASTERN).time()
    ][:minutes]
    if len(selected) < minutes:
        raise FeatureDataUnavailable("opening range is not complete at as_of")
    return _result(
        source_state,
        {"high": max(float(row["high"]) for row in selected), "low": min(float(row["low"]) for row in selected)},
        selected,
    )


def _reference_value(source_state: dict, field: str) -> tuple[float, datetime]:
    reference = source_state.get("reference")
    if not reference or reference.get(field) is None:
        raise FeatureDataUnavailable(f"{field} is unavailable at as_of")
    stale_field = "float_stale" if field == "float_shares" else "stale"
    if reference.get(stale_field):
        raise FeatureDataUnavailable(f"{field} is stale at as_of")
    available_field = (
        "float_available_from_utc" if field == "float_shares" else "available_from_utc"
    )
    return float(reference[field]), datetime.fromisoformat(reference[available_field])


def shares_outstanding(source_state: dict, params: dict) -> dict:
    value, available = _reference_value(source_state, "shares_outstanding")
    return {"value": value, "available_at_utc": available, "source": source_state.get("_sources", [])}


def float_shares(source_state: dict, params: dict) -> dict:
    value, available = _reference_value(source_state, "float_shares")
    return {"value": value, "available_at_utc": available, "source": source_state.get("_sources", [])}


def market_cap(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    shares, reference_at = _reference_value(source_state, "shares_outstanding")
    field = params.get("price_field", "close")
    available = max(_available(rows), reference_at)
    return {
        "value": float(rows[-1][field]) * shares,
        "available_at_utc": available,
        "source": source_state.get("_sources", []),
        "metadata": {"price_field": field},
    }


def float_rotation(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    shares, reference_at = _reference_value(source_state, "float_shares")
    return {
        "value": sum(float(row["volume"]) for row in rows) / shares,
        "available_at_utc": max(_available(rows), reference_at),
        "source": source_state.get("_sources", []),
    }


def os_rotation(source_state: dict, params: dict) -> dict:
    rows = _bars(source_state)
    shares, reference_at = _reference_value(source_state, "shares_outstanding")
    return {
        "value": sum(float(row["volume"]) for row in rows) / shares,
        "available_at_utc": max(_available(rows), reference_at),
        "source": source_state.get("_sources", []),
    }


def float_to_os(source_state: dict, params: dict) -> dict:
    float_value, float_at = _reference_value(source_state, "float_shares")
    os_value, os_at = _reference_value(source_state, "shares_outstanding")
    return {
        "value": 100.0 * float_value / os_value,
        "available_at_utc": max(float_at, os_at),
        "source": source_state.get("_sources", []),
    }


def non_float(source_state: dict, params: dict) -> dict:
    result = float_to_os(source_state, params)
    result["value"] = 100.0 - result["value"]
    return result


def runway(source_state: dict, params: dict) -> dict:
    facts = source_state.get("fundamentals", {})
    cash = facts.get("cash")
    fcf = facts.get("free_cash_flow_ttm")
    if cash is None or fcf is None:
        raise FeatureDataUnavailable("cash and free_cash_flow_ttm are required")
    if float(fcf["value"]) >= 0:
        raise FeatureDataUnavailable("runway proxy is defined only when FCF TTM is negative")
    return {
        "value": float(cash["value"]) / abs(float(fcf["value"])) * 12.0,
        "available_at_utc": max(
            datetime.fromisoformat(cash["available_from_utc"]),
            datetime.fromisoformat(fcf["available_from_utc"]),
        ),
        "source": sorted({cash["source"], fcf["source"]}),
    }


def fundamental(metric: str) -> Callable:
    def calculate(source_state: dict, params: dict) -> dict:
        row = source_state.get("fundamentals", {}).get(metric)
        if row is None:
            raise FeatureDataUnavailable(f"{metric} is unavailable at as_of")
        if row.get("stale"):
            raise FeatureDataUnavailable(f"{metric} is stale at as_of")
        return {
            "value": row["value"],
            "available_at_utc": datetime.fromisoformat(row["available_from_utc"]),
            "source": [row["source"]],
            "metadata": {"filing_date": row["filing_date"], "source_period": row.get("source_period")},
        }

    return calculate


DEFAULT_CALCULATORS: dict[str, Callable] = {
    "move_from_prev_close_pct": move_from_prev_close,
    "cumulative_volume_since_0400": cumulative_volume,
    "session_peak_move_pct_so_far": peak_move,
    "pm_high_so_far": pm_high,
    "pm_low_so_far": pm_low,
    "hod_so_far": running_high,
    "lod_so_far": running_low,
    "distance_to_pmh_pct": distance_to_pmh,
    "vwap_session": vwap,
    "vwap_session_m1": vwap,
    "vwap_session_dashfund_30m_approx": vwap_dashfund_30m,
    "distance_to_vwap_pct": distance_to_vwap,
    "vwap_slope": vwap_slope,
    "return_pct": backward_return,
    "moving_average": moving_average,
    "sma": lambda source_state, params: moving_average(source_state, {**params, "kind": "sma"}),
    "ema": lambda source_state, params: moving_average(source_state, {**params, "kind": "ema"}),
    "rsi": rsi,
    "macd": macd,
    "atr": atr,
    "adr_pct": adr,
    "bollinger_bands": bollinger,
    "rolling_high_low": rolling_high_low,
    "rolling_range": rolling_range,
    "candle_anatomy": candle_anatomy,
    "consecutive_candles": consecutive_candles,
    "volume_stat": volume_stat,
    "volume_zscore": volume_zscore,
    "volume_acceleration": volume_acceleration,
    "volume_window": volume_window,
    "dollar_volume": dollar_volume,
    "transaction_count": transaction_count,
    "opening_range": opening_range,
    "shares_outstanding_pit": shares_outstanding,
    "float_shares_pit": float_shares,
    "market_cap_pit": market_cap,
    "float_rotation": float_rotation,
    "os_rotation": os_rotation,
    "float_to_os_pct": float_to_os,
    "non_float_pct": non_float,
    "runway_months_proxy": runway,
    "cash_and_equivalents_pit": fundamental("cash"),
    "free_cash_flow_ttm_pit": fundamental("free_cash_flow_ttm"),
}
