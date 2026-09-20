from __future__ import annotations

import random
from collections import defaultdict
from statistics import mean
from typing import Any, Literal

from pydantic import BaseModel, Field

from jev_quant_lab.analysis.conditional import (
    CohortCondition,
    ConditionalCohortExplorer,
    ResearchObservation,
)
from jev_quant_lab.analysis.statistics import distribution_summary, percentile


class ResamplingConfig(BaseModel):
    iterations: int = Field(default=1_000, ge=100, le=20_000)
    confidence_level: float = Field(default=0.95, gt=0.5, lt=1.0)
    seed: int = 17
    cluster_by: Literal["month", "ticker"] = "month"


class ConditionalRobustnessAnalyzer:
    """Robustness checks for one frozen condition; never searches for a better one."""

    def evaluate(
        self,
        observations: list[ResearchObservation],
        *,
        outcome: str,
        conditions: list[CohortCondition],
        expected_direction: Literal["higher", "lower"],
        resampling: ResamplingConfig,
        time_slices: int = 3,
    ) -> dict[str, Any]:
        if time_slices < 2 or time_slices > 20:
            raise ValueError("time_slices must be between 2 and 20")
        eligible = [row for row in observations if outcome in row.outcomes]
        if not eligible:
            raise ValueError(f"Outcome is unavailable in every observation: {outcome}")
        observed = self._effect(eligible, outcome, conditions)
        if observed is None:
            raise ValueError("No observation matches the frozen conditions")
        bootstrap, bootstrap_warnings = self._cluster_bootstrap(
            eligible,
            outcome=outcome,
            conditions=conditions,
            expected_direction=expected_direction,
            config=resampling,
        )
        permutation, permutation_warnings = self._cluster_permutation(
            eligible,
            outcome=outcome,
            conditions=conditions,
            expected_direction=expected_direction,
            config=resampling,
            observed=observed,
        )
        temporal, temporal_warnings = self._temporal_slices(
            eligible,
            outcome=outcome,
            conditions=conditions,
            expected_direction=expected_direction,
            requested_slices=time_slices,
        )
        leave_month = self._leave_one_group_out(
            eligible,
            outcome=outcome,
            conditions=conditions,
            expected_direction=expected_direction,
            group_by="month",
        )
        leave_ticker = self._leave_one_group_out(
            eligible,
            outcome=outcome,
            conditions=conditions,
            expected_direction=expected_direction,
            group_by="ticker",
        )
        return {
            "outcome": outcome,
            "expected_direction": expected_direction,
            "observed_mean_delta_vs_baseline": observed,
            "cluster_bootstrap": bootstrap,
            "cluster_permutation": permutation,
            "temporal_slices": temporal,
            "leave_one_month_out": leave_month,
            "leave_one_ticker_out": leave_ticker,
            "warnings": [
                *bootstrap_warnings,
                *permutation_warnings,
                *temporal_warnings,
            ],
            "inferential_note": (
                "Bootstrap intervals describe the frozen condition. The permutation "
                "p-values test within-cluster label exchangeability under the declared "
                "scheme; family-level correction is required and does not authorize "
                "parameter selection."
            ),
            "formula_version": "conditional_robustness_v2",
        }

    def _cluster_bootstrap(
        self,
        rows: list[ResearchObservation],
        *,
        outcome: str,
        conditions: list[CohortCondition],
        expected_direction: str,
        config: ResamplingConfig,
    ) -> tuple[dict[str, Any], list[str]]:
        groups = self._groups(rows, config.cluster_by)
        warnings = []
        if len(groups) < 2:
            warnings.append(
                f"Cluster bootstrap unavailable: fewer than two {config.cluster_by} clusters."
            )
            return {
                "cluster_by": config.cluster_by,
                "cluster_count": len(groups),
                "iterations_requested": config.iterations,
                "iterations_successful": 0,
                "confidence_level": config.confidence_level,
                "ci_lower": None,
                "ci_upper": None,
                "direction_stability_pct": None,
                "effect_distribution": distribution_summary([]),
            }, warnings
        generator = random.Random(config.seed)
        keys = sorted(groups)
        effects = []
        for _ in range(config.iterations):
            sampled = [generator.choice(keys) for _ in keys]
            resampled = [row for key in sampled for row in groups[key]]
            effect = self._effect(resampled, outcome, conditions)
            if effect is not None:
                effects.append(effect)
        ordered = sorted(effects)
        tail = (1.0 - config.confidence_level) / 2.0
        stability = (
            100.0
            * sum(self._direction_agrees(value, expected_direction) for value in effects)
            / len(effects)
            if effects
            else None
        )
        if len(effects) < config.iterations * 0.8:
            warnings.append(
                "Fewer than 80% of bootstrap draws contained a matched observation."
            )
        return {
            "cluster_by": config.cluster_by,
            "cluster_count": len(groups),
            "iterations_requested": config.iterations,
            "iterations_successful": len(effects),
            "confidence_level": config.confidence_level,
            "ci_lower": percentile(ordered, tail * 100.0),
            "ci_upper": percentile(ordered, (1.0 - tail) * 100.0),
            "direction_stability_pct": stability,
            "effect_distribution": distribution_summary(effects),
            "seed": config.seed,
        }, warnings

    def _cluster_permutation(
        self,
        rows: list[ResearchObservation],
        *,
        outcome: str,
        conditions: list[CohortCondition],
        expected_direction: str,
        config: ResamplingConfig,
        observed: float,
    ) -> tuple[dict[str, Any], list[str]]:
        """Shuffle frozen match labels within clusters to form an empirical null."""
        groups = self._groups(rows, config.cluster_by)
        warnings = []
        base = {
            "cluster_by": config.cluster_by,
            "cluster_count": len(groups),
            "iterations_requested": config.iterations,
            "iterations_successful": 0,
            "directional_p_value": None,
            "two_sided_p_value": None,
            "null_effect_distribution": distribution_summary([]),
            "seed": config.seed,
            "exchangeability_assumption": "condition labels are exchangeable within clusters",
        }
        if len(groups) < 2:
            warnings.append(
                f"Cluster permutation unavailable: fewer than two {config.cluster_by} clusters."
            )
            return base, warnings

        grouped = []
        permutable_groups = 0
        for key in sorted(groups):
            group = groups[key]
            outcomes = [float(row.outcomes[outcome]) for row in group]
            labels = [self._is_match(row, conditions) for row in group]
            if any(labels) and not all(labels):
                permutable_groups += 1
            grouped.append((outcomes, labels))
        if permutable_groups == 0:
            warnings.append(
                "Cluster permutation unavailable: every cluster has a constant match label."
            )
            return base, warnings

        generator = random.Random(config.seed + 1_000_003)
        baseline = mean(
            value for outcomes, _ in grouped for value in outcomes
        )
        null_effects = []
        for _ in range(config.iterations):
            matched = []
            for outcomes, labels in grouped:
                shuffled = labels.copy()
                generator.shuffle(shuffled)
                matched.extend(
                    value for value, selected in zip(outcomes, shuffled) if selected
                )
            if matched:
                null_effects.append(mean(matched) - baseline)
        if not null_effects:
            warnings.append("Cluster permutation produced no successful iteration.")
            return base, warnings

        if expected_direction == "higher":
            extreme_directional = sum(value >= observed for value in null_effects)
        else:
            extreme_directional = sum(value <= observed for value in null_effects)
        extreme_two_sided = sum(
            abs(value) >= abs(observed) for value in null_effects
        )
        denominator = len(null_effects) + 1
        return {
            **base,
            "iterations_successful": len(null_effects),
            "directional_p_value": (extreme_directional + 1) / denominator,
            "two_sided_p_value": (extreme_two_sided + 1) / denominator,
            "null_effect_distribution": distribution_summary(null_effects),
            "permutable_cluster_count": permutable_groups,
        }, warnings

    def _temporal_slices(
        self,
        rows: list[ResearchObservation],
        *,
        outcome: str,
        conditions: list[CohortCondition],
        expected_direction: str,
        requested_slices: int,
    ) -> tuple[dict[str, Any], list[str]]:
        dates = sorted({row.trade_date for row in rows})
        warnings = []
        if len(dates) < 2:
            warnings.append("Temporal stability unavailable: fewer than two trade dates.")
        slice_count = min(requested_slices, len(dates))
        date_slices = self._split_ordered(dates, slice_count) if slice_count else []
        output = []
        valid_effects = []
        for index, date_slice in enumerate(date_slices, start=1):
            selected = [row for row in rows if row.trade_date in date_slice]
            effect = self._effect(selected, outcome, conditions)
            matched_n = sum(self._is_match(row, conditions) for row in selected)
            if effect is not None:
                valid_effects.append(effect)
            output.append(
                {
                    "slice": index,
                    "start_date": date_slice[0].isoformat(),
                    "end_date": date_slice[-1].isoformat(),
                    "observation_count": len(selected),
                    "matched_count": matched_n,
                    "mean_delta_vs_baseline": effect,
                    "direction_agrees": (
                        self._direction_agrees(effect, expected_direction)
                        if effect is not None
                        else None
                    ),
                }
            )
        return {
            "requested_slices": requested_slices,
            "actual_slices": slice_count,
            "valid_effect_slices": len(valid_effects),
            "direction_stability_pct": (
                100.0
                * sum(
                    self._direction_agrees(value, expected_direction)
                    for value in valid_effects
                )
                / len(valid_effects)
                if valid_effects
                else None
            ),
            "effect_summary": distribution_summary(valid_effects),
            "slices": output,
        }, warnings

    def _leave_one_group_out(
        self,
        rows: list[ResearchObservation],
        *,
        outcome: str,
        conditions: list[CohortCondition],
        expected_direction: str,
        group_by: Literal["month", "ticker"],
    ) -> dict[str, Any]:
        groups = self._groups(rows, group_by)
        effects = []
        details = []
        if len(groups) < 2:
            return {
                "group_by": group_by,
                "group_count": len(groups),
                "effect_summary": distribution_summary([]),
                "direction_stability_pct": None,
                "exclusions": [],
            }
        for excluded in sorted(groups):
            selected = [row for key, group in groups.items() if key != excluded for row in group]
            effect = self._effect(selected, outcome, conditions)
            if effect is not None:
                effects.append(effect)
            details.append(
                {
                    "excluded_group": excluded,
                    "remaining_observations": len(selected),
                    "mean_delta_vs_baseline": effect,
                }
            )
        return {
            "group_by": group_by,
            "group_count": len(groups),
            "effect_summary": distribution_summary(effects),
            "direction_stability_pct": (
                100.0
                * sum(
                    self._direction_agrees(value, expected_direction) for value in effects
                )
                / len(effects)
                if effects
                else None
            ),
            "exclusions": details,
        }

    @staticmethod
    def _effect(
        rows: list[ResearchObservation],
        outcome: str,
        conditions: list[CohortCondition],
    ) -> float | None:
        baseline = [float(row.outcomes[outcome]) for row in rows if outcome in row.outcomes]
        matched = [
            float(row.outcomes[outcome])
            for row in rows
            if outcome in row.outcomes
            and ConditionalRobustnessAnalyzer._is_match(row, conditions)
        ]
        if not baseline or not matched:
            return None
        return mean(matched) - mean(baseline)

    @staticmethod
    def _is_match(
        row: ResearchObservation, conditions: list[CohortCondition]
    ) -> bool:
        return all(ConditionalCohortExplorer.matches(row, condition) for condition in conditions)

    @staticmethod
    def _groups(
        rows: list[ResearchObservation], group_by: str
    ) -> dict[str, list[ResearchObservation]]:
        groups: dict[str, list[ResearchObservation]] = defaultdict(list)
        for row in rows:
            key = row.trade_date.strftime("%Y-%m") if group_by == "month" else row.ticker
            groups[key].append(row)
        return dict(groups)

    @staticmethod
    def _split_ordered(values: list, parts: int) -> list[list]:
        quotient, remainder = divmod(len(values), parts)
        output = []
        start = 0
        for index in range(parts):
            size = quotient + (1 if index < remainder else 0)
            output.append(values[start : start + size])
            start += size
        return output

    @staticmethod
    def _direction_agrees(value: float, expected_direction: str) -> bool:
        return value > 0 if expected_direction == "higher" else value < 0
