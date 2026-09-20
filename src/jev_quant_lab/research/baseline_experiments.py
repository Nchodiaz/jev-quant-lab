from __future__ import annotations

import duckdb

from jev_quant_lab.analysis.baselines import (
    BaselineModelConfig,
    TemporalBaselineEvaluator,
)
from jev_quant_lab.analysis.batch_matrix import BatchedObservationMatrixResult
from jev_quant_lab.analysis.matrix import (
    MatrixFeatureSpec,
    ObservationMatrixBuilder,
    ObservationSkip,
)
from jev_quant_lab.data.storage import LocalStore
from jev_quant_lab.domain.universe import UniverseEvent, UniverseSpec
from jev_quant_lab.research.experiments import (
    ExperimentComplexity,
    ExperimentDefinition,
    ExperimentExecution,
    ExperimentRegistry,
)


class BaselineExperimentRunner:
    """Register and evaluate one fixed temporal baseline without model selection."""

    def __init__(
        self,
        store: LocalStore,
        matrix_builder: ObservationMatrixBuilder | None = None,
    ):
        self.store = store
        self.matrix_builder = matrix_builder
        self.registry = ExperimentRegistry(store)

    def run(
        self,
        *,
        spec: UniverseSpec,
        events: list[UniverseEvent],
        features: list[MatrixFeatureSpec],
        horizons_minutes: tuple[int, ...],
        target_name: str,
        outcome: str,
        hypothesis: str,
        config: BaselineModelConfig,
        partition: str,
        caller: str = "quant_engine",
    ) -> ExperimentExecution:
        if self.matrix_builder is None:
            raise ValueError("run requires an ObservationMatrixBuilder")
        definition = self._definition(
            spec=spec,
            events=events,
            features=features,
            horizons_minutes=horizons_minutes,
            target_name=target_name,
            outcome=outcome,
            hypothesis=hypothesis,
            config=config,
        )
        experiment_id = self.registry.register(
            definition, partition=partition, caller=caller
        )
        skipped: list[ObservationSkip] = []
        try:
            matrix = self.matrix_builder.build(
                events,
                features=features,
                horizons_minutes=horizons_minutes,
                target_names=(target_name,),
            )
            skipped = matrix.skipped
            if not matrix.observations:
                raise ValueError("no_complete_observations")
            result = TemporalBaselineEvaluator().evaluate(
                matrix.observations,
                feature_names=[feature.name for feature in features],
                outcome=outcome,
                config=config,
            )
            result["matrix_audit"] = {
                "requested_events": len(events),
                "complete_observations": len(matrix.observations),
                "skipped_count": len(matrix.skipped),
                "skipped": [row.model_dump(mode="json") for row in matrix.skipped],
            }
            artifact = self.store.persist_cohort_analysis(
                spec,
                events,
                result,
                partition=partition,
                caller=caller,
                parameters=definition.model_dump(mode="json"),
            )
            self.registry.record_outcome(
                experiment_id,
                status="completed",
                result=result,
                artifact_path=artifact,
            )
            return ExperimentExecution(
                experiment_id=experiment_id,
                status="completed",
                result=result,
                artifact_path=str(artifact),
                skipped=skipped,
            )
        except (duckdb.Error, KeyError, NotImplementedError, OSError, TypeError, ValueError) as exc:
            failure_audit = {
                "skipped_count": len(skipped),
                "skipped": [row.model_dump(mode="json") for row in skipped],
            }
            self.registry.record_outcome(
                experiment_id,
                status="failed",
                result=failure_audit,
                error=str(exc),
            )
            return ExperimentExecution(
                experiment_id=experiment_id,
                status="failed",
                error=str(exc),
                skipped=skipped,
            )

    def run_materialized(
        self,
        matrix: BatchedObservationMatrixResult,
        *,
        feature_names: list[str],
        outcome: str,
        hypothesis: str,
        config: BaselineModelConfig,
        partition: str,
        caller: str = "quant_engine",
    ) -> ExperimentExecution:
        """Evaluate a fixed baseline from a frozen matrix without recalculation."""
        self._validate_materialized_request(
            matrix,
            feature_names=feature_names,
            outcome=outcome,
            partition=partition,
        )
        definition = self._materialized_definition(
            matrix,
            feature_names=feature_names,
            outcome=outcome,
            hypothesis=hypothesis,
            config=config,
        )
        experiment_id = self.registry.register(
            definition, partition=partition, caller=caller
        )
        try:
            if not matrix.observations:
                raise ValueError("no_complete_observations")
            result = TemporalBaselineEvaluator().evaluate(
                matrix.observations,
                feature_names=feature_names,
                outcome=outcome,
                config=config,
            )
            result["matrix_audit"] = self._materialized_audit(matrix)
            artifact = self.store.persist_cohort_analysis(
                matrix.universe_spec,
                matrix.events,
                result,
                partition=partition,
                caller=caller,
                parameters=definition.model_dump(mode="json"),
            )
            self.registry.record_outcome(
                experiment_id,
                status="completed",
                result=result,
                artifact_path=artifact,
            )
            return ExperimentExecution(
                experiment_id=experiment_id,
                status="completed",
                result=result,
                artifact_path=str(artifact),
                skipped=matrix.skipped,
            )
        except (duckdb.Error, KeyError, NotImplementedError, OSError, TypeError, ValueError) as exc:
            failure_audit = self._materialized_audit(matrix)
            self.registry.record_outcome(
                experiment_id,
                status="failed",
                result=failure_audit,
                error=str(exc),
            )
            return ExperimentExecution(
                experiment_id=experiment_id,
                status="failed",
                error=str(exc),
                skipped=matrix.skipped,
            )

    def _definition(
        self,
        *,
        spec: UniverseSpec,
        events: list[UniverseEvent],
        features: list[MatrixFeatureSpec],
        horizons_minutes: tuple[int, ...],
        target_name: str,
        outcome: str,
        hypothesis: str,
        config: BaselineModelConfig,
    ) -> ExperimentDefinition:
        feature_payload = []
        for feature in features:
            registry_entry = self.matrix_builder.feature_service.registry.get(feature.name)
            feature_payload.append(
                {
                    **feature.model_dump(mode="json"),
                    "formula_version": registry_entry.formula_version,
                }
            )
        return ExperimentDefinition(
            experiment_kind=f"baseline_{config.task}",
            hypothesis=hypothesis,
            universe_version=self.registry.stable_hash(
                spec.model_dump(mode="json")
            )[:16],
            event_hash=self.registry.stable_hash(
                [event.model_dump(mode="json") for event in events]
            ),
            features=feature_payload,
            outcomes=[
                {
                    "name": target_name,
                    "horizon_minutes": horizon,
                    "formula_version": "future_path_v1",
                }
                for horizon in horizons_minutes
            ],
            conditions=[],
            parameters={
                "outcome": outcome,
                "model_config": config.model_dump(mode="json"),
                "model_selection_performed": False,
            },
            complexity=ExperimentComplexity(
                filter_count=0,
                free_parameter_count=0,
                interaction_count=max(0, len(features) - 1),
            ),
        )

    def _materialized_definition(
        self,
        matrix: BatchedObservationMatrixResult,
        *,
        feature_names: list[str],
        outcome: str,
        hypothesis: str,
        config: BaselineModelConfig,
    ) -> ExperimentDefinition:
        selected = [
            feature
            for feature in matrix.definition["features"]
            if feature["name"] in feature_names
        ]
        target_formula = matrix.definition["target_formula_version"]
        return ExperimentDefinition(
            experiment_kind=f"baseline_{config.task}",
            hypothesis=hypothesis,
            universe_version=self.registry.stable_hash(
                matrix.universe_spec.model_dump(mode="json")
            )[:16],
            event_hash=matrix.definition["event_hash"],
            features=selected,
            outcomes=[
                {
                    "name": name,
                    "horizon_minutes": horizon,
                    "formula_version": target_formula,
                }
                for name in matrix.definition["target_names"]
                for horizon in matrix.definition["horizons_minutes"]
            ],
            conditions=[],
            parameters={
                "outcome": outcome,
                "model_config": config.model_dump(mode="json"),
                "model_selection_performed": False,
                "materialized_matrix": self._matrix_reference(matrix),
            },
            complexity=ExperimentComplexity(
                filter_count=0,
                free_parameter_count=0,
                interaction_count=max(0, len(feature_names) - 1),
            ),
        )

    def _validate_materialized_request(
        self,
        matrix: BatchedObservationMatrixResult,
        *,
        feature_names: list[str],
        outcome: str,
        partition: str,
    ) -> None:
        matrix.verify_integrity()
        if matrix.definition.get("partition") != partition:
            raise ValueError("Materialized matrix partition mismatch")
        available_features = {
            feature["name"] for feature in matrix.definition.get("features", [])
        }
        if not feature_names or len(feature_names) != len(set(feature_names)):
            raise ValueError("feature_names must be a non-empty unique list")
        unavailable = set(feature_names) - available_features
        if unavailable:
            raise ValueError(f"Features absent from materialized matrix: {sorted(unavailable)}")
        available_outcomes = {
            f"{name}_{horizon}m"
            for name in matrix.definition.get("target_names", [])
            for horizon in matrix.definition.get("horizons_minutes", [])
        }
        if outcome not in available_outcomes:
            raise ValueError(f"Outcome absent from materialized matrix: {outcome}")
        event_hash = self.registry.stable_hash(
            [event.model_dump(mode="json") for event in matrix.events]
        )
        if event_hash != matrix.definition.get("event_hash"):
            raise ValueError("Materialized matrix event hash mismatch")

    @staticmethod
    def _matrix_reference(matrix: BatchedObservationMatrixResult) -> dict[str, object]:
        return {
            "matrix_version": matrix.matrix_version,
            "output_hash": matrix.output_hash,
            "artifact_path": str(matrix.artifact_path),
            "recalculated": False,
        }

    def _materialized_audit(
        self, matrix: BatchedObservationMatrixResult
    ) -> dict[str, object]:
        return {
            **self._matrix_reference(matrix),
            "source": "materialized_observation_matrix",
            "requested_events": len(matrix.events),
            "complete_observations": len(matrix.observations),
            "skipped_count": len(matrix.skipped),
            "skipped": [row.model_dump(mode="json") for row in matrix.skipped],
        }
