from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, computed_field, field_validator, model_validator


class FeatureRequest(BaseModel):
    """A deterministic point-in-time feature request.

    Jev/research code may request only registered feature names. The Feature Service
    remains responsible for availability checks, mathematics and provenance.
    """

    feature: str
    ticker: str
    as_of_utc: datetime
    params: dict[str, Any] = Field(default_factory=dict)
    timeframe: str = "1m"
    session_scope: Literal["extended", "premarket", "rth", "afterhours", "daily", "auto"] = "auto"
    universe_event_id: str | None = None
    requested_by: Literal["ui", "research_engine", "jev", "backtest", "test"] = "research_engine"

    @field_validator("as_of_utc")
    @classmethod
    def require_aware_as_of(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("as_of_utc must be timezone-aware")
        return value


class FeatureValue(BaseModel):
    feature: str
    ticker: str
    as_of_utc: datetime
    value: Any
    available_at_utc: datetime
    formula_version: str
    source_state_hash: str
    params: dict[str, Any] = Field(default_factory=dict)
    timeframe: str = "1m"
    session_scope: str = "auto"
    source: list[str] = Field(default_factory=list)
    cache_hit: bool = False
    quality_flags: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @computed_field
    @property
    def feature_name(self) -> str:
        return self.feature

    @model_validator(mode="after")
    def prohibit_future_availability(self):
        if self.available_at_utc > self.as_of_utc:
            raise ValueError("feature result is not point-in-time safe: available_at > as_of")
        return self
