from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from jev_quant_lab.analysis.statistics import distribution_summary
from jev_quant_lab.data.storage import LocalStore


class ExperimentDiagnostics:
    """Descriptive selection-risk diagnostics; this does not manufacture p-values."""

    def __init__(self, store: LocalStore):
        self.store = store

    def report(
        self, *, partition: str, nominal_alpha: float = 0.05
    ) -> dict[str, Any]:
        if partition not in {"discovery", "validation", "final_holdout"}:
            raise ValueError(f"Unknown research partition: {partition}")
        if not 0.0 < nominal_alpha < 1.0:
            raise ValueError("nominal_alpha must be between 0 and 1")
        rows = self._records(partition)
        total = len(rows)
        status_counts = Counter(row[5] for row in rows)
        definition_counts = Counter(row[3] for row in rows)
        feature_counts: Counter[str] = Counter()
        outcome_counts: Counter[str] = Counter()
        kind_counts: Counter[str] = Counter()
        effects: list[float] = []
        matched_samples: list[float] = []
        minimum_sample_failures = 0
        concentration_failures = 0
        robustness_count = 0
        unavailable_bootstrap_count = 0
        direction_unstable_count = 0
        temporal_unstable_count = 0
        baseline_completed_count = 0
        baseline_outperformance_count = 0
        baseline_underperformance_count = 0
        unreadable: list[str] = []
        effect_rows: list[dict[str, Any]] = []
        resampling_tests: list[dict[str, Any]] = []

        for experiment_id, _, kind, _, definition_path, status, event_path in rows:
            kind_counts[kind] += 1
            try:
                definition = json.loads(Path(definition_path).read_text(encoding="utf-8"))
                for feature in {item["name"] for item in definition.get("features", [])}:
                    feature_counts[feature] += 1
                for outcome in {
                    f"{item['name']}_{item['horizon_minutes']}m"
                    for item in definition.get("outcomes", [])
                }:
                    outcome_counts[outcome] += 1
                event = json.loads(Path(event_path).read_text(encoding="utf-8"))
            except (KeyError, json.JSONDecodeError, OSError, TypeError):
                unreadable.append(experiment_id)
                continue
            result = event.get("result") or {}
            if status != "completed":
                continue
            if kind in {"baseline_regression", "baseline_classification"}:
                baseline_completed_count += 1
                aggregate = result.get("aggregate") or {}
                if kind == "baseline_regression":
                    outperformed = self._above(aggregate.get("mae_improvement"), 0.0)
                else:
                    model_loss = aggregate.get("model_log_loss")
                    dummy_loss = aggregate.get("dummy_log_loss")
                    outperformed = (
                        isinstance(model_loss, (int, float))
                        and isinstance(dummy_loss, (int, float))
                        and model_loss < dummy_loss
                    )
                if outperformed:
                    baseline_outperformance_count += 1
                else:
                    baseline_underperformance_count += 1
            effect = result.get("mean_delta_vs_baseline")
            matched_n = (result.get("matched") or {}).get("n")
            if isinstance(effect, (int, float)):
                effects.append(float(effect))
                effect_rows.append(
                    {
                        "experiment_id": experiment_id,
                        "mean_delta_vs_baseline": float(effect),
                        "matched_n": matched_n,
                    }
                )
            if isinstance(matched_n, (int, float)):
                matched_samples.append(float(matched_n))
            if result.get("meets_minimum_sample") is False:
                minimum_sample_failures += 1
            concentration = result.get("concentration") or {}
            if (
                self._above(concentration.get("top_ticker_observation_share_pct"), 50.0)
                or self._above(
                    concentration.get("top_absolute_outcome_contribution_pct"), 50.0
                )
            ):
                concentration_failures += 1
            robustness = result.get("robustness")
            if robustness:
                robustness_count += 1
                bootstrap = robustness.get("cluster_bootstrap") or {}
                stability = bootstrap.get("direction_stability_pct")
                if bootstrap.get("ci_lower") is None or bootstrap.get("ci_upper") is None:
                    unavailable_bootstrap_count += 1
                if isinstance(stability, (int, float)) and stability < 80.0:
                    direction_unstable_count += 1
                temporal_stability = (
                    robustness.get("temporal_slices") or {}
                ).get("direction_stability_pct")
                if (
                    isinstance(temporal_stability, (int, float))
                    and temporal_stability < 70.0
                ):
                    temporal_unstable_count += 1
                permutation = robustness.get("cluster_permutation") or {}
                directional_p = permutation.get("directional_p_value")
                outcome = robustness.get("outcome")
                cluster_by = permutation.get("cluster_by")
                if (
                    isinstance(directional_p, (int, float))
                    and 0.0 <= directional_p <= 1.0
                    and isinstance(outcome, str)
                    and isinstance(cluster_by, str)
                ):
                    resampling_tests.append(
                        {
                            "experiment_id": experiment_id,
                            "outcome": outcome,
                            "cluster_by": cluster_by,
                            "expected_direction": robustness.get(
                                "expected_direction"
                            ),
                            "observed_effect": robustness.get(
                                "observed_mean_delta_vs_baseline"
                            ),
                            "directional_p_value": float(directional_p),
                            "iterations": permutation.get(
                                "iterations_successful"
                            ),
                        }
                    )

        completed = status_counts.get("completed", 0)
        warnings = []
        repeated = total - len(definition_counts)
        if repeated:
            warnings.append(
                f"{repeated} attempts repeat a previously registered definition."
            )
        if minimum_sample_failures:
            warnings.append(
                f"{minimum_sample_failures} completed results miss their declared minimum sample."
            )
        if concentration_failures:
            warnings.append(
                f"{concentration_failures} completed results are concentrated above 50%."
            )
        top_feature_share = self._top_share(feature_counts, total)
        if top_feature_share is not None and top_feature_share > 50.0:
            warnings.append("More than half of attempts reuse the same feature.")
        if completed >= 20:
            warnings.append(
                "The completed-test count is large enough that nominal-alpha findings need explicit correction."
            )
        if unreadable:
            warnings.append(f"{len(unreadable)} experiment artifacts could not be read.")
        if unavailable_bootstrap_count:
            warnings.append(
                f"{unavailable_bootstrap_count} robustness runs lack enough clusters for an interval."
            )
        if direction_unstable_count:
            warnings.append(
                f"{direction_unstable_count} bootstrap runs have below-80% direction stability."
            )
        if temporal_unstable_count:
            warnings.append(
                f"{temporal_unstable_count} results have below-70% chronological direction stability."
            )
        if baseline_underperformance_count:
            warnings.append(
                f"{baseline_underperformance_count} fixed models fail to improve on their Dummy baseline."
            )

        resampling_fdr = self._resampling_fdr(
            resampling_tests, nominal_alpha=nominal_alpha
        )
        missing_permutation = robustness_count - len(resampling_tests)
        if missing_permutation:
            warnings.append(
                f"{missing_permutation} robustness runs lack a valid cluster-permutation p-value."
            )

        effect_rows.sort(
            key=lambda item: abs(item["mean_delta_vs_baseline"]), reverse=True
        )
        return {
            "partition": partition,
            "registered_attempt_count": total,
            "status_counts": dict(sorted(status_counts.items())),
            "unique_definition_count": len(definition_counts),
            "repeated_definition_attempt_count": repeated,
            "experiment_kind_counts": dict(sorted(kind_counts.items())),
            "feature_test_counts": dict(sorted(feature_counts.items())),
            "outcome_test_counts": dict(sorted(outcome_counts.items())),
            "top_feature_attempt_share_pct": top_feature_share,
            "nominal_alpha": nominal_alpha,
            "bonferroni_alpha_per_registered_attempt": (
                nominal_alpha / total if total else None
            ),
            "expected_false_positives_among_completed_at_nominal_alpha": (
                completed * nominal_alpha
            ),
            "familywise_false_positive_probability_independence_assumption": (
                1.0 - (1.0 - nominal_alpha) ** completed if completed else None
            ),
            "effect_delta_summary": distribution_summary(effects),
            "matched_sample_summary": distribution_summary(matched_samples),
            "positive_effect_count": sum(value > 0 for value in effects),
            "negative_effect_count": sum(value < 0 for value in effects),
            "zero_effect_count": sum(value == 0 for value in effects),
            "minimum_sample_failure_count": minimum_sample_failures,
            "concentration_warning_count": concentration_failures,
            "robustness_experiment_count": robustness_count,
            "unavailable_bootstrap_count": unavailable_bootstrap_count,
            "low_bootstrap_direction_stability_count": direction_unstable_count,
            "low_temporal_direction_stability_count": temporal_unstable_count,
            "baseline_completed_count": baseline_completed_count,
            "baseline_outperformance_count": baseline_outperformance_count,
            "baseline_underperformance_count": baseline_underperformance_count,
            "resampling_fdr": resampling_fdr,
            "robustness_without_valid_permutation_count": missing_permutation,
            "largest_absolute_effects": effect_rows[:10],
            "unreadable_experiment_ids": unreadable,
            "warnings": warnings,
            "inferential_note": (
                "Bonferroni and familywise values are workload diagnostics only. "
                "Empirical directional p-values and BH/BY adjustments appear only for "
                "experiments with the declared within-cluster permutation design. BY is "
                "the conservative reference when dependence between tests is unknown."
            ),
            "formula_version": "experiment_diagnostics_v2",
        }

    def _records(self, partition: str) -> list[tuple]:
        with self.store.connect() as connection:
            return connection.execute(
                """
                WITH latest AS (
                    SELECT experiment_id, status, payload_path,
                           row_number() OVER (
                               PARTITION BY experiment_id
                               ORDER BY recorded_at_utc DESC,
                                        CASE WHEN status = 'registered' THEN 0 ELSE 1 END DESC
                           ) AS position
                    FROM experiment_events
                )
                SELECT e.experiment_id, e.partition, e.experiment_kind,
                       e.definition_hash, e.definition_path,
                       latest.status, latest.payload_path
                FROM experiments e
                JOIN latest ON latest.experiment_id = e.experiment_id
                           AND latest.position = 1
                WHERE e.partition = ?
                ORDER BY e.created_at_utc
                """,
                [partition],
            ).fetchall()

    @staticmethod
    def _above(value: Any, threshold: float) -> bool:
        return isinstance(value, (int, float)) and value > threshold

    @staticmethod
    def _top_share(counts: Counter, total: int) -> float | None:
        if not counts or not total:
            return None
        return 100.0 * max(counts.values()) / total

    @classmethod
    def _resampling_fdr(
        cls, tests: list[dict[str, Any]], *, nominal_alpha: float
    ) -> dict[str, Any]:
        families: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for row in tests:
            families[(row["outcome"], row["cluster_by"])].append(row)
        output = []
        for (outcome, cluster_by), rows in sorted(families.items()):
            bh = cls._adjusted_p_values(rows, dependency_factor=1.0)
            harmonic = sum(1.0 / index for index in range(1, len(rows) + 1))
            by = cls._adjusted_p_values(rows, dependency_factor=harmonic)
            results = []
            for row in rows:
                experiment_id = row["experiment_id"]
                results.append(
                    {
                        **row,
                        "bh_adjusted_p_value": bh[experiment_id],
                        "by_adjusted_p_value": by[experiment_id],
                        "bh_discovery": bh[experiment_id] <= nominal_alpha,
                        "by_discovery": by[experiment_id] <= nominal_alpha,
                    }
                )
            results.sort(key=lambda item: item["directional_p_value"])
            output.append(
                {
                    "family_key": f"outcome={outcome}|cluster_by={cluster_by}",
                    "outcome": outcome,
                    "cluster_by": cluster_by,
                    "test_count": len(rows),
                    "nominal_fdr": nominal_alpha,
                    "bh_discovery_count": sum(
                        row["bh_discovery"] for row in results
                    ),
                    "by_discovery_count": sum(
                        row["by_discovery"] for row in results
                    ),
                    "tests": results,
                }
            )
        return {
            "eligible_test_count": len(tests),
            "family_count": len(output),
            "families": output,
            "family_definition": (
                "completed conditional experiments sharing partition, outcome and "
                "cluster-permutation scheme"
            ),
            "method_note": (
                "BH controls FDR under independence or positive dependence. "
                "Benjamini-Yekutieli is also reported for arbitrary dependence."
            ),
        }

    @staticmethod
    def _adjusted_p_values(
        rows: list[dict[str, Any]], *, dependency_factor: float
    ) -> dict[str, float]:
        ordered = sorted(rows, key=lambda row: row["directional_p_value"])
        count = len(ordered)
        adjusted = [
            min(
                1.0,
                row["directional_p_value"]
                * count
                * dependency_factor
                / rank,
            )
            for rank, row in enumerate(ordered, start=1)
        ]
        for index in range(count - 2, -1, -1):
            adjusted[index] = min(adjusted[index], adjusted[index + 1])
        return {
            row["experiment_id"]: value
            for row, value in zip(ordered, adjusted)
        }
