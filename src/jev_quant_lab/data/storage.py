import hashlib
import json
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import polars as pl
from pydantic import BaseModel

from jev_quant_lab.config import settings


class LocalStore:
    def __init__(self, root: Path | None = None):
        self.root = Path(root or settings.data_dir)
        for layer in ("raw", "bronze", "silver", "gold", "cache"):
            (self.root / layer).mkdir(parents=True, exist_ok=True)
        for partition in ("discovery", "validation", "final_holdout"):
            (self.root / "gold" / partition).mkdir(parents=True, exist_ok=True)
        self.db_path = self.root / "research.duckdb"

    def connect(self):
        connection = duckdb.connect(str(self.db_path))
        self._initialize(connection)
        return connection

    @staticmethod
    def _initialize(connection) -> None:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS ingestion_manifest (
                dataset VARCHAR NOT NULL,
                trade_date DATE NOT NULL,
                raw_path VARCHAR NOT NULL,
                raw_sha256 VARCHAR NOT NULL,
                bronze_path VARCHAR NOT NULL,
                row_count BIGINT NOT NULL,
                ingested_at_utc TIMESTAMPTZ DEFAULT current_timestamp,
                PRIMARY KEY (dataset, trade_date, raw_sha256)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS cohort_analysis_manifest (
                analysis_version VARCHAR PRIMARY KEY,
                universe_version VARCHAR NOT NULL,
                universe_kind VARCHAR NOT NULL,
                formula_version VARCHAR NOT NULL,
                event_count BIGINT NOT NULL,
                event_hash VARCHAR NOT NULL,
                artifact_path VARCHAR NOT NULL,
                registered_at_utc TIMESTAMPTZ DEFAULT current_timestamp
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS experiments (
                experiment_id VARCHAR PRIMARY KEY,
                partition VARCHAR NOT NULL,
                experiment_kind VARCHAR NOT NULL,
                definition_hash VARCHAR NOT NULL,
                definition_path VARCHAR NOT NULL,
                created_at_utc TIMESTAMPTZ DEFAULT current_timestamp
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS experiment_events (
                event_id VARCHAR PRIMARY KEY,
                experiment_id VARCHAR NOT NULL,
                status VARCHAR NOT NULL,
                payload_path VARCHAR NOT NULL,
                recorded_at_utc TIMESTAMPTZ DEFAULT current_timestamp
            )
            """
        )

    def record_ingestion(
        self,
        *,
        dataset: str,
        trade_date: date,
        raw_path: Path,
        raw_sha256: str,
        bronze_path: Path,
        row_count: int,
    ) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO ingestion_manifest
                (dataset, trade_date, raw_path, raw_sha256, bronze_path, row_count)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [dataset, trade_date, str(raw_path), raw_sha256, str(bronze_path), row_count],
            )

    def parquet_path(self, layer: str, name: str) -> Path:
        return self.root / layer / f"{name}.parquet"

    def research_partition_path(self, partition: str, caller: str = "research") -> Path:
        allowed = {"discovery", "validation", "final_holdout"}
        if partition not in allowed:
            raise ValueError(f"Unknown research partition: {partition}")
        if caller in {"discovery", "jev"} and partition != "discovery":
            raise PermissionError(f"Partition firewall: {caller} cannot access {partition}")
        return self.root / "gold" / partition

    def write_silver_models(
        self,
        dataset: str,
        rows: list[BaseModel],
        *,
        key_fields: list[str],
    ) -> Path:
        if not rows:
            raise ValueError("Cannot persist an empty Silver dataset")
        destination = self.root / "silver" / dataset / "records.parquet"
        destination.parent.mkdir(parents=True, exist_ok=True)
        incoming = pl.DataFrame([row.model_dump(mode="python") for row in rows])
        if destination.exists():
            incoming = pl.concat(
                [pl.read_parquet(destination), incoming], how="diagonal_relaxed"
            )
        incoming = incoming.unique(subset=key_fields, keep="last", maintain_order=True)
        temporary = destination.with_suffix(".parquet.partial")
        incoming.write_parquet(temporary)
        temporary.replace(destination)
        return destination

    def persist_universe_events(self, spec: Any, events: list[BaseModel]) -> Path:
        spec_json = spec.model_dump(mode="json")
        version = hashlib.sha256(
            json.dumps(spec_json, sort_keys=True).encode("utf-8")
        ).hexdigest()[:16]
        root = self.root / "silver" / "universe_events" / f"version={version}"
        root.mkdir(parents=True, exist_ok=True)
        destination = root / "events.parquet"
        manifest = root / "manifest.json"
        events_json = [event.model_dump(mode="json") for event in events]
        manifest_payload = {
            "universe_version": version,
            "spec": spec_json,
            "event_count": len(events),
            "events_hash": hashlib.sha256(
                json.dumps(events_json, sort_keys=True).encode("utf-8")
            ).hexdigest(),
        }
        if manifest.exists():
            existing = json.loads(manifest.read_text(encoding="utf-8"))
            if existing != manifest_payload:
                raise FileExistsError("Immutable universe version already exists with other data")
            return destination
        rows = [
            {**event.model_dump(mode="python"), "universe_version": version}
            for event in events
        ]
        if rows:
            pl.DataFrame(rows).write_parquet(destination)
        else:
            pl.DataFrame({"universe_version": []}, schema={"universe_version": pl.String}).write_parquet(
                destination
            )
        manifest.write_text(
            json.dumps(manifest_payload, indent=2, sort_keys=True), encoding="utf-8"
        )
        return destination

    def persist_targets(
        self,
        rows: list[BaseModel],
        *,
        partition: str,
        caller: str = "quant_engine",
    ) -> Path:
        root = self.research_partition_path(partition, caller=caller) / "targets"
        root.mkdir(parents=True, exist_ok=True)
        destination = root / "target_matrix.parquet"
        incoming = pl.DataFrame([row.model_dump(mode="python") for row in rows])
        if destination.exists():
            incoming = pl.concat(
                [pl.read_parquet(destination), incoming], how="diagonal_relaxed"
            )
        incoming = incoming.unique(
            subset=[
                "identity_id",
                "trade_date",
                "anchor_ts_utc",
                "target_name",
                "horizon_minutes",
                "formula_version",
            ],
            keep="last",
        )
        temporary = destination.with_suffix(".parquet.partial")
        incoming.write_parquet(temporary)
        temporary.replace(destination)
        return destination

    def persist_cohort_analysis(
        self,
        spec: Any,
        events: list[BaseModel],
        result: dict[str, Any],
        *,
        partition: str,
        caller: str = "quant_engine",
        parameters: dict[str, Any] | None = None,
    ) -> Path:
        """Persist a reproducible cohort aggregate and register its full lineage."""
        if not events:
            raise ValueError("Cannot persist a cohort analysis without events")
        formula_version = result.get("formula_version")
        if not isinstance(formula_version, str) or not formula_version:
            raise ValueError("Cohort result must declare formula_version")

        spec_json = spec.model_dump(mode="json")
        event_rows = [event.model_dump(mode="json") for event in events]
        event_hash = self._stable_hash(event_rows)
        universe_version = self._stable_hash(spec_json)[:16]
        identity = {
            "universe_version": universe_version,
            "event_hash": event_hash,
            "formula_version": formula_version,
            "parameters": parameters or {},
        }
        analysis_version = self._stable_hash(identity)[:16]
        root = (
            self.research_partition_path(partition, caller=caller)
            / "cohorts"
            / f"version={analysis_version}"
        )
        root.mkdir(parents=True, exist_ok=True)
        destination = root / "analysis.json"
        manifest = {
            "analysis_version": analysis_version,
            "universe_version": universe_version,
            "universe_kind": spec.kind,
            "universe_spec": spec_json,
            "formula_version": formula_version,
            "parameters": parameters or {},
            "event_count": len(event_rows),
            "event_hash": event_hash,
            "result_hash": self._stable_hash(result),
            "result": result,
        }
        canonical_manifest = json.loads(json.dumps(manifest, sort_keys=True))
        if destination.exists():
            existing = json.loads(destination.read_text(encoding="utf-8"))
            if existing != canonical_manifest:
                raise FileExistsError(
                    "Immutable cohort analysis version already exists with other data"
                )
        else:
            temporary = destination.with_suffix(".json.partial")
            temporary.write_text(
                json.dumps(canonical_manifest, indent=2, sort_keys=True), encoding="utf-8"
            )
            temporary.replace(destination)

        with self.connect() as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO cohort_analysis_manifest
                (analysis_version, universe_version, universe_kind, formula_version,
                 event_count, event_hash, artifact_path)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    analysis_version,
                    universe_version,
                    spec.kind,
                    formula_version,
                    len(event_rows),
                    event_hash,
                    str(destination),
                ],
            )
        return destination

    @staticmethod
    def _stable_hash(payload: Any) -> str:
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
