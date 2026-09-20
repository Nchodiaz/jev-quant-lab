from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from pathlib import Path
from typing import Any
from uuid import uuid4

import polars as pl
from pydantic import BaseModel

from jev_quant_lab.analysis.conditional import ResearchObservation
from jev_quant_lab.analysis.matrix import (
    MatrixFeatureSpec,
    ObservationMatrixBuilder,
    ObservationMatrixResult,
    ObservationSkip,
)
from jev_quant_lab.analysis.targets import TargetFactory
from jev_quant_lab.data.repository import LakePITRepository
from jev_quant_lab.data.storage import LocalStore
from jev_quant_lab.domain.universe import UniverseEvent, UniverseSpec
from jev_quant_lab.features.calculators import DEFAULT_CALCULATORS
from jev_quant_lab.features.provider import StoreFeatureProvider
from jev_quant_lab.features.registry import DEFAULT_FEATURE_REGISTRY, FeatureRegistry
from jev_quant_lab.features.service import FeatureService, MemoryFeatureCache


class ObservationBatchAudit(BaseModel):
    batch_index: int
    start_date: date
    end_date: date
    event_count: int
    observation_count: int
    skipped_count: int
    minute_bar_count: int
    observation_hash: str


class BatchedObservationMatrixResult(BaseModel):
    matrix_version: str
    output_hash: str
    artifact_path: Path
    definition: dict[str, Any]
    universe_spec: UniverseSpec
    events: list[UniverseEvent]
    observations: list[ResearchObservation]
    skipped: list[ObservationSkip]
    batches: list[ObservationBatchAudit]
    cache_hit: bool = False

    def verify_integrity(self) -> None:
        """Reject an in-memory matrix whose frozen lineage or rows were mutated."""
        stable_hash = BatchedObservationMatrixBuilder._hash
        if stable_hash(self.definition)[:16] != self.matrix_version:
            raise ValueError("Observation matrix definition version mismatch")
        event_rows = [event.model_dump(mode="json") for event in self.events]
        if len(event_rows) != self.definition.get("event_count"):
            raise ValueError("Observation matrix event count mismatch")
        if stable_hash(event_rows) != self.definition.get("event_hash"):
            raise ValueError("Observation matrix event hash mismatch")
        output_hash = stable_hash(
            {
                "observations": [
                    row.model_dump(mode="json") for row in self.observations
                ],
                "skipped": [row.model_dump(mode="json") for row in self.skipped],
            }
        )
        if output_hash != self.output_hash:
            raise ValueError("Observation matrix artifact hash mismatch")


