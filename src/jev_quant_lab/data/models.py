from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


def _require_aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamps must be timezone-aware")
    return value


class MinuteBar(BaseModel):
    ticker: str
    window_start_utc: datetime
    window_end_utc: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int
    transactions: int | None = None
    source: str = "massive"
    source_file: str | None = None
    adjusted: bool = False

    _aware_start = field_validator("window_start_utc")(_require_aware)
    _aware_end = field_validator("window_end_utc")(_require_aware)

    @field_validator("ticker")
    @classmethod
    def normalize_ticker(cls, value: str) -> str:
        return value.strip().upper()

    @model_validator(mode="after")
    def validate_bar(self):
        if self.window_end_utc <= self.window_start_utc:
            raise ValueError("window_end_utc must follow window_start_utc")
        if self.volume < 0:
            raise ValueError("volume must be non-negative")
        if min(self.open, self.high, self.low, self.close) <= 0:
            raise ValueError("OHLC prices must be positive")
        if self.high < max(self.open, self.close, self.low):
            raise ValueError("high is inconsistent with OHLC")
        if self.low > min(self.open, self.close, self.high):
            raise ValueError("low is inconsistent with OHLC")
        return self


class DailyBar(BaseModel):
    ticker: str
    trade_date: date
    open: float
    high: float
    low: float
    close: float
    volume: int
    source: str = "massive"
    adjusted: bool = False

    @field_validator("ticker")
    @classmethod
    def normalize_ticker(cls, value: str) -> str:
        return value.strip().upper()


class ReferenceSnapshot(BaseModel):
    ticker: str
    as_of_date: date
    available_from_utc: datetime
    source: str = "massive_ticker_details"
    market_cap: float | None = None
    shares_outstanding: float | None = None
    weighted_shares_outstanding: float | None = None
    float_shares: float | None = None
    primary_exchange: str | None = None
    security_type: str | None = None
    country: str | None = None
    sector: str | None = None
    industry: str | None = None
    cik: str | None = None
    composite_figi: str | None = None
    share_class_figi: str | None = None
    list_date: date | None = None
    stale: bool = False
    quality_flags: list[str] = Field(default_factory=list)

    _aware_available = field_validator("available_from_utc")(_require_aware)

    @field_validator("ticker")
    @classmethod
    def normalize_ticker(cls, value: str) -> str:
        return value.strip().upper()

    def age_days_at(self, as_of_utc: datetime) -> int:
        return (as_of_utc.date() - self.as_of_date).days

    def is_stale_at(self, as_of_utc: datetime, max_age_days: int | None) -> bool:
        return self.stale or (
            max_age_days is not None and self.age_days_at(as_of_utc) > max_age_days
        )


class FundamentalFact(BaseModel):
    ticker: str
    metric: str
    value: float | int | str | None
    source: str
    filing_date: date
    available_from_utc: datetime
    valid_from: date | None = None
    valid_to: date | None = None
    source_period: str | None = None
    stale: bool = False
    quality_flags: list[str] = Field(default_factory=list)

    _aware_available = field_validator("available_from_utc")(_require_aware)

    @field_validator("ticker")
    @classmethod
    def normalize_ticker(cls, value: str) -> str:
        return value.strip().upper()

    @model_validator(mode="after")
    def validate_validity(self):
        if self.valid_from and self.valid_to and self.valid_to < self.valid_from:
            raise ValueError("valid_to must be >= valid_from")
        return self


class FloatSnapshot(BaseModel):
    ticker: str
    as_of_date: date
    available_from_utc: datetime
    float_shares: float
    source: str
    stale: bool = False
    quality_flags: list[str] = Field(default_factory=list)

    _aware_available = field_validator("available_from_utc")(_require_aware)

    @field_validator("ticker")
    @classmethod
    def normalize_ticker(cls, value: str) -> str:
        return value.strip().upper()

    @model_validator(mode="after")
    def validate_float(self):
        if self.float_shares <= 0:
            raise ValueError("float_shares must be positive")
        return self


class CorporateAction(BaseModel):
    ticker: str
    action_type: Literal["split", "reverse_split"]
    execution_date: date
    split_from: float
    split_to: float
    source: str = "massive_splits"

    @field_validator("ticker")
    @classmethod
    def normalize_ticker(cls, value: str) -> str:
        return value.strip().upper()

    @model_validator(mode="after")
    def validate_ratio(self):
        if self.split_from <= 0 or self.split_to <= 0:
            raise ValueError("split ratio components must be positive")
        return self

    @property
    def historical_price_adjustment_factor(self) -> float:
        """Convert a pre-action price into the post-action share basis."""
        return self.split_from / self.split_to


class IdentityLink(BaseModel):
    identity_id: str
    ticker: str
    valid_from: date
    valid_to: date | None = None
    available_from_utc: datetime
    source: str
    cik: str | None = None
    composite_figi: str | None = None
    share_class_figi: str | None = None
    event_type: Literal["listing", "ticker_change", "reference_snapshot", "manual"]

    _aware_available = field_validator("available_from_utc")(_require_aware)

    @field_validator("ticker")
    @classmethod
    def normalize_ticker(cls, value: str) -> str:
        return value.strip().upper()

    @model_validator(mode="after")
    def validate_validity(self):
        if self.valid_to is not None and self.valid_to < self.valid_from:
            raise ValueError("identity valid_to must be >= valid_from")
        return self
