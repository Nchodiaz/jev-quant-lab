from __future__ import annotations

import json
from datetime import datetime

from jev_quant_lab.domain.feature_request import FeatureRequest
from jev_quant_lab.features.service import FeatureService

CONTEXT_SECTIONS = {
    "Fundamentals": [
        "cash_and_equivalents_pit",
        "free_cash_flow_ttm_pit",
        "revenue_pit",
        "net_income_pit",
        "debt_pit",
        "financing_cash_flow_pit",
        "runway_months_proxy",
    ],
    "Capital structure": [
        "market_cap_pit",
        "shares_outstanding_pit",
        "float_shares_pit",
        "float_to_os_pct",
        "non_float_pct",
        "insider_ownership_pct",
        "share_count_growth_pct",
    ],
    "Volume / participation": [
        "cumulative_volume_since_0400",
        "float_rotation",
        "os_rotation",
        "volume_acceleration",
        "volume_zscore",
        "rvol_session_full_day_baseline",
        "max_historical_full_session_volume",
        "is_new_volume_ath",
    ],
    "Market state": [
        "move_from_prev_close_pct",
        "official_rth_gap_pct",
        "pm_high_so_far",
        "pm_low_so_far",
        "hod_so_far",
        "lod_so_far",
        "vwap_session",
        "distance_to_pmh_pct",
    ],
    "DashFund Gapper stats": ["gapper_cohort_stats", "statistical_price_levels"],
    "Runner / Gapper stats": ["runner_cohort_stats", "gapper_cohort_stats"],
    "Technical features": [
        "sma",
        "ema",
        "rsi",
        "atr",
        "bollinger_bands",
        "rolling_high_low",
        "candle_anatomy",
    ],
    "Overhead resistance": [
        "overhead_resistance_candidates",
        "distance_to_overhead_vwap_pct",
    ],
}


def build_context(
    service: FeatureService,
    *,
    ticker: str,
    as_of_utc: datetime,
    universe_event_id: str | None = None,
) -> dict[str, list[dict]]:
    output: dict[str, list[dict]] = {}
    for section, features in CONTEXT_SECTIONS.items():
        rows = []
        for name in features:
            params = {"period": 5} if name in {"sma", "ema", "rsi", "atr", "bollinger_bands", "volume_zscore", "rolling_high_low"} else {}
            try:
                value = service.compute(
                    FeatureRequest(
                        feature=name,
                        ticker=ticker,
                        as_of_utc=as_of_utc,
                        params=params,
                        universe_event_id=universe_event_id,
                        requested_by="ui",
                    )
                )
                rows.append(
                    {
                        "feature": name,
                        "value": _display_value(value.value),
                        "available_at": value.available_at_utc.isoformat(),
                        "source": ", ".join(value.source),
                        "status": "available",
                    }
                )
            except (KeyError, NotImplementedError, TypeError, ValueError) as exc:
                rows.append(
                    {
                        "feature": name,
                        "value": "N/A",
                        "available_at": None,
                        "source": None,
                        "status": str(exc),
                    }
                )
        output[section] = rows
    return output


def _display_value(value: object) -> str:
    """Keep Streamlit/Arrow context tables typed consistently."""
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, sort_keys=True, default=str)
    return str(value)
