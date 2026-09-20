from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

Calculator = Callable[..., Any]


@dataclass(frozen=True)
class RegisteredFeature:
    name: str
    family: str
    description: str
    formula_version: str
    required_sources: tuple[str, ...]
    parameter_schema: dict[str, Any] = field(default_factory=dict)
    point_in_time_safe: bool = True
    callable_name: str | None = None
    implementation_status: Literal["phase1", "planned", "jev_label"] = "planned"


class FeatureRegistry:
    def __init__(self) -> None:
        self._features: dict[str, RegisteredFeature] = {}

    def register(self, feature: RegisteredFeature) -> None:
        if feature.name in self._features:
            raise ValueError(f"Feature already registered: {feature.name}")
        self._features[feature.name] = feature

    def get(self, name: str) -> RegisteredFeature:
        try:
            return self._features[name]
        except KeyError as exc:
            raise KeyError(f"Unknown feature: {name}") from exc

    def names(self) -> list[str]:
        return sorted(self._features)

    def describe(self) -> list[RegisteredFeature]:
        return [self._features[n] for n in self.names()]

    def normalized_params(self, name: str, params: dict[str, Any]) -> dict[str, Any]:
        definition = self.get(name)
        schema = definition.parameter_schema
        unknown = set(params) - set(schema)
        if unknown:
            raise ValueError(f"unsupported_parameter: {sorted(unknown)}")
        normalized = dict(params)
        for key, rules in schema.items():
            if key not in normalized and "default" in rules:
                normalized[key] = rules["default"]
            if key not in normalized:
                continue
            value = normalized[key]
            expected = rules.get("type")
            if expected == "integer" and (isinstance(value, bool) or not isinstance(value, int)):
                raise ValueError(f"invalid_parameter_type: {key} must be integer")
            if expected == "number" and (
                isinstance(value, bool) or not isinstance(value, (int, float))
            ):
                raise ValueError(f"invalid_parameter_type: {key} must be number")
            if expected == "string" and not isinstance(value, str):
                raise ValueError(f"invalid_parameter_type: {key} must be string")
            if "enum" in rules and value not in rules["enum"]:
                raise ValueError(f"invalid_parameter_value: {key}={value!r}")
            if "minimum" in rules and value < rules["minimum"]:
                raise ValueError(f"invalid_parameter_value: {key} below minimum")
            if "maximum" in rules and value > rules["maximum"]:
                raise ValueError(f"invalid_parameter_value: {key} above maximum")
        return normalized


def _f(name, family, description, version, sources, params=None, status="planned"):
    return RegisteredFeature(
        name=name,
        family=family,
        description=description,
        formula_version=version,
        required_sources=tuple(sources),
        parameter_schema=params or {},
        implementation_status=status,
    )


