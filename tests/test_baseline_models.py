from datetime import UTC, date, datetime, timedelta

import pytest

from jev_quant_lab.analysis.baselines import (
    BaselineModelConfig,
    TemporalBaselineEvaluator,
)
from jev_quant_lab.analysis.batch_matrix import BatchedObservationMatrixResult
from jev_quant_lab.analysis.conditional import ResearchObservation
from jev_quant_lab.analysis.matrix import (
    MatrixFeatureSpec,
    ObservationMatrixResult,
)
from jev_quant_lab.data.storage import LocalStore
from jev_quant_lab.domain.universe import UniverseSpec
from jev_quant_lab.features.registry import FeatureRegistry, RegisteredFeature
from jev_quant_lab.research.baseline_experiments import BaselineExperimentRunner
from jev_quant_lab.research.diagnostics import ExperimentDiagnostics
from jev_quant_lab.research.experiments import ExperimentRegistry
from jev_quant_lab.services.demo_pit import DEMO_DATE, demo_pit_store
from jev_quant_lab.universe.builder import UniverseBuilder


def _observations() -> list[ResearchObservation]:
    output = []
    start = date(2025, 1, 1)
    for day_index in range(12):
        trade_date = start + timedelta(days=day_index)
        anchor = datetime.combine(trade_date, datetime.min.time(), tzinfo=UTC)
        for sample_index, value in enumerate((-2.0, -1.0, 1.0, 2.0)):
            output.append(
                ResearchObservation(
                    identity_id=f"ID-{day_index}-{sample_index}",
                    ticker=f"T{sample_index}",
                    trade_date=trade_date,
                    anchor_ts_utc=anchor,
                    features={"signal": value, "scale": value * 0.5},
                    feature_available_at_utc={"signal": anchor, "scale": anchor},
                    feature_formula_versions={"signal": "v1", "scale": "v1"},
                    outcomes={"return_60m": value * 3.0 + day_index * 0.01},
                    outcome_available_at_utc={
                        "return_60m": anchor + timedelta(minutes=60)
                    },
                    outcome_formula_versions={"return_60m": "future_v1"},
                )
            )
    return output


def test_fixed_ridge_uses_expanding_temporal_folds_and_beats_dummy():
    config = BaselineModelConfig(
        task="regression",
        folds=3,
        minimum_train_observations=4,
        minimum_test_observations=4,
    )
    evaluator = TemporalBaselineEvaluator()
    first = evaluator.evaluate(
        _observations(),
        feature_names=["signal", "scale"],
        outcome="return_60m",
        config=config,
    )
    second = evaluator.evaluate(
        _observations(),
        feature_names=["signal", "scale"],
        outcome="return_60m",
        config=config,
    )
    assert first == second
    assert first["completed_folds"] == 3
    assert first["aggregate"]["model_mae"] < first["aggregate"]["dummy_mae"]
    assert first["model_selection_performed"] is False
    assert all(
        fold["train_end_date"] < fold["test_start_date"] for fold in first["folds"]
    )


def test_fixed_logistic_regression_is_temporal_and_auditable():
    result = TemporalBaselineEvaluator().evaluate(
        _observations(),
        feature_names=["signal"],
        outcome="return_60m",
        config=BaselineModelConfig(
            task="classification",
            folds=3,
            minimum_train_observations=4,
            minimum_test_observations=4,
            classification_threshold=0.0,
        ),
    )
    assert result["aggregate"]["model_accuracy"] > result["aggregate"]["dummy_accuracy"]
    assert result["aggregate"]["model_roc_auc"] == 1.0
    assert result["hyperparameters"]["logistic_c"] == 1.0
    assert result["point_in_time_verified"] is True


def test_baseline_rejects_mixed_feature_versions():
    observations = _observations()
    observations[-1] = observations[-1].model_copy(
        update={"feature_formula_versions": {"signal": "v2", "scale": "v1"}}
    )
    with pytest.raises(ValueError, match="Mixed feature formula versions"):
        TemporalBaselineEvaluator().evaluate(
            observations,
            feature_names=["signal"],
            outcome="return_60m",
            config=BaselineModelConfig(
                task="regression",
                folds=3,
                minimum_train_observations=4,
                minimum_test_observations=4,
            ),
        )


