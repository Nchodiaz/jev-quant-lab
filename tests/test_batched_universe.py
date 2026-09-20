from datetime import timedelta

import polars as pl
import pytest

from jev_quant_lab.analysis.batch_matrix import BatchedObservationMatrixBuilder
from jev_quant_lab.analysis.conditional import CohortCondition
from jev_quant_lab.analysis.matrix import MatrixFeatureSpec
from jev_quant_lab.data.repository import LakePITRepository
from jev_quant_lab.data.storage import LocalStore
from jev_quant_lab.domain.universe import UniverseSpec
from jev_quant_lab.research.experiments import (
    ConditionalExperimentRunner,
    ExperimentRegistry,
)
from jev_quant_lab.services.demo_pit import DEMO_DATE, demo_pit_store
from jev_quant_lab.universe.batch import BatchedUniverseBuilder
from jev_quant_lab.universe.builder import UniverseBuilder


def _write_models(path, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pl.DataFrame([row.model_dump(mode="python") for row in rows]).write_parquet(path)


def _two_day_lake(tmp_path) -> tuple[LocalStore, UniverseSpec]:
    source = demo_pit_store()
    second_date = DEMO_DATE + timedelta(days=1)
    second_bars = [
        bar.model_copy(
            update={
                "window_start_utc": bar.window_start_utc + timedelta(days=1),
                "window_end_utc": bar.window_end_utc + timedelta(days=1),
            }
        )
        for bar in source.minute_bars
    ]
    local = LocalStore(tmp_path)
    _write_models(
        tmp_path
        / "bronze"
        / "minute_bars"
        / f"trade_date={DEMO_DATE.isoformat()}"
        / "bars.parquet",
        source.minute_bars,
    )
    _write_models(
        tmp_path
        / "bronze"
        / "minute_bars"
        / f"trade_date={second_date.isoformat()}"
        / "bars.parquet",
        second_bars,
    )
    _write_models(
        tmp_path
        / "bronze"
        / "day_bars"
        / "trade_date=2024-12-31"
        / "bars.parquet",
        source.daily_bars,
    )
    local.write_silver_models(
        "reference_snapshots",
        source.reference_snapshots,
        key_fields=["ticker", "as_of_date", "available_from_utc"],
    )
    spec = UniverseSpec(
        name="two_day_runner",
        start_date=DEMO_DATE,
        end_date=second_date,
        kind="runner_events",
        filters={"mode": "runner"},
        policy={"mode": "runner"},
        metadata_policy={"max_market_cap_age_days": 7},
    )
    return local, spec


def test_batched_universe_matches_monolithic_and_persists(tmp_path):
    local, spec = _two_day_lake(tmp_path)
    repository = LakePITRepository(local)
    expected = UniverseBuilder(repository.load(spec.start_date, spec.end_date)).build(spec)
    result, path = BatchedUniverseBuilder(repository).build_and_persist(
        spec, batch_days=1
    )
    assert [row.model_dump(mode="json") for row in result.events] == [
        row.model_dump(mode="json") for row in expected
    ]
    assert len(result.batches) == 2
    assert all(batch.event_count > 0 for batch in result.batches)
    assert sum(batch.event_count for batch in result.batches) == len(expected)
    assert path.exists()


def test_repository_batch_bounds_are_validated(tmp_path):
    local, spec = _two_day_lake(tmp_path)
    repository = LakePITRepository(local)
    with pytest.raises(ValueError, match="batch_days"):
        list(repository.iter_load(spec.start_date, spec.end_date, batch_days=0))
    with pytest.raises(ValueError, match="end_date"):
        list(repository.iter_load(spec.end_date, spec.start_date))


def test_batched_observation_matrix_is_immutable_and_reloadable(tmp_path):
    local, spec = _two_day_lake(tmp_path)
    repository = LakePITRepository(local)
    events = BatchedUniverseBuilder(repository).build(spec, batch_days=1).events
    builder = BatchedObservationMatrixBuilder(repository)
    first = builder.build(
        spec,
        events,
        features=[MatrixFeatureSpec(name="move_from_prev_close_pct")],
        horizons_minutes=(330,),
        target_names=("forward_return_pct",),
        partition="discovery",
        batch_days=1,
    )
    assert len(first.batches) == 2
    assert len(first.observations) == 2
    assert len(first.skipped) == 2
    assert first.cache_hit is False
    assert first.output_hash
    assert first.universe_spec == spec
    assert first.events == events
    assert (first.artifact_path / "manifest.json").exists()
    assert (first.artifact_path / "events.json").exists()
    assert len(list(first.artifact_path.glob("batch=*/observations.parquet"))) == 2

    second = builder.build(
        spec,
        events,
        features=[MatrixFeatureSpec(name="move_from_prev_close_pct")],
        horizons_minutes=(330,),
        target_names=("forward_return_pct",),
        partition="discovery",
        batch_days=1,
    )
    assert second.cache_hit is True
    assert second.matrix_version == first.matrix_version
    assert [row.model_dump(mode="json") for row in second.observations] == [
        row.model_dump(mode="json") for row in first.observations
    ]
    loaded = builder.load(
        partition="discovery", matrix_version=first.matrix_version
    )
    assert loaded.output_hash == first.output_hash
    assert loaded.events == events
    tampered = loaded.model_copy(update={"observations": []})
    with pytest.raises(ValueError, match="artifact hash mismatch"):
        tampered.verify_integrity()
    assert builder.list_versions(partition="discovery") == [
        {
            "matrix_version": first.matrix_version,
            "observation_count": 2,
            "skipped_count": 2,
            "output_hash": first.output_hash,
            "features": ["move_from_prev_close_pct"],
            "target_names": ["forward_return_pct"],
            "horizons_minutes": [330],
            "artifact_path": str(first.artifact_path),
        }
    ]
    with pytest.raises(ValueError, match="lowercase hex"):
        builder.load(partition="discovery", matrix_version="NOT-A-VERSION")
    with pytest.raises(PermissionError, match="Partition firewall"):
        builder.build(
            spec,
            events,
            features=[MatrixFeatureSpec(name="move_from_prev_close_pct")],
            horizons_minutes=(330,),
            target_names=("forward_return_pct",),
            partition="final_holdout",
            caller="discovery",
            batch_days=1,
        )


def test_conditional_experiment_consumes_materialized_matrix_directly(tmp_path):
    local, spec = _two_day_lake(tmp_path)
    repository = LakePITRepository(local)
    events = BatchedUniverseBuilder(repository).build(spec, batch_days=1).events
    matrix = BatchedObservationMatrixBuilder(repository).build(
        spec,
        events,
        features=[MatrixFeatureSpec(name="move_from_prev_close_pct")],
        horizons_minutes=(330,),
        target_names=("forward_return_pct",),
        partition="discovery",
        batch_days=1,
    )
    execution = ConditionalExperimentRunner(local).run_materialized(
        matrix,
        outcome="forward_return_pct_330m",
        conditions=[
            CohortCondition(
                feature="move_from_prev_close_pct", operator="gte", value=-100.0
            )
        ],
        hypothesis="The frozen cohort has a different forward return distribution.",
        minimum_sample=1,
        partition="discovery",
    )
    assert execution.status == "completed"
    assert execution.result["matrix_audit"]["recalculated"] is False
    assert execution.result["matrix_audit"]["matrix_version"] == matrix.matrix_version
    assert ExperimentRegistry(local).status_counts(partition="discovery") == {
        "completed": 1
    }