def build_default_registry() -> FeatureRegistry:
    r = FeatureRegistry()
    items = [
        # Universe / current move
        _f("move_from_prev_close_pct", "current_move", "Point-in-time percent move versus previous completed RTH close.", "v1", ["minute_bars", "previous_regular_close"], status="phase1"),
        _f("official_rth_gap_pct", "current_move", "Official RTH open versus previous completed RTH close; unavailable before the RTH open.", "dashfund_v1", ["rth_open", "previous_regular_close"]),
        _f("cumulative_volume_since_0400", "volume_participation", "Cumulative volume from 04:00 ET through as_of.", "v1", ["minute_bars"], status="phase1"),
        _f("session_peak_move_pct_so_far", "current_move", "Largest move from previous close observed so far.", "v1", ["minute_bars", "previous_regular_close"]),
        _f("minutes_since_eligibility", "universe_membership", "Elapsed minutes since universe eligibility.", "v1", ["universe_event"]),

        # DashFund fundamentals / capital structure
        _f("sector", "identity_reference", "Sector known for the security.", "v1", ["ticker_reference"]),
        _f("market_cap_pit", "capital_structure", "Point-in-time price multiplied by latest shares outstanding known at as_of.", "v1", ["minute_bars", "shares_outstanding_snapshot"], {"price_field": {"type": "string", "default": "close", "enum": ["open", "high", "low", "close"]}}, "phase1"),
        _f("shares_outstanding_pit", "capital_structure", "Latest shares outstanding that was publicly available as of the request.", "v1", ["shares_outstanding_snapshot"]),
        _f("float_shares_pit", "capital_structure", "Latest approved float estimate available as of the request.", "v1", ["float_snapshot"]),
        _f("float_to_os_pct", "capital_structure", "Float divided by shares outstanding.", "dashfund_v1", ["float_snapshot", "shares_outstanding_snapshot"]),
        _f("non_float_pct", "capital_structure", "100% minus Float/OS; not equivalent to insider ownership.", "dashfund_v1", ["float_snapshot", "shares_outstanding_snapshot"]),
        _f("insider_ownership_pct", "capital_structure", "PIT insider ownership from an explicit reliable source only.", "v1", ["insider_snapshot"]),
        _f("cash_and_equivalents_pit", "fundamentals", "Cash and equivalents from latest filing available at as_of.", "v1", ["financials"]),
        _f("free_cash_flow_ttm_pit", "fundamentals", "Free cash flow TTM from latest available financial data.", "v1", ["financials"]),
        _f("revenue_pit", "fundamentals", "Revenue from the latest filing available at as_of.", "v1", ["financials"]),
        _f("net_income_pit", "fundamentals", "Net income from the latest filing available at as_of.", "v1", ["financials"]),
        _f("debt_pit", "fundamentals", "Debt from the latest filing available at as_of.", "v1", ["financials"]),
        _f("financing_cash_flow_pit", "fundamentals", "Financing cash flow from the latest filing available at as_of.", "v1", ["financials"]),
        _f("share_count_growth_pct", "capital_structure", "PIT change in shares outstanding over a declared comparison window.", "v1", ["shares_outstanding_snapshot"]),
        _f("runway_months_proxy", "fundamentals", "Cash / abs(FCF TTM) * 12 when FCF TTM is negative.", "dashfund_v1", ["financials"]),
        _f("days_to_earnings", "fundamentals", "Days from as_of to the next known earnings timestamp.", "v1", ["earnings_calendar"]),

        # DashFund volatility / volume
        _f("adr_pct", "volatility", "Mean daily (High-Low)/Close over completed RTH sessions only.", "dashfund_v1", ["daily_bars"], {"period": {"type": "integer", "default": 14, "minimum": 1}}, "phase1"),
        _f("rvol_session_full_day_baseline", "volume_participation", "Accumulated volume today divided by mean completed full-session volume.", "dashfund_v1", ["minute_bars", "daily_volume_history"], {"period": {"type": "integer", "default": 90, "minimum": 5}}, "phase1"),
        _f("float_rotation", "volume_participation", "Accumulated volume divided by PIT float.", "dashfund_v1", ["minute_bars", "float_snapshot"], status="phase1"),
        _f("os_rotation", "volume_participation", "Accumulated volume divided by PIT shares outstanding.", "v1", ["minute_bars", "shares_outstanding_snapshot"], status="phase1"),
        _f("max_historical_full_session_volume", "volume_participation", "Maximum completed PH+MH+AH volume in the configured historical lookback.", "dashfund_v1", ["minute_bars_history"], {"lookback_sessions": {"type": "integer", "default": 720, "minimum": 20}}),
        _f("is_new_volume_ath", "volume_participation", "Whether current accumulated session volume exceeds the prior historical maximum.", "dashfund_v1", ["minute_bars", "minute_bars_history"]),
        _f("volume_acceleration", "volume_participation", "Recent volume-rate acceleration versus a trailing comparison window.", "v1", ["minute_bars"], {"fast_minutes": {"type": "integer", "default": 5, "minimum": 1}, "slow_minutes": {"type": "integer", "default": 20, "minimum": 2}}, "phase1"),

        # PM / extended structure
        _f("pm_high_so_far", "premarket_extended", "Premarket high known so far; final PMH unavailable before 09:30.", "v1", ["minute_bars"], status="phase1"),
        _f("pm_low_so_far", "premarket_extended", "Premarket low known so far.", "v1", ["minute_bars"], status="phase1"),
        _f("hod_so_far", "current_move", "High of day known only through completed bars at as_of.", "v1", ["minute_bars"], status="phase1"),
        _f("lod_so_far", "current_move", "Low of day known only through completed bars at as_of.", "v1", ["minute_bars"], status="phase1"),
        _f("distance_to_pmh_pct", "premarket_extended", "Percent distance from current price to PMH known at as_of.", "v1", ["minute_bars"], status="phase1"),
        _f("pmh_pct_from_prev_close", "premarket_extended", "Final or known-so-far PMH percent versus previous RTH close, subject to as_of.", "dashfund_v1", ["minute_bars", "previous_regular_close"]),
        _f("pmh_to_open_pct", "historical_gapper_stats", "RTH open versus final PMH; only available after RTH open and final PMH are known.", "dashfund_v1", ["minute_bars", "rth_open"]),
        _f("hod_session_so_far", "premarket_extended", "Which session currently owns the HOD known so far: PH/MH/AH.", "dashfund_v1", ["minute_bars"]),

        # VWAP / structure
        _f("vwap_session", "vwap_anchors", "Session VWAP through as_of using declared bar/tick formula version.", "v1_bar_approx", ["minute_bars"], {"start_et": {"type": "string", "default": "04:00:00"}}, "phase1"),
        _f("vwap_session_m1", "vwap_anchors", "M1 HLC3 volume-weighted approximation through as_of.", "m1_hlc3_v1", ["minute_bars"], status="phase1"),
        _f("vwap_session_dashfund_30m_approx", "vwap_anchors", "DashFund-parity 30m OHLC3 volume-weighted approximation.", "dashfund_30m_approx_v1", ["minute_bars"], status="phase1"),
        _f("vwap_slope", "vwap_anchors", "Slope of session VWAP over a completed-bar window.", "v1_bar_approx", ["minute_bars"], {"period": {"type": "integer", "default": 5, "minimum": 1}}, "phase1"),
        _f("distance_to_vwap_pct", "vwap_anchors", "Percent distance from current price to session VWAP.", "v1", ["minute_bars"]),
        _f("return_pct", "technical_momentum", "Backward-looking return ending at as_of.", "v1", ["minute_bars"], {"lookback_minutes": {"type": "integer", "default": 5, "minimum": 1}}, "phase1"),

        # Historical Gapper cohort metrics
        _f("gapper_cohort_stats", "historical_gapper_stats", "Parameterized cohort summary containing N, gap/PMH/open-HOD/close/fill/HOD-session statistics.", "dashfund_v1", ["historical_events", "minute_bars_history"], {"lookback_sessions": {"type": "integer", "default": 720, "minimum": 10}}),
        _f("runner_cohort_stats", "historical_runner_stats", "Cohort summary anchored to Runner eligibility: MFE/MAE, peak extension, continuation/fade, HOD timing/session and close outcomes.", "v1", ["historical_runner_events", "minute_bars_history"]),

        # Statistical levels
        _f("statistical_price_levels", "statistical_levels", "Prev close, open, Avg/Median Gap, PMH, Open-HOD, Open-Close and explicit synthetic close levels.", "dashfund_v1", ["cohort_stats", "previous_regular_close", "rth_open"]),

        # Overhead resistance
        _f("overhead_resistance_candidates", "overhead_resistance", "Top historical high-volume sessions with date, total volume, RTH open/close/VWAP and active-state comparison to today's volume.", "dashfund_v1", ["minute_bars_history", "minute_bars"], {"lookback_sessions": {"type": "integer", "default": 720, "minimum": 20}, "max_candidates": {"type": "integer", "default": 5, "minimum": 1, "maximum": 5}}),
        _f("distance_to_overhead_vwap_pct", "overhead_resistance", "Distance from current price to a selected active overhead VWAP candidate.", "v1", ["overhead_candidates", "minute_bars"]),

        # Parameterized technical grammar
        _f("moving_average", "technical_trend", "SMA/EMA/WMA with bounded parameters.", "v1", ["bars"], {"kind": {"type": "string", "default": "sma", "enum": ["sma", "ema", "wma"]}, "period": {"type": "integer", "default": 20, "minimum": 2, "maximum": 500}, "source": {"type": "string", "default": "close", "enum": ["open", "high", "low", "close", "hlc3"]}}, "phase1"),
        _f("sma", "technical_trend", "Simple moving average over completed bars.", "v1", ["bars"], {"period": {"type": "integer", "default": 20, "minimum": 2, "maximum": 500}}, "phase1"),
        _f("ema", "technical_trend", "Exponential moving average over completed bars.", "v1", ["bars"], {"period": {"type": "integer", "default": 20, "minimum": 2, "maximum": 500}}, "phase1"),
        _f("moving_average_slope", "technical_trend", "Slope of a registered moving average over a bounded window.", "v1", ["bars"]),
        _f("rsi", "technical_momentum", "Relative Strength Index with bounded period/source.", "v1", ["bars"], {"period": {"type": "integer", "default": 14, "minimum": 2, "maximum": 100}}, "phase1"),
        _f("macd", "technical_momentum", "MACD components using bounded fast/slow/signal periods.", "v1", ["bars"], {"fast": {"type": "integer", "default": 12}, "slow": {"type": "integer", "default": 26}, "signal": {"type": "integer", "default": 9}}, "phase1"),
        _f("atr", "technical_volatility", "Average True Range over completed input bars.", "v1", ["bars"], {"period": {"type": "integer", "default": 14, "minimum": 1, "maximum": 250}}, "phase1"),
        _f("bollinger_bands", "technical_volatility", "Bollinger-style bands with bounded period/std parameters.", "v1", ["bars"], {"period": {"type": "integer", "default": 20}, "stddev": {"type": "number", "default": 2.0}}, "phase1"),
        _f("volume_zscore", "technical_volume", "Z-score of bar volume against a trailing completed-bar window.", "v1", ["bars"], {"period": {"type": "integer", "default": 20, "minimum": 5}}, "phase1"),
        _f("volume_stat", "technical_volume", "SMA or median of completed-bar volume.", "v1", ["bars"], {"period": {"type": "integer", "default": 20, "minimum": 2}, "statistic": {"type": "string", "enum": ["mean", "median"]}}, "phase1"),
        _f("rolling_high_low", "technical_structure", "Rolling high and low over completed bars.", "v1", ["bars"], {"period": {"type": "integer", "default": 20, "minimum": 2}}, "phase1"),
        _f("opening_range", "technical_structure", "Opening-range high/low for a declared session start and duration.", "v1", ["bars"], {"minutes": {"type": "integer", "default": 15, "minimum": 1, "maximum": 120}, "start_et": {"type": "string", "default": "09:30"}}, "phase1"),
        _f("volume_window", "technical_volume", "Share volume over the last N completed bars.", "v1", ["bars"], {"minutes": {"type": "integer", "default": 5, "minimum": 1, "maximum": 390}}, "phase1"),
        _f("dollar_volume", "volume_participation", "Accumulated HLC3 bar-approximation dollar volume through as_of.", "v1_bar_approx", ["minute_bars"], status="phase1"),
        _f("transaction_count", "volume_participation", "Accumulated transaction count when supplied by Massive.", "v1", ["minute_bars"], status="phase1"),
        _f("rolling_range", "technical_structure", "High-low range over the last N completed bars.", "v1", ["bars"], {"period": {"type": "integer", "default": 20, "minimum": 1, "maximum": 500}}, "phase1"),
        _f("candle_anatomy", "technical_candles", "Body, wick and close-location features for completed bars.", "v1", ["bars"], status="phase1"),
        _f("consecutive_candles", "technical_candles", "Count consecutive green or red completed candles.", "v1", ["bars"], {"direction": {"type": "string", "default": "green", "enum": ["green", "red"]}}, "phase1"),

        # Jev labels
        _f("jev_catalyst_strength", "jev_labels", "Bounded Jev score for catalyst materiality using only PIT sources.", "jev_prompt_v1", ["news", "filings"], status="jev_label"),
        _f("jev_catalyst_novelty", "jev_labels", "Bounded Jev score for catalyst novelty.", "jev_prompt_v1", ["news", "filings"], status="jev_label"),
        _f("jev_dilution_risk", "jev_labels", "Bounded Jev score for near-term dilution risk.", "jev_prompt_v1", ["filings", "financials"], status="jev_label"),
        _f("jev_financing_pressure", "jev_labels", "Bounded Jev score for financing pressure.", "jev_prompt_v1", ["filings", "financials"], status="jev_label"),
    ]
    for item in items:
        r.register(item)
    return r


DEFAULT_FEATURE_REGISTRY = build_default_registry()
