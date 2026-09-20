from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from jev_quant_lab.analysis.statistics import distribution_summary
from jev_quant_lab.analysis.targets import TargetValue
from jev_quant_lab.domain.feature_request import FeatureValue
from jev_quant_lab.domain.universe import UniverseEvent


def _is_scalar(value: Any) -> bool:
    return isinstance(value, (bool, int, float, str)) and not (
        isinstance(value, float) and not math.isfinite(value)
    )


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


class ResearchObservation(BaseModel):
    identity_id: str
    ticker: str
    trade_date: date
    anchor_ts_utc: datetime
    features: dict[str, Any] = Field(default_factory=dict)
    feature_available_at_utc: dict[str, datetime] = Field(default_factory=dict)
    feature_formula_versions: dict[str, str] = Field(default_factory=dict)
    outcomes: dict[str, float] = Field(default_factory=dict)
    outcome_available_at_utc: dict[str, datetime] = Field(default_factory=dict)
    outcome_formula_versions: dict[str, str] = Field(default_factory=dict)

    @field_validator("anchor_ts_utc")
    @classmethod
    def require_aware_anchor(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("anchor_ts_utc must be timezone-aware")
        return value

    @model_validator(mode="after")
    def validate_temporal_boundary(self):
        if set(self.features) != set(self.feature_available_at_utc):
            raise ValueError("Every feature requires one availability timestamp")
        if set(self.features) != set(self.feature_formula_versions):
            raise ValueError("Every feature requires one formula version")
        if set(self.outcomes) != set(self.outcome_available_at_utc):
            raise ValueError("Every outcome requires one availability timestamp")
        if set(self.outcomes) != set(self.outcome_formula_versions):
            raise ValueError("Every outcome requires one formula version")
        for name, value in self.features.items():
            if not _is_scalar(value):
                raise ValueError(f"Conditional feature must be scalar: {name}")
            available_at = self.feature_available_at_utc[name]
            if available_at.tzinfo is None or available_at.utcoffset() is None:
                raise ValueError(f"Feature availability must be timezone-aware: {name}")
            if available_at > self.anchor_ts_utc:
                raise ValueError(f"Feature is not PIT at the observation anchor: {name}")
        for name, value in self.outcomes.items():
            if not _is_number(value) or not math.isfinite(float(value)):
                raise ValueError(f"Conditional outcome must be a finite number: {name}")
            available_at = self.outcome_available_at_utc[name]
            if available_at.tzinfo is None or available_at.utcoffset() is None:
                raise ValueError(f"Outcome availability must be timezone-aware: {name}")
            if available_at <= self.anchor_ts_utc:
                raise ValueError(f"Outcome is not strictly future to the anchor: {name}")
        return self


class CohortCondition(BaseModel):
    feature: str
    operator: Literal["lt", "lte", "gt", "gte", "eq", "ne", "between"]
    value: Any
    second_value: Any | None = None

    @model_validator(mode="after")
    def validate_condition(self):
        if not _is_scalar(self.value):
            raise ValueError("Condition value must be scalar")
        if self.operator == "between":
            if not _is_number(self.value) or not _is_number(self.second_value):
                raise ValueError("between requires two numeric bounds")
            if float(self.second_value) < float(self.value):
                raise ValueError("between upper bound must be >= lower bound")
        elif self.second_value is not None:
            raise ValueError("second_value is only valid for between")
        return self


class ObservationAssembler:
    @staticmethod
    def from_values(
        event: UniverseEvent,
        features: list[FeatureValue],
        targets: list[TargetValue],
    ) -> ResearchObservation:
        anchor = event.first_executable_ts_utc
        feature_values: dict[str, Any] = {}
        feature_times: dict[str, datetime] = {}
        feature_versions: dict[str, str] = {}
        for feature in features:
            if feature.ticker.upper() != event.ticker.upper():
                raise ValueError("Feature ticker does not match universe event")
            if feature.as_of_utc > anchor:
                raise ValueError("Feature as_of is after the observation anchor")
            if feature.feature in feature_values:
                raise ValueError(f"Duplicate feature in observation: {feature.feature}")
            feature_values[feature.feature] = feature.value
            feature_times[feature.feature] = feature.available_at_utc
            feature_versions[feature.feature] = feature.formula_version

        outcome_values: dict[str, float] = {}
        outcome_times: dict[str, datetime] = {}
        outcome_versions: dict[str, str] = {}
        for target in targets:
            if target.ticker.upper() != event.ticker.upper():
                raise ValueError("Target ticker does not match universe event")
            if target.trade_date != event.trade_date.isoformat():
                raise ValueError("Target trade date does not match universe event")
            if target.identity_id != (event.identity_id or event.ticker):
                raise ValueError("Target identity does not match universe event")
            if target.anchor_ts_utc != anchor:
                raise ValueError("Target anchor does not match universe event")
            name = f"{target.target_name}_{target.horizon_minutes}m"
            if name in outcome_values:
                raise ValueError(f"Duplicate outcome in observation: {name}")
            outcome_values[name] = target.value
            outcome_times[name] = target.outcome_available_at_utc
            outcome_versions[name] = target.formula_version

        return ResearchObservation(
            identity_id=event.identity_id or event.ticker,
            ticker=event.ticker,
            trade_date=event.trade_date,
            anchor_ts_utc=anchor,
            features=feature_values,
            feature_available_at_utc=feature_times,
            feature_formula_versions=feature_versions,
            outcomes=outcome_values,
            outcome_available_at_utc=outcome_times,
            outcome_formula_versions=outcome_versions,
        )


class ConditionalCohortExplorer:
    def compare(
        self,
        observations: list[ResearchObservation],
        *,
        outcome: str,
        conditions: list[CohortCondition],
        minimum_sample: int = 20,
    ) -> dict[str, Any]:
        if not observations:
            raise ValueError("Conditional analysis requires observations")
        if not conditions:
            raise ValueError("Conditional analysis requires at least one condition")
        if minimum_sample < 1:
            raise ValueError("minimum_sample must be >= 1")
        baseline = [row for row in observations if outcome in row.outcomes]
        if not baseline:
            raise ValueError(f"Outcome is unavailable in every observation: {outcome}")
        missing_feature_count = sum(
            any(condition.feature not in row.features for condition in conditions)
            for row in baseline
        )
        matched = [
            row
            for row in baseline
            if all(self.matches(row, condition) for condition in conditions)
        ]
        unmatched = [row for row in baseline if row not in matched]
        baseline_stats = distribution_summary(
            [float(row.outcomes[outcome]) for row in baseline]
        )
        matched_stats = distribution_summary(
            [float(row.outcomes[outcome]) for row in matched]
        )
        unmatched_stats = distribution_summary(
            [float(row.outcomes[outcome]) for row in unmatched]
        )
        matched_outcomes = [float(row.outcomes[outcome]) for row in matched]
        condition_payload = [condition.model_dump(mode="json") for condition in conditions]
        observation_payload = [row.model_dump(mode="json") for row in observations]
        return {
            "outcome": outcome,
            "conditions": condition_payload,
            "baseline": baseline_stats,
            "matched": matched_stats,
            "unmatched": unmatched_stats,
            "coverage_pct": 100.0 * len(matched) / len(baseline),
            "missing_feature_count": missing_feature_count,
            "meets_minimum_sample": len(matched) >= minimum_sample,
            "mean_delta_vs_baseline": self._delta(matched_stats, baseline_stats, "mean"),
            "median_delta_vs_baseline": self._delta(
                matched_stats, baseline_stats, "median"
            ),
            "concentration": self._concentration(matched, matched_outcomes),
            "condition_hash": self._hash(condition_payload),
            "observations_hash": self._hash(observation_payload),
            "formula_version": "conditional_cohort_v1",
        }

    @staticmethod
    def matches(row: ResearchObservation, condition: CohortCondition) -> bool:
        if condition.feature not in row.features:
            return False
        actual = row.features[condition.feature]
        expected = condition.value
        if condition.operator in {"lt", "lte", "gt", "gte", "between"}:
            if not _is_number(actual) or not _is_number(expected):
                return False
            if condition.operator == "lt":
                return float(actual) < float(expected)
            if condition.operator == "lte":
                return float(actual) <= float(expected)
            if condition.operator == "gt":
                return float(actual) > float(expected)
            if condition.operator == "gte":
                return float(actual) >= float(expected)
            return float(expected) <= float(actual) <= float(condition.second_value)
        if condition.operator == "eq":
            return actual == expected
        return actual != expected

    @staticmethod
    def _delta(matched: dict, baseline: dict, key: str) -> float | None:
        if matched[key] is None or baseline[key] is None:
            return None
        return float(matched[key]) - float(baseline[key])

    @staticmethod
    def _concentration(
        matched: list[ResearchObservation], outcomes: list[float]
    ) -> dict[str, Any]:
        if not matched:
            return {
                "unique_tickers": 0,
                "top_ticker_observation_share_pct": None,
                "unique_months": 0,
                "top_month_observation_share_pct": None,
                "top_absolute_outcome_contribution_pct": None,
                "mean_without_largest_winner": None,
            }
        ticker_counts = Counter(row.ticker for row in matched)
        month_counts = Counter(row.trade_date.strftime("%Y-%m") for row in matched)
        absolute_total = sum(abs(value) for value in outcomes)
        without_largest = list(outcomes)
        if without_largest:
            without_largest.remove(max(without_largest))
        return {
            "unique_tickers": len(ticker_counts),
            "top_ticker_observation_share_pct": (
                100.0 * max(ticker_counts.values()) / len(matched)
            ),
            "unique_months": len(month_counts),
            "top_month_observation_share_pct": (
                100.0 * max(month_counts.values()) / len(matched)
            ),
            "top_absolute_outcome_contribution_pct": (
                100.0 * max(abs(value) for value in outcomes) / absolute_total
                if absolute_total
                else None
            ),
            "mean_without_largest_winner": (
                sum(without_largest) / len(without_largest)
                if without_largest
                else None
            ),
        }

    @staticmethod
    def _hash(payload: Any) -> str:
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
