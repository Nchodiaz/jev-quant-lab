from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar, Literal
from uuid import UUID, uuid4

import duckdb
from pydantic import BaseModel, Field, model_validator

from jev_quant_lab.analysis.batch_matrix import BatchedObservationMatrixResult
from jev_quant_lab.analysis.conditional import CohortCondition, ConditionalCohortExplorer
from jev_quant_lab.analysis.matrix import (
    MatrixFeatureSpec,
    ObservationMatrixBuilder,
    ObservationSkip,
)
from jev_quant_lab.analysis.validation import (
    ConditionalRobustnessAnalyzer,
    ResamplingConfig,
)
from jev_quant_lab.data.storage import LocalStore
from jev_quant_lab.domain.universe import UniverseEvent, UniverseSpec


class ExperimentComplexity(BaseModel):
    filter_count: int = Field(ge=0)
    free_parameter_count: int = Field(ge=0)
    interaction_count: int = Field(ge=0)


class ExperimentDefinition(BaseModel):
    experiment_kind: Literal[
        "conditional_cohort",
        "manual_interaction",
        "baseline_regression",
        "baseline_classification",
    ]
    hypothesis: str = Field(min_length=3)
    universe_version: str
    event_hash: str
    features: list[dict[str, Any]]
    outcomes: list[dict[str, Any]]
    conditions: list[dict[str, Any]]
    parameters: dict[str, Any] = Field(default_factory=dict)
    complexity: ExperimentComplexity


class ExperimentEvent(BaseModel):
    event_id: str
    experiment_id: str
    status: Literal["registered", "completed", "failed", "rejected"]
    recorded_at_utc: datetime
    result_hash: str | None = None
    result: dict[str, Any] | None = None
    error: str | None = None
    artifact_path: str | None = None

    @model_validator(mode="after")
    def validate_terminal_payload(self):
        if self.status == "completed" and self.result is None:
            raise ValueError("completed experiment event requires a result")
        if self.status in {"failed", "rejected"} and not self.error:
            raise ValueError(f"{self.status} experiment event requires an error")
        return self


class ExperimentExecution(BaseModel):
    experiment_id: str
    status: Literal["completed", "failed"]
    result: dict[str, Any] | None = None
    error: str | None = None
    artifact_path: str | None = None
    skipped: list[ObservationSkip] = Field(default_factory=list)


