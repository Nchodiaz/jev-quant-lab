from __future__ import annotations

from datetime import date, datetime, time
from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator


class SharedUniverseFilters(BaseModel):
    security_types: list[str] = Field(default_factory=lambda: ["CS", "ADR"])
    exchanges: list[str] = Field(default_factory=lambda: ["XNAS", "XNYS", "XASE"])
    min_price: float = 0.30
    max_price: float = 20.0
    min_market_cap: float | None = None
    max_market_cap: float | None = 200_000_000
    market_cap_upper_operator: Literal["lt", "lte"] = "lt"
    active_only: bool = False


class RunnerFilters(SharedUniverseFilters):
    mode: Literal["runner"] = "runner"
    min_move_from_prev_close_pct: float = 20.0
    min_cumulative_volume: int = 1_000_000
    cumulative_volume_operator: Literal["gt", "gte"] = "gt"
    scan_start_et: time = time(4, 0)
    scan_end_et: time = time(20, 0)
    qualification_price_field: Literal["high", "close"] = "high"


class GapperFilters(SharedUniverseFilters):
    mode: Literal["gapper"] = "gapper"
    gap_direction: Literal["positive", "negative", "both"] = "positive"
    min_rth_open_gap_pct: float = 20.0
    min_preopen_cumulative_volume: int = 1_000_000
    preopen_volume_operator: Literal["gt", "gte"] = "gt"
    premarket_start_et: time = time(4, 0)
    rth_open_et: time = time(9, 30)


UniverseFilters = Annotated[RunnerFilters | GapperFilters, Field(discriminator="mode")]


class RunnerPolicy(BaseModel):
    mode: Literal["runner"] = "runner"
    membership: Literal["first_qualification_sticky", "dynamic"] = "first_qualification_sticky"
    source_resolution: Literal["1m", "tick"] = "1m"
    minute_bar_eligibility_rule: Literal["completed_bar_end"] = "completed_bar_end"
    strategy_may_trade_before_eligibility: bool = False


class GapperPolicy(BaseModel):
    mode: Literal["gapper"] = "gapper"
    membership: Literal["rth_open_sticky"] = "rth_open_sticky"
    source_resolution: Literal["1m", "tick"] = "1m"
    official_open_definition: Literal["first_rth_trade"] = "first_rth_trade"
    strategy_may_trade_before_eligibility: bool = False
    minute_backtest_first_signal_rule: Literal["next_executable_timestamp"] = "next_executable_timestamp"


UniversePolicy = Annotated[RunnerPolicy | GapperPolicy, Field(discriminator="mode")]


class MetadataPolicy(BaseModel):
    point_in_time: bool = True
    allow_missing_market_cap: bool = False
    max_market_cap_age_days: int | None = None

    @model_validator(mode="after")
    def validate_age(self):
        if self.max_market_cap_age_days is not None and self.max_market_cap_age_days < 0:
            raise ValueError("max_market_cap_age_days must be >= 0")
        return self


class UniverseSpec(BaseModel):
    name: str
    start_date: date
    end_date: date
    kind: Literal["runner_events", "gapper_events"] = "runner_events"
    filters: UniverseFilters = Field(default_factory=RunnerFilters)
    policy: UniversePolicy = Field(default_factory=RunnerPolicy)
    metadata_policy: MetadataPolicy = Field(default_factory=MetadataPolicy)

    @model_validator(mode="after")
    def validate_spec(self):
        if self.end_date < self.start_date:
            raise ValueError("end_date must be >= start_date")
        if self.filters.min_price <= 0 or self.filters.max_price <= self.filters.min_price:
            raise ValueError("price range must satisfy 0 < min_price < max_price")
        if self.filters.max_market_cap is not None and self.filters.max_market_cap <= 0:
            raise ValueError("max_market_cap must be > 0 when set")
        if self.policy.strategy_may_trade_before_eligibility:
            raise ValueError("strategy_may_trade_before_eligibility must remain false")

        if self.kind == "runner_events":
            if not isinstance(self.filters, RunnerFilters) or not isinstance(self.policy, RunnerPolicy):
                raise ValueError("runner_events requires runner filters and runner policy")
            if self.filters.scan_end_et <= self.filters.scan_start_et:
                raise ValueError("scan_end_et must be after scan_start_et")
            if self.filters.min_move_from_prev_close_pct <= 0:
                raise ValueError("min_move_from_prev_close_pct must be > 0")
            if self.filters.min_cumulative_volume < 0:
                raise ValueError("min_cumulative_volume must be >= 0")
        else:
            if not isinstance(self.filters, GapperFilters) or not isinstance(self.policy, GapperPolicy):
                raise ValueError("gapper_events requires gapper filters and gapper policy")
            if self.filters.min_rth_open_gap_pct <= 0:
                raise ValueError("min_rth_open_gap_pct must be > 0")
            if self.filters.min_preopen_cumulative_volume < 0:
                raise ValueError("min_preopen_cumulative_volume must be >= 0")
            if self.filters.rth_open_et <= self.filters.premarket_start_et:
                raise ValueError("rth_open_et must be after premarket_start_et")
        return self


class UniverseEvent(BaseModel):
    universe_kind: Literal["runner_events", "gapper_events"]
    ticker: str
    trade_date: date
    eligibility_ts_utc: datetime
    first_executable_ts_utc: datetime
    eligibility_reason: str
    prev_regular_close: float
    qualification_price: float
    market_cap_asof: float | None = None
    market_cap_available_at_utc: datetime | None = None
    cumulative_volume_at_eligibility: int | None = None
    security_type: str | None = None
    primary_exchange: str | None = None
    identity_id: str | None = None
    source: Literal["massive", "demo"] = "massive"

    # Runner-only audit fields.
    move_from_prev_close_pct_at_eligibility: float | None = None
    session_peak_move_pct_so_far: float | None = None
    first_move_threshold_ts_utc: datetime | None = None
    first_volume_threshold_ts_utc: datetime | None = None

    # Gapper-only audit fields.
    official_rth_open: float | None = None
    official_rth_gap_pct: float | None = None
    preopen_cumulative_volume: int | None = None
    data_quality_flags: list[str] = Field(default_factory=list)

    def is_member_at(self, as_of_utc: datetime) -> bool:
        return as_of_utc >= self.eligibility_ts_utc
