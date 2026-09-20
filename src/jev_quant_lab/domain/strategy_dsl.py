from datetime import date, time
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


class Side(str, Enum):
    LONG = "long"
    SHORT = "short"


class Operator(str, Enum):
    GT = "gt"
    GTE = "gte"
    LT = "lt"
    LTE = "lte"
    EQ = "eq"
    NE = "ne"
    BETWEEN = "between"
    IN = "in"


class Condition(BaseModel):
    feature: str
    op: Operator
    value: Any


class TimeWindow(BaseModel):
    start_et: time
    end_et: time


class Trigger(BaseModel):
    kind: Literal[
        "cross_above", "cross_below", "close_above", "close_below",
        "reclaim", "reject", "breakout", "breakdown"
    ]
    lhs: str
    rhs: str | float
    confirmation: list[Condition] = Field(default_factory=list)


class EntrySpec(BaseModel):
    window: TimeWindow
    all: list[Condition] = Field(default_factory=list)
    any: list[Condition] = Field(default_factory=list)
    trigger: Trigger
    price: Literal["signal_close", "next_bar_open"] = "next_bar_open"


class StopSpec(BaseModel):
    kind: Literal["percent", "atr", "structure", "fixed_cents"]
    value: float | str


class TargetSpec(BaseModel):
    kind: Literal["percent", "rr", "structure", "fixed_cents"]
    value: float | str


class ExitSpec(BaseModel):
    stop: StopSpec
    target: TargetSpec
    time_exit_et: time | None = None
    conditions: list[Condition] = Field(default_factory=list)


class ExecutionSpec(BaseModel):
    slippage_bps: float = 0.0
    commission_per_share: float = 0.0
    locate_cost_per_share: float = 0.0
    max_position_usd: float = 10_000
    same_bar_policy: Literal["stop_first", "target_first", "worst_case", "skip"] = "worst_case"


class ValidationSpec(BaseModel):
    min_trades: int = 100
    discovery_start: date
    discovery_end: date
    validation_start: date
    validation_end: date
    holdout_start: date
    holdout_end: date

    @model_validator(mode="after")
    def chronological(self):
        if not (
            self.discovery_start <= self.discovery_end < self.validation_start
            <= self.validation_end < self.holdout_start <= self.holdout_end
        ):
            raise ValueError("validation periods must be ordered and non-overlapping")
        return self


class StrategySpec(BaseModel):
    name: str
    version: int = 1
    universe: str
    side: Side
    entry: EntrySpec
    exit: ExitSpec
    execution: ExecutionSpec = Field(default_factory=ExecutionSpec)
    validation: ValidationSpec
    tags: list[str] = Field(default_factory=list)