class ExperimentRegistry:
    TERMINAL_STATUSES: ClassVar[set[str]] = {"completed", "failed", "rejected"}

    def __init__(self, store: LocalStore):
        self.store = store

    def register(
        self,
        definition: ExperimentDefinition,
        *,
        partition: str,
        caller: str,
        experiment_id: str | None = None,
    ) -> str:
        experiment_id = str(UUID(experiment_id)) if experiment_id else str(uuid4())
        root = (
            self.store.research_partition_path(partition, caller=caller)
            / "experiments"
            / experiment_id
        )
        root.mkdir(parents=True, exist_ok=True)
        destination = root / "definition.json"
        payload = definition.model_dump(mode="json")
        definition_hash = self.stable_hash(payload)
        canonical = json.loads(json.dumps(payload, sort_keys=True))
        if destination.exists():
            if json.loads(destination.read_text(encoding="utf-8")) != canonical:
                raise FileExistsError("Experiment ID already has another definition")
        else:
            self._write_json_atomic(destination, canonical)

        with self.store.connect() as connection:
            existing = connection.execute(
                "SELECT definition_hash, partition FROM experiments WHERE experiment_id = ?",
                [experiment_id],
            ).fetchone()
            if existing and existing != (definition_hash, partition):
                raise FileExistsError("Experiment registry contains another definition")
            connection.execute(
                """
                INSERT OR IGNORE INTO experiments
                (experiment_id, partition, experiment_kind, definition_hash, definition_path)
                VALUES (?, ?, ?, ?, ?)
                """,
                [
                    experiment_id,
                    partition,
                    definition.experiment_kind,
                    definition_hash,
                    str(destination),
                ],
            )
            has_event = connection.execute(
                "SELECT count(*) FROM experiment_events WHERE experiment_id = ?",
                [experiment_id],
            ).fetchone()[0]
        if not has_event:
            self._append_event(
                experiment_id,
                partition,
                status="registered",
            )
        return experiment_id

    def record_outcome(
        self,
        experiment_id: str,
        *,
        status: Literal["completed", "failed", "rejected"],
        result: dict[str, Any] | None = None,
        error: str | None = None,
        artifact_path: Path | None = None,
    ) -> ExperimentEvent:
        with self.store.connect() as connection:
            row = connection.execute(
                "SELECT partition FROM experiments WHERE experiment_id = ?",
                [experiment_id],
            ).fetchone()
            if row is None:
                raise KeyError(f"Unknown experiment: {experiment_id}")
            latest = connection.execute(
                """
                SELECT status FROM experiment_events
                WHERE experiment_id = ?
                ORDER BY recorded_at_utc DESC,
                         CASE WHEN status = 'registered' THEN 0 ELSE 1 END DESC
                LIMIT 1
                """,
                [experiment_id],
            ).fetchone()
        if latest and latest[0] in self.TERMINAL_STATUSES:
            raise ValueError("Experiment already has a terminal outcome")
        return self._append_event(
            experiment_id,
            row[0],
            status=status,
            result=result,
            error=error,
            artifact_path=artifact_path,
        )

    def status_counts(self, *, partition: str | None = None) -> dict[str, int]:
        if partition:
            query = """
                WITH latest AS (
                    SELECT ee.experiment_id, ee.status,
                           row_number() OVER (
                               PARTITION BY ee.experiment_id
                               ORDER BY ee.recorded_at_utc DESC,
                                        CASE WHEN ee.status = 'registered' THEN 0 ELSE 1 END DESC
                           ) AS position
                    FROM experiment_events ee
                )
                SELECT latest.status, count(*)
                FROM latest
                JOIN experiments e USING (experiment_id)
                WHERE e.partition = ? AND latest.position = 1
                GROUP BY latest.status
                ORDER BY latest.status
            """
            params = [partition]
        else:
            query = """
                WITH latest AS (
                    SELECT experiment_id, status,
                           row_number() OVER (
                               PARTITION BY experiment_id
                               ORDER BY recorded_at_utc DESC,
                                        CASE WHEN status = 'registered' THEN 0 ELSE 1 END DESC
                           ) AS position
                    FROM experiment_events
                )
                SELECT status, count(*) FROM latest
                WHERE position = 1
                GROUP BY status ORDER BY status
            """
            params = []
        with self.store.connect() as connection:
            rows = connection.execute(query, params).fetchall()
        return {status: count for status, count in rows}

    def recent(
        self, *, limit: int = 20, partition: str | None = None
    ) -> list[dict[str, Any]]:
        if limit < 1 or limit > 500:
            raise ValueError("limit must be between 1 and 500")
        partition_clause = "WHERE e.partition = ?" if partition else ""
        params: list[Any] = [partition, limit] if partition else [limit]
        query = f"""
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
                   e.created_at_utc, latest.status,
                   e.definition_path, latest.payload_path
            FROM experiments e
            JOIN latest ON latest.experiment_id = e.experiment_id
                       AND latest.position = 1
            {partition_clause}
            ORDER BY e.created_at_utc DESC
            LIMIT ?
        """
        with self.store.connect() as connection:
            rows = connection.execute(query, params).fetchall()
        return [
            {
                "experiment_id": row[0],
                "partition": row[1],
                "experiment_kind": row[2],
                "created_at_utc": row[3].isoformat(),
                "status": row[4],
                "definition_path": row[5],
                "latest_event_path": row[6],
            }
            for row in rows
        ]

    def _append_event(
        self,
        experiment_id: str,
        partition: str,
        *,
        status: Literal["registered", "completed", "failed", "rejected"],
        result: dict[str, Any] | None = None,
        error: str | None = None,
        artifact_path: Path | None = None,
    ) -> ExperimentEvent:
        event = ExperimentEvent(
            event_id=str(uuid4()),
            experiment_id=experiment_id,
            status=status,
            recorded_at_utc=datetime.now(UTC),
            result_hash=self.stable_hash(result) if result is not None else None,
            result=result,
            error=error,
            artifact_path=str(artifact_path) if artifact_path else None,
        )
        path = (
            self.store.research_partition_path(partition, caller="quant_engine")
            / "experiments"
            / experiment_id
            / "events"
            / f"{event.event_id}.json"
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        self._write_json_atomic(path, event.model_dump(mode="json"))
        with self.store.connect() as connection:
            connection.execute(
                """
                INSERT INTO experiment_events
                (event_id, experiment_id, status, payload_path)
                VALUES (?, ?, ?, ?)
                """,
                [event.event_id, experiment_id, status, str(path)],
            )
        return event

    @staticmethod
    def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
        temporary = path.with_suffix(path.suffix + ".partial")
        temporary.write_text(
            json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8"
        )
        temporary.replace(path)

    @staticmethod
    def stable_hash(payload: Any) -> str:
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()


class ConditionalExperimentRunner:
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
        target_names: tuple[str, ...],
        outcome: str,
        conditions: list[CohortCondition],
        hypothesis: str,
        minimum_sample: int,
        partition: str,
        expected_direction: Literal["higher", "lower"] = "higher",
        resampling: ResamplingConfig | None = None,
        time_slices: int = 3,
        caller: str = "quant_engine",
    ) -> ExperimentExecution:
        if self.matrix_builder is None:
            raise ValueError("run requires an ObservationMatrixBuilder")
        definition = self._definition(
            spec=spec,
            events=events,
            features=features,
            horizons_minutes=horizons_minutes,
            target_names=target_names,
            conditions=conditions,
            outcome=outcome,
            hypothesis=hypothesis,
            minimum_sample=minimum_sample,
            expected_direction=expected_direction,
            resampling=resampling,
            time_slices=time_slices,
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
                target_names=target_names,
            )
            skipped = matrix.skipped
            if not matrix.observations:
                raise ValueError("no_complete_observations")
            result = ConditionalCohortExplorer().compare(
                matrix.observations,
                outcome=outcome,
                conditions=conditions,
                minimum_sample=minimum_sample,
            )
            if resampling is not None:
                result["robustness"] = ConditionalRobustnessAnalyzer().evaluate(
                    matrix.observations,
                    outcome=outcome,
                    conditions=conditions,
                    expected_direction=expected_direction,
                    resampling=resampling,
                    time_slices=time_slices,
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
        outcome: str,
        conditions: list[CohortCondition],
        hypothesis: str,
        minimum_sample: int,
        partition: str,
        expected_direction: Literal["higher", "lower"] = "higher",
        resampling: ResamplingConfig | None = None,
        time_slices: int = 3,
        caller: str = "quant_engine",
    ) -> ExperimentExecution:
        """Evaluate a frozen matrix without rebuilding features or future targets."""
        self._validate_materialized_matrix(matrix, partition=partition)
        definition = self._materialized_definition(
            matrix,
            conditions=conditions,
            outcome=outcome,
            hypothesis=hypothesis,
            minimum_sample=minimum_sample,
            expected_direction=expected_direction,
            resampling=resampling,
            time_slices=time_slices,
        )
        experiment_id = self.registry.register(
            definition, partition=partition, caller=caller
        )
        try:
            if not matrix.observations:
                raise ValueError("no_complete_observations")
            result = ConditionalCohortExplorer().compare(
                matrix.observations,
                outcome=outcome,
                conditions=conditions,
                minimum_sample=minimum_sample,
            )
            if resampling is not None:
                result["robustness"] = ConditionalRobustnessAnalyzer().evaluate(
                    matrix.observations,
                    outcome=outcome,
                    conditions=conditions,
                    expected_direction=expected_direction,
                    resampling=resampling,
                    time_slices=time_slices,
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
        target_names: tuple[str, ...],
        conditions: list[CohortCondition],
        outcome: str,
        hypothesis: str,
        minimum_sample: int,
        expected_direction: Literal["higher", "lower"],
        resampling: ResamplingConfig | None,
        time_slices: int,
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
        condition_payload = [row.model_dump(mode="json") for row in conditions]
        free_parameters = sum(
            2 if row.operator == "between" else 1 for row in conditions
        )
        return ExperimentDefinition(
            experiment_kind=(
                "manual_interaction" if len(conditions) > 1 else "conditional_cohort"
            ),
            hypothesis=hypothesis,
            universe_version=self.registry.stable_hash(spec.model_dump(mode="json"))[:16],
            event_hash=self.registry.stable_hash(
                [event.model_dump(mode="json") for event in events]
            ),
            features=feature_payload,
            outcomes=[
                {
                    "name": name,
                    "horizon_minutes": horizon,
                    "formula_version": "future_path_v1",
                }
                for name in target_names
                for horizon in horizons_minutes
            ],
            conditions=condition_payload,
            parameters={
                "outcome": outcome,
                "minimum_sample": minimum_sample,
                "expected_direction": expected_direction,
                "resampling": (
                    resampling.model_dump(mode="json") if resampling else None
                ),
                "time_slices": time_slices,
            },
            complexity=ExperimentComplexity(
                filter_count=len(conditions),
                free_parameter_count=free_parameters,
                interaction_count=max(0, len(conditions) - 1),
            ),
        )

    def _materialized_definition(
        self,
        matrix: BatchedObservationMatrixResult,
        *,
        conditions: list[CohortCondition],
        outcome: str,
        hypothesis: str,
        minimum_sample: int,
        expected_direction: Literal["higher", "lower"],
        resampling: ResamplingConfig | None,
        time_slices: int,
    ) -> ExperimentDefinition:
        condition_payload = [row.model_dump(mode="json") for row in conditions]
        free_parameters = sum(
            2 if row.operator == "between" else 1 for row in conditions
        )
        target_formula = matrix.definition["target_formula_version"]
        return ExperimentDefinition(
            experiment_kind=(
                "manual_interaction" if len(conditions) > 1 else "conditional_cohort"
            ),
            hypothesis=hypothesis,
            universe_version=self.registry.stable_hash(
                matrix.universe_spec.model_dump(mode="json")
            )[:16],
            event_hash=matrix.definition["event_hash"],
            features=matrix.definition["features"],
            outcomes=[
                {
                    "name": name,
                    "horizon_minutes": horizon,
                    "formula_version": target_formula,
                }
                for name in matrix.definition["target_names"]
                for horizon in matrix.definition["horizons_minutes"]
            ],
            conditions=condition_payload,
            parameters={
                "outcome": outcome,
                "minimum_sample": minimum_sample,
                "expected_direction": expected_direction,
                "resampling": (
                    resampling.model_dump(mode="json") if resampling else None
                ),
                "time_slices": time_slices,
                "materialized_matrix": self._matrix_reference(matrix),
            },
            complexity=ExperimentComplexity(
                filter_count=len(conditions),
                free_parameter_count=free_parameters,
                interaction_count=max(0, len(conditions) - 1),
            ),
        )

    def _validate_materialized_matrix(
        self, matrix: BatchedObservationMatrixResult, *, partition: str
    ) -> None:
        matrix.verify_integrity()
        if matrix.definition.get("partition") != partition:
            raise ValueError("Materialized matrix partition mismatch")
        event_hash = self.registry.stable_hash(
            [event.model_dump(mode="json") for event in matrix.events]
        )
        if event_hash != matrix.definition.get("event_hash"):
            raise ValueError("Materialized matrix event hash mismatch")

    @staticmethod
    def _matrix_reference(matrix: BatchedObservationMatrixResult) -> dict[str, Any]:
        return {
            "matrix_version": matrix.matrix_version,
            "output_hash": matrix.output_hash,
            "artifact_path": str(matrix.artifact_path),
            "recalculated": False,
        }

    def _materialized_audit(
        self, matrix: BatchedObservationMatrixResult
    ) -> dict[str, Any]:
        return {
            **self._matrix_reference(matrix),
            "source": "materialized_observation_matrix",
            "requested_events": len(matrix.events),
            "complete_observations": len(matrix.observations),
            "skipped_count": len(matrix.skipped),
            "skipped": [row.model_dump(mode="json") for row in matrix.skipped],
        }
