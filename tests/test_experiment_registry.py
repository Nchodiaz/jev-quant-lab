import json

import pytest

from jev_quant_lab.analysis.conditional import CohortCondition
from jev_quant_lab.analysis.matrix import MatrixFeatureSpec, ObservationMatrixBuilder
from jev_quant_lab.analysis.targets import TargetFactory
from jev_quant_lab.analysis.validation import ResamplingConfig
from jev_quant_lab.data.storage import LocalStore
from jev_quant_lab.domain.universe import UniverseSpec
from jev_quant_lab.features.calculators import DEFAULT_CALCULATORS
from jev_quant_lab.features.provider import StoreFeatureProvider
from jev_quant_lab.features.service import FeatureService
from jev_quant_lab.research.diagnostics import ExperimentDiagnostics
from jev_quant_lab.research.experiments import (
    ConditionalExperimentRunner,
    ExperimentRegistry,
)
from jev_quant_lab.services.demo_pit import DEMO_DATE, demo_pit_store
from jev_quant_lab.universe.builder import UniverseBuilder


def _setup(tmp_path):
    pit = demo_pit_store()
    spec = UniverseSpec(
        name="experiment_runner",
        start_date=DEMO_DATE,
        end_date=DEMO_DATE,
        kind="runner_events",
        filters={"mode": "runner"},
        policy={"mode": "runner"},
    )
    events = UniverseBuilder(pit).build(spec)
    service = FeatureService(StoreFeatureProvider(pit, events), DEFAULT_CALCULATORS)
    store = LocalStore(tmp_path)
    runner = ConditionalExperimentRunner(
        store,
        ObservationMatrixBuilder(service, TargetFactory(pit)),
    )
    return store, runner, spec, events


def _run(
    runner,
    spec,
    events,
    *,
    horizon=330,
    caller="quant_engine",
    partition="discovery",
    robustness=False,
):
    return runner.run(
        spec=spec,
        events=[events[0]],
        features=[MatrixFeatureSpec(name="move_from_prev_close_pct")],
        horizons_minutes=(horizon,),
        target_names=("forward_return_pct",),
        outcome=f"forward_return_pct_{horizon}m",
        conditions=[
            CohortCondition(
                feature="move_from_prev_close_pct", operator="gte", value=19.0
            )
        ],
        hypothesis="Higher eligibility move retains positive forward return.",
        minimum_sample=1,
        partition=partition,
        caller=caller,
        resampling=(
            ResamplingConfig(iterations=100, cluster_by="month")
            if robustness
            else None
        ),
    )


def test_registry_counts_repeated_successes_and_failures(tmp_path):
    store, runner, spec, events = _setup(tmp_path)
    first = _run(runner, spec, events)
    second = _run(runner, spec, events)
    failed = _run(runner, spec, events, horizon=600)

    assert first.status == "completed"
    assert second.status == "completed"
    assert first.experiment_id != second.experiment_id
    assert first.artifact_path == second.artifact_path
    assert failed.status == "failed"
    assert failed.error == "no_complete_observations"
    assert failed.skipped

    registry = ExperimentRegistry(store)
    assert registry.status_counts(partition="discovery") == {
        "completed": 2,
        "failed": 1,
    }
    recent = registry.recent(partition="discovery", limit=2)
    assert len(recent) == 2
    assert {row["status"] for row in recent} <= {"completed", "failed"}
    with store.connect() as connection:
        assert connection.execute("SELECT count(*) FROM experiments").fetchone()[0] == 3
        assert connection.execute(
            "SELECT count(*) FROM experiment_events"
        ).fetchone()[0] == 6

    failed_event_path = next(
        (
            tmp_path
            / "gold"
            / "discovery"
            / "experiments"
            / failed.experiment_id
            / "events"
        ).glob("*.json")
    )
    payloads = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in failed_event_path.parent.glob("*.json")
    ]
    terminal = next(payload for payload in payloads if payload["status"] == "failed")
    assert terminal["result"]["skipped_count"] == 1

    diagnostics = ExperimentDiagnostics(store).report(partition="discovery")
    assert diagnostics["registered_attempt_count"] == 3
    assert diagnostics["unique_definition_count"] == 2
    assert diagnostics["repeated_definition_attempt_count"] == 1
    assert diagnostics["bonferroni_alpha_per_registered_attempt"] == pytest.approx(
        0.05 / 3
    )
    assert diagnostics["effect_delta_summary"]["n"] == 2
    assert diagnostics["concentration_warning_count"] == 2
    assert diagnostics["feature_test_counts"] == {"move_from_prev_close_pct": 3}
    assert diagnostics["warnings"]


def test_experiment_terminal_state_and_partition_firewall(tmp_path):
    store, runner, spec, events = _setup(tmp_path)
    completed = _run(runner, spec, events)
    with pytest.raises(ValueError, match="terminal outcome"):
        ExperimentRegistry(store).record_outcome(
            completed.experiment_id,
            status="rejected",
            error="cannot replace a completed result",
        )
    with pytest.raises(PermissionError, match="Partition firewall"):
        _run(
            runner,
            spec,
            events,
            caller="discovery",
            partition="final_holdout",
        )


def test_experiment_can_attach_frozen_condition_robustness(tmp_path):
    store, runner, spec, events = _setup(tmp_path)
    execution = _run(runner, spec, events, robustness=True)
    assert execution.status == "completed"
    robustness = execution.result["robustness"]
    assert robustness["formula_version"] == "conditional_robustness_v2"
    assert robustness["cluster_bootstrap"]["iterations_successful"] == 0
    assert robustness["cluster_permutation"]["iterations_successful"] == 0
    assert robustness["warnings"]
    diagnostics = ExperimentDiagnostics(store).report(partition="discovery")
    assert diagnostics["robustness_experiment_count"] == 1
    assert diagnostics["unavailable_bootstrap_count"] == 1
    assert diagnostics["robustness_without_valid_permutation_count"] == 1


def test_resampling_family_reports_bh_and_conservative_by_adjustments(tmp_path):
    diagnostics = ExperimentDiagnostics(LocalStore(tmp_path))
    rows = [
        {
            "experiment_id": "first",
            "outcome": "return_60m",
            "cluster_by": "month",
            "expected_direction": "higher",
            "observed_effect": 2.0,
            "directional_p_value": 0.01,
            "iterations": 999,
        },
        {
            "experiment_id": "second",
            "outcome": "return_60m",
            "cluster_by": "month",
            "expected_direction": "higher",
            "observed_effect": 1.0,
            "directional_p_value": 0.04,
            "iterations": 999,
        },
        {
            "experiment_id": "third",
            "outcome": "return_60m",
            "cluster_by": "month",
            "expected_direction": "lower",
            "observed_effect": -0.5,
            "directional_p_value": 0.20,
            "iterations": 999,
        },
    ]
    result = diagnostics._resampling_fdr(rows, nominal_alpha=0.05)
    assert result["eligible_test_count"] == 3
    assert result["family_count"] == 1
    family = result["families"][0]
    assert family["bh_discovery_count"] == 1
    assert family["by_discovery_count"] == 0
    assert family["tests"][0]["bh_adjusted_p_value"] == pytest.approx(0.03)
    assert family["tests"][0]["by_adjusted_p_value"] == pytest.approx(0.055)
