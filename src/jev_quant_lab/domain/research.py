from enum import Enum

from pydantic import BaseModel, Field


class StrategyTemplate(str, Enum):
    BREAKOUT = "breakout"
    BREAKDOWN = "breakdown"
    RECLAIM = "reclaim"
    REJECTION = "rejection"
    MOMENTUM = "momentum"
    MEAN_REVERSION = "mean_reversion"
    FADE = "fade"
    TIME_WINDOW = "time_window"


class ResearchHypothesis(BaseModel):
    id: str
    universe_name: str
    template: StrategyTemplate
    side: str
    feature_families: list[str]
    rationale_code: str
    parent_experiment_ids: list[str] = Field(default_factory=list)
    status: str = "proposed"


class ExperimentResult(BaseModel):
    experiment_id: str
    hypothesis_id: str
    strategy_name: str
    sample: str
    trades: int
    win_rate: float
    profit_factor: float
    expectancy_r: float
    max_drawdown_r: float
    stability_score: float | None = None
    notes: list[str] = Field(default_factory=list)