class BatchedObservationMatrixBuilder:
    """Materialize compact PIT/target observations without retaining all source bars."""

    def __init__(
        self,
        repository: LakePITRepository,
        *,
        registry: FeatureRegistry = DEFAULT_FEATURE_REGISTRY,
    ) -> None:
        self.repository = repository
        self.store: LocalStore = repository.store
        self.registry = registry

    def build(
        self,
        spec: UniverseSpec,
        events: list[UniverseEvent],
        *,
        features: list[MatrixFeatureSpec],
        horizons_minutes: tuple[int, ...],
        target_names: tuple[str, ...],
        partition: str,
        caller: str = "quant_engine",
        batch_days: int = 20,
    ) -> BatchedObservationMatrixResult:
        if not events:
            raise ValueError("Batched observation matrix requires universe events")
        if not features:
            raise ValueError("Batched observation matrix requires features")
        if len({feature.name for feature in features}) != len(features):
            raise ValueError("Batched observation matrix features must be unique")
        if not horizons_minutes or any(value < 1 for value in horizons_minutes):
            raise ValueError("Batched observation horizons must be positive")
        if not target_names:
            raise ValueError("Batched observation matrix requires targets")
        if batch_days < 1:
            raise ValueError("batch_days must be >= 1")
        if any(
            event.trade_date < spec.start_date or event.trade_date > spec.end_date
            for event in events
        ):
            raise ValueError("Universe event lies outside the matrix date range")
        definition = self._definition(
            spec,
            events,
            features=features,
            horizons_minutes=horizons_minutes,
            target_names=target_names,
            partition=partition,
            batch_days=batch_days,
        )
        matrix_version = self._hash(definition)[:16]
        root = (
            self.store.research_partition_path(partition, caller=caller)
            / "observation_matrices"
            / f"version={matrix_version}"
        )
        manifest_path = root / "manifest.json"
        if manifest_path.exists():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if manifest.get("definition") != definition:
                raise FileExistsError(
                    "Immutable observation matrix version has another definition"
                )
            return self._load_result(
                root, manifest, matrix_version=matrix_version, cache_hit=True
            )

        working_root = root.with_name(f"{root.name}.partial-{uuid4().hex}")
        all_observations: list[ResearchObservation] = []
        all_skipped: list[ObservationSkip] = []
        audits: list[ObservationBatchAudit] = []
        seen: set[tuple[str, date, str]] = set()
        working_root.mkdir(parents=True, exist_ok=False)
        for batch_index, (batch_start, batch_end, pit_store) in enumerate(
            self.repository.iter_load(
                spec.start_date, spec.end_date, batch_days=batch_days
            ),
            start=1,
        ):
            batch_events = [
                event
                for event in events
                if batch_start <= event.trade_date <= batch_end
            ]
            if batch_events:
                service = FeatureService(
                    StoreFeatureProvider(pit_store, batch_events),
                    DEFAULT_CALCULATORS,
                    registry=self.registry,
                    cache=MemoryFeatureCache(),
                )
                matrix = ObservationMatrixBuilder(
                    service, TargetFactory(pit_store)
                ).build(
                    batch_events,
                    features=features,
                    horizons_minutes=horizons_minutes,
                    target_names=target_names,
                )
            else:
                matrix = ObservationMatrixResult(observations=[], skipped=[])
            for observation in matrix.observations:
                key = (
                    observation.identity_id,
                    observation.trade_date,
                    observation.anchor_ts_utc.isoformat(),
                )
                if key in seen:
                    raise ValueError(f"Duplicate observation across batches: {key}")
                seen.add(key)
            batch_root = working_root / f"batch={batch_index:05d}"
            batch_root.mkdir(parents=True, exist_ok=True)
            if matrix.observations:
                self._write_observations(
                    batch_root / "observations.parquet", matrix.observations
                )
            self._write_json_atomic(
                batch_root / "skipped.json",
                [row.model_dump(mode="json") for row in matrix.skipped],
            )
            observation_hash = self._hash(
                [row.model_dump(mode="json") for row in matrix.observations]
            )
            audit = ObservationBatchAudit(
                batch_index=batch_index,
                start_date=batch_start,
                end_date=batch_end,
                event_count=len(batch_events),
                observation_count=len(matrix.observations),
                skipped_count=len(matrix.skipped),
                minute_bar_count=len(pit_store.minute_bars),
                observation_hash=observation_hash,
            )
            self._write_json_atomic(
                batch_root / "audit.json", audit.model_dump(mode="json")
            )
            all_observations.extend(matrix.observations)
            all_skipped.extend(matrix.skipped)
            audits.append(audit)

        output_hash = self._hash(
            {
                "observations": [
                    row.model_dump(mode="json") for row in all_observations
                ],
                "skipped": [row.model_dump(mode="json") for row in all_skipped],
            }
        )
        manifest = {
            "matrix_version": matrix_version,
            "definition": definition,
            "observation_count": len(all_observations),
            "skipped_count": len(all_skipped),
            "output_hash": output_hash,
            "batches": [row.model_dump(mode="json") for row in audits],
        }
        self._write_json_atomic(
            working_root / "events.json",
            [event.model_dump(mode="json") for event in events],
        )
        self._write_json_atomic(working_root / "manifest.json", manifest)
        working_root.replace(root)
        result = BatchedObservationMatrixResult(
            matrix_version=matrix_version,
            output_hash=output_hash,
            artifact_path=root,
            definition=definition,
            universe_spec=spec,
            events=events,
            observations=all_observations,
            skipped=all_skipped,
            batches=audits,
        )
        result.verify_integrity()
        return result

    def load(
        self,
        *,
        partition: str,
        matrix_version: str,
        caller: str = "quant_engine",
    ) -> BatchedObservationMatrixResult:
        if re.fullmatch(r"[0-9a-f]{16}", matrix_version) is None:
            raise ValueError("matrix_version must be a 16-character lowercase hex hash")
        root = (
            self.store.research_partition_path(partition, caller=caller)
            / "observation_matrices"
            / f"version={matrix_version}"
        )
        manifest_path = root / "manifest.json"
        if not manifest_path.exists():
            raise FileNotFoundError(f"Unknown observation matrix: {matrix_version}")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("matrix_version") != matrix_version:
            raise ValueError("Observation matrix manifest version mismatch")
        if manifest.get("definition", {}).get("partition") != partition:
            raise ValueError("Observation matrix partition mismatch")
        return self._load_result(
            root, manifest, matrix_version=matrix_version, cache_hit=True
        )

    def list_versions(
        self, *, partition: str, caller: str = "quant_engine"
    ) -> list[dict[str, Any]]:
        root = self.store.research_partition_path(partition, caller=caller)
        output = []
        for manifest_path in sorted(
            (root / "observation_matrices").glob("version=*/manifest.json")
        ):
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            output.append(
                {
                    "matrix_version": manifest.get("matrix_version"),
                    "observation_count": manifest.get("observation_count"),
                    "skipped_count": manifest.get("skipped_count"),
                    "output_hash": manifest.get("output_hash"),
                    "features": [
                        row.get("name")
                        for row in manifest.get("definition", {}).get("features", [])
                    ],
                    "target_names": manifest.get("definition", {}).get(
                        "target_names", []
                    ),
                    "horizons_minutes": manifest.get("definition", {}).get(
                        "horizons_minutes", []
                    ),
                    "artifact_path": str(manifest_path.parent),
                }
            )
        return output

    def _definition(
        self,
        spec: UniverseSpec,
        events: list[UniverseEvent],
        *,
        features: list[MatrixFeatureSpec],
        horizons_minutes: tuple[int, ...],
        target_names: tuple[str, ...],
        partition: str,
        batch_days: int,
    ) -> dict[str, Any]:
        return json.loads(
            json.dumps(
                {
                    "universe_spec": spec.model_dump(mode="json"),
                    "event_hash": self._hash(
                        [event.model_dump(mode="json") for event in events]
                    ),
                    "event_count": len(events),
                    "features": [
                        {
                            **feature.model_dump(mode="json"),
                            "formula_version": self.registry.get(
                                feature.name
                            ).formula_version,
                        }
                        for feature in features
                    ],
                    "horizons_minutes": list(horizons_minutes),
                    "target_names": list(target_names),
                    "target_formula_version": "future_path_v1",
                    "partition": partition,
                    "batch_days": batch_days,
                    "formula_version": "batched_observation_matrix_v1",
                },
                sort_keys=True,
            )
        )

    def _load_result(
        self,
        root: Path,
        manifest: dict[str, Any],
        *,
        matrix_version: str,
        cache_hit: bool,
    ) -> BatchedObservationMatrixResult:
        event_rows = json.loads((root / "events.json").read_text(encoding="utf-8"))
        events = [UniverseEvent.model_validate(row) for row in event_rows]
        definition = manifest["definition"]
        if len(events) != definition["event_count"]:
            raise ValueError("Observation matrix event count mismatch")
        if self._hash(event_rows) != definition["event_hash"]:
            raise ValueError("Observation matrix event hash mismatch")
        observations = [
            observation
            for path in sorted(root.glob("batch=*/observations.parquet"))
            for observation in self._read_observations(path)
        ]
        skipped = [
            ObservationSkip.model_validate(row)
            for path in sorted(root.glob("batch=*/skipped.json"))
            for row in json.loads(path.read_text(encoding="utf-8"))
        ]
        output_hash = self._hash(
            {
                "observations": [row.model_dump(mode="json") for row in observations],
                "skipped": [row.model_dump(mode="json") for row in skipped],
            }
        )
        if output_hash != manifest["output_hash"]:
            raise ValueError("Observation matrix artifact hash mismatch")
        result = BatchedObservationMatrixResult(
            matrix_version=matrix_version,
            output_hash=output_hash,
            artifact_path=root,
            definition=definition,
            universe_spec=UniverseSpec.model_validate(definition["universe_spec"]),
            events=events,
            observations=observations,
            skipped=skipped,
            batches=[
                ObservationBatchAudit.model_validate(row)
                for row in manifest["batches"]
            ],
            cache_hit=cache_hit,
        )
        result.verify_integrity()
        return result

    @staticmethod
    def _write_observations(
        path: Path, observations: list[ResearchObservation]
    ) -> None:
        rows = []
        for observation in observations:
            payload = observation.model_dump(mode="json")
            rows.append(
                {
                    "identity_id": payload["identity_id"],
                    "ticker": payload["ticker"],
                    "trade_date": payload["trade_date"],
                    "anchor_ts_utc": payload["anchor_ts_utc"],
                    "features_json": json.dumps(payload["features"], sort_keys=True),
                    "feature_available_at_utc_json": json.dumps(
                        payload["feature_available_at_utc"], sort_keys=True
                    ),
                    "feature_formula_versions_json": json.dumps(
                        payload["feature_formula_versions"], sort_keys=True
                    ),
                    "outcomes_json": json.dumps(payload["outcomes"], sort_keys=True),
                    "outcome_available_at_utc_json": json.dumps(
                        payload["outcome_available_at_utc"], sort_keys=True
                    ),
                    "outcome_formula_versions_json": json.dumps(
                        payload["outcome_formula_versions"], sort_keys=True
                    ),
                }
            )
        temporary = path.with_suffix(".parquet.partial")
        pl.DataFrame(rows).write_parquet(temporary)
        temporary.replace(path)

    @staticmethod
    def _read_observations(path: Path) -> list[ResearchObservation]:
        output = []
        for row in pl.read_parquet(path).to_dicts():
            output.append(
                ResearchObservation.model_validate(
                    {
                        "identity_id": row["identity_id"],
                        "ticker": row["ticker"],
                        "trade_date": row["trade_date"],
                        "anchor_ts_utc": row["anchor_ts_utc"],
                        "features": json.loads(row["features_json"]),
                        "feature_available_at_utc": json.loads(
                            row["feature_available_at_utc_json"]
                        ),
                        "feature_formula_versions": json.loads(
                            row["feature_formula_versions_json"]
                        ),
                        "outcomes": json.loads(row["outcomes_json"]),
                        "outcome_available_at_utc": json.loads(
                            row["outcome_available_at_utc_json"]
                        ),
                        "outcome_formula_versions": json.loads(
                            row["outcome_formula_versions_json"]
                        ),
                    }
                )
            )
        return output

    @staticmethod
    def _write_json_atomic(path: Path, payload: Any) -> None:
        temporary = path.with_suffix(path.suffix + ".partial")
        temporary.write_text(
            json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8"
        )
        temporary.replace(path)

    @staticmethod
    def _hash(payload: Any) -> str:
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
