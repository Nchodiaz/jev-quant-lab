from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from jev_quant_lab.analysis.conditional import ObservationAssembler, ResearchObservation
from jev_quant_lab.analysis.targets import TargetFactory
from jev_quant_lab.domain.feature_request import FeatureRequest
from jev_quant_lab.domain.universe import UniverseEvent
from jev_quant_lab.features.service import FeatureService


class MatrixFeatureSpec(BaseModel):
    name: str
    params: dict = Field(default_factory=dict)
    timeframe: str = "1m"
    session_scope: Literal[
        "extended", "premarket", "rth", "afterhours", "daily", "auto"
    ] = "auto"


class ObservationSkip(BaseModel):
    ticker: str
    trade_date: date
    anchor_ts_utc: datetime
    reason: str


class ObservationMatrixResult(BaseModel):
    observations: list[ResearchObservation]
    skipped: list[ObservationSkip]


class ObservationMatrixBuilder:
    """Join PIT feature snapshots to explicitly future target records."""

    def __init__(self, feature_service: FeatureService, target_factory: TargetFactory):
        self.feature_service = feature_service
        self.target_factory = target_factory

    def build(
        self,
        events: list[UniverseEvent],
        *,
        features: list[MatrixFeatureSpec],
        horizons_minutes: tuple[int, ...],
        target_names: tuple[str, ...],
    ) -> ObservationMatrixResult:
        if not features:
            raise ValueError("Observation matrix requires at least one feature")
        if not horizons_minutes or any(horizon < 1 for horizon in horizons_minutes):
            raise ValueError("Observation matrix horizons must be positive")
        if not target_names:
            raise ValueError("Observation matrix requires at least one target")

        observations: list[ResearchObservation] = []
        skipped: list[ObservationSkip] = []
        expected_targets = {
            f"{name}_{horizon}m"
            for name in target_names
            for horizon in horizons_minutes
        }
        for event in events:
            try:
                values = [
                    self.feature_service.compute(
                        FeatureRequest(
                            feature=feature.name,
                            ticker=event.ticker,
                            as_of_utc=event.first_executable_ts_utc,
                            params=feature.params,
                            timeframe=feature.timeframe,
                            session_scope=feature.session_scope,
                            universe_event_id=event.identity_id,
                            requested_by="research_engine",
                        )
                    )
                    for feature in features
                ]
                targets = [
                    target
                    for target in self.target_factory.for_event(
                        event, horizons_minutes=horizons_minutes
                    )
                    if target.target_name in target_names
                ]
                actual_targets = {
                    f"{target.target_name}_{target.horizon_minutes}m"
                    for target in targets
                }
                missing_targets = expected_targets - actual_targets
                if missing_targets:
                    raise ValueError(
                        f"incomplete_future_targets: {sorted(missing_targets)}"
                    )
                observations.append(
                    ObservationAssembler.from_values(event, values, targets)
                )
            except (KeyError, NotImplementedError, TypeError, ValueError) as exc:
                skipped.append(
                    ObservationSkip(
                        ticker=event.ticker,
                        trade_date=event.trade_date,
                        anchor_ts_utc=event.first_executable_ts_utc,
                        reason=str(exc),
                    )
                )
        return ObservationMatrixResult(observations=observations, skipped=skipped)