class _FakeFeatureService:
    def __init__(self):
        self.registry = FeatureRegistry()
        self.registry.register(
            RegisteredFeature(
                name="signal",
                family="test",
                description="Synthetic registered signal.",
                formula_version="v1",
                required_sources=("test",),
                implementation_status="phase1",
            )
        )


class _FakeMatrixBuilder:
    def __init__(self, observations):
        self.feature_service = _FakeFeatureService()
        self.observations = observations

    def build(self, *args, **kwargs):
        return ObservationMatrixResult(observations=self.observations, skipped=[])


def test_baseline_experiment_is_registered_and_failed_attempts_remain_counted(tmp_path):
    pit = demo_pit_store()
    spec = UniverseSpec(
        name="baseline_registry",
        start_date=DEMO_DATE,
        end_date=DEMO_DATE,
        kind="runner_events",
        filters={"mode": "runner"},
        policy={"mode": "runner"},
    )
    events = UniverseBuilder(pit).build(spec)
    store = LocalStore(tmp_path)
    runner = BaselineExperimentRunner(store, _FakeMatrixBuilder(_observations()))
    common = {
        "spec": spec,
        "events": [events[0]],
        "features": [MatrixFeatureSpec(name="signal")],
        "horizons_minutes": (60,),
        "target_name": "return",
        "outcome": "return_60m",
        "hypothesis": "A fixed linear baseline improves on a historical mean.",
        "partition": "discovery",
    }
    completed = runner.run(
        **common,
        config=BaselineModelConfig(
            task="regression",
            folds=3,
            minimum_train_observations=4,
            minimum_test_observations=4,
        ),
    )
    failed = runner.run(
        **common,
        config=BaselineModelConfig(
            task="regression",
            folds=3,
            minimum_train_observations=10_000,
            minimum_test_observations=4,
        ),
    )
    assert completed.status == "completed"
    assert completed.result["model_selection_performed"] is False
    assert failed.status == "failed"
    assert "No temporal fold" in failed.error
    assert ExperimentRegistry(store).status_counts(partition="discovery") == {
        "completed": 1,
        "failed": 1,
    }
    diagnostics = ExperimentDiagnostics(store).report(partition="discovery")
    assert diagnostics["baseline_completed_count"] == 1
    assert diagnostics["baseline_outperformance_count"] == 1


def test_baseline_experiment_consumes_materialized_matrix_directly(tmp_path):
    pit = demo_pit_store()
    spec = UniverseSpec(
        name="materialized_baseline",
        start_date=DEMO_DATE,
        end_date=DEMO_DATE,
        kind="runner_events",
        filters={"mode": "runner"},
        policy={"mode": "runner"},
    )
    event = UniverseBuilder(pit).build(spec)[0]
    event_hash = ExperimentRegistry.stable_hash([event.model_dump(mode="json")])
    definition = {
            "universe_spec": spec.model_dump(mode="json"),
            "event_hash": event_hash,
            "event_count": 1,
            "features": [
                {
                    "name": "signal",
                    "params": {},
                    "timeframe": "1m",
                    "session_scope": "auto",
                    "formula_version": "v1",
                }
            ],
            "horizons_minutes": [60],
            "target_names": ["return"],
            "target_formula_version": "future_v1",
            "partition": "discovery",
            "batch_days": 20,
            "formula_version": "batched_observation_matrix_v1",
        }
    observations = _observations()
    output_hash = ExperimentRegistry.stable_hash(
        {
            "observations": [row.model_dump(mode="json") for row in observations],
            "skipped": [],
        }
    )
    matrix = BatchedObservationMatrixResult(
        matrix_version=ExperimentRegistry.stable_hash(definition)[:16],
        output_hash=output_hash,
        artifact_path=tmp_path / "frozen-matrix",
        definition=definition,
        universe_spec=spec,
        events=[event],
        observations=observations,
        skipped=[],
        batches=[],
    )
    execution = BaselineExperimentRunner(LocalStore(tmp_path)).run_materialized(
        matrix,
        feature_names=["signal"],
        outcome="return_60m",
        hypothesis="The frozen fixed model improves on the historical mean.",
        config=BaselineModelConfig(
            task="regression",
            folds=3,
            minimum_train_observations=4,
            minimum_test_observations=4,
        ),
        partition="discovery",
    )
    assert execution.status == "completed"
    assert execution.result["matrix_audit"]["recalculated"] is False
    assert execution.result["matrix_audit"]["output_hash"] == output_hash
