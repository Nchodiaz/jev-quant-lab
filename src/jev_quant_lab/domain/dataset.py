from typing import Literal

from pydantic import BaseModel, Field


class FeatureDefinition(BaseModel):
    name: str
    dtype: str
    description: str
    grain: Literal["event", "minute", "daily", "fundamental", "catalyst", "market"]
    lookback: str
    available_at: str
    inputs: list[str] = Field(default_factory=list)
    formula_version: str = "v1"
    point_in_time_safe: bool = True


CORE_FEATURES = [
    FeatureDefinition(
        name="move_from_prev_close_pct",
        dtype="float64",
        description="Point-in-time move from previous regular-session close",
        grain="minute",
        lookback="1d",
        available_at="bar.close_ts",
        inputs=["prev_regular_close", "close"],
    ),
    FeatureDefinition(
        name="session_peak_move_pct_so_far",
        dtype="float64",
        description="Largest move from previous regular-session close observed so far in the current session",
        grain="minute",
        lookback="scan_start-current",
        available_at="bar.close_ts",
        inputs=["prev_regular_close", "minute.high"],
    ),
    FeatureDefinition(
        name="minutes_since_eligibility",
        dtype="float64",
        description="Minutes elapsed since the stock first satisfied all runner-universe conditions",
        grain="minute",
        lookback="same_day",
        available_at="bar.close_ts",
        inputs=["universe.eligibility_ts", "bar.close_ts"],
    ),
    FeatureDefinition(
        name="cumulative_volume_since_0400",
        dtype="int64",
        description="Cumulative volume from 04:00 ET through the current completed bar",
        grain="minute",
        lookback="same_day",
        available_at="bar.close_ts",
        inputs=["minute.volume"],
    ),
    FeatureDefinition(
        name="pm_high",
        dtype="float64",
        description="Premarket high known up to the evaluation timestamp",
        grain="minute",
        lookback="04:00-current",
        available_at="bar.close_ts",
        inputs=["minute.high"],
    ),
    FeatureDefinition(
        name="pm_low",
        dtype="float64",
        description="Premarket low known up to the evaluation timestamp",
        grain="minute",
        lookback="04:00-current",
        available_at="bar.close_ts",
        inputs=["minute.low"],
    ),
    FeatureDefinition(
        name="pm_volume_rotation",
        dtype="float64",
        description="Premarket cumulative volume / point-in-time float estimate",
        grain="minute",
        lookback="same_day",
        available_at="max(bar.close_ts,float.available_at)",
        inputs=["pm_volume", "float_shares"],
    ),
    FeatureDefinition(
        name="distance_to_pmh_pct",
        dtype="float64",
        description="Percent distance from current price to currently known PM high",
        grain="minute",
        lookback="same_day",
        available_at="bar.close_ts",
        inputs=["close", "pm_high"],
    ),
    FeatureDefinition(
        name="volume_ratio_1m_vs_20m_median",
        dtype="float64",
        description="Current 1m volume / trailing 20-bar median",
        grain="minute",
        lookback="20m",
        available_at="bar.close_ts",
        inputs=["minute.volume"],
    ),
    FeatureDefinition(
        name="jev_catalyst_strength",
        dtype="float64",
        description="Jev bounded score for catalyst materiality",
        grain="catalyst",
        lookback="latest available news/filings",
        available_at="source_publication_ts",
        inputs=["news", "filings"],
    ),
    FeatureDefinition(
        name="jev_dilution_risk",
        dtype="float64",
        description="Jev bounded score for near-term dilution risk",
        grain="fundamental",
        lookback="latest available filings",
        available_at="filing_publication_ts",
        inputs=["filings", "balance_sheet"],
    ),
]
