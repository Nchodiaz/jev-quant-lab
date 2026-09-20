from datetime import UTC, date, datetime, timedelta

import pytest

from jev_quant_lab.analysis.conditional import (
    CohortCondition,
    ConditionalCohortExplorer,
    ObservationAssembler,
    ResearchObservation,
)
from jev_quant_lab.analysis.matrix import MatrixFeatureSpec, ObservationMatrixBuilder
from jev_quant_lab.analysis.targets import TargetFactory, TargetValue
from jev_quant_lab.analysis.validation import (
    ConditionalRobustnessAnalyzer,
    ResamplingConfig,
)
from jev_quant_lab.domain.feature_request import FeatureValue
from jev_quant_lab.domain.universe import UniverseSpec
from jev_quant_lab.features.calculators import DEFAULT_CALCULATORS
from jev_quant_lab.features.provider import StoreFeatureProvider
from jev_quant_lab.features.service import FeatureService
from jev_quant_lab.services.demo_pit import DEMO_DATE, demo_pit_store
from jev_quant_lab.universe.builder import UniverseBuilder


def _event():
    spec = UniverseSpec(
        name="conditional",
        start_date=DEMO_DATE,
        end_date=DEMO_DATE,
        kind="runner_events",
        filters={"mode": "runner"},
        policy={"mode": "runner"},
    )
    return UniverseBuilder(demo_pit_store()).build(spec)[0]


def _observation(feature_value: float, outcome_value: float) -> ResearchObservation:
    event = _event()
    anchor = event.first_executable_ts_utc
    feature = FeatureValue(
        feature="float_rotation",
        ticker=event.ticker,
        as_of_utc=anchor,
        value=feature_value,
        available_at_utc=anchor,
        formula_version="dashfund_v1",
        source_state_hash="source",
    )
    target = TargetValue(
        identity_id=event.identity_id or event.ticker,
        ticker=event.ticker,
        trade_date=event.trade_date.isoformat(),
        anchor_ts_utc=anchor,
        target_name="forward_return_pct",
        horizon_minutes=60,
        value=outcome_value,
        outcome_available_at_utc=anchor + timedelta(minutes=60),
        source="test",
    )
    return ObservationAssembler.from_values(event, [feature], [target])


def test_conditional_explorer_compares_matched_and_baseline_without_optimization():
    observations = [
        _observation(0.5, -5.0),
        _observation(1.5, 5.0),
        _observation(2.5, 10.0),
        _observation(3.5, 20.0),
    ]
    result = ConditionalCohortExplorer().compare(
        observations,
        outcome="forward_return_pct_60m",
        conditions=[
            CohortCondition(feature="float_rotation", operator="gte", value=2.0)
        ],
        minimum_sample=2,
    )
    assert result["baseline"]["mean"] == 7.5
    assert result["matched"]["mean"] == 15.0
    assert result["coverage_pct"] == 50.0
    assert result["mean_delta_vs_baseline"] == 7.5
    assert result["meets_minimum_sample"] is True
    assert result["condition_hash"]
    assert result["observations_hash"]
    assert result["concentration"]["unique_tickers"] == 1
    assert result["concentration"]["top_ticker_observation_share_pct"] == 100.0
    assert result["concentration"]["mean_without_largest_winner"] == 10.0


def test_conditional_observation_rejects_future_features_and_nonfuture_targets():
    event = _event()
    anchor = event.first_executable_ts_utc
    common = {
        "identity_id": event.identity_id or event.ticker,
        "ticker": event.ticker,
        "trade_date": event.trade_date,
        "anchor_ts_utc": anchor,
        "feature_formula_versions": {"x": "v1"},
        "outcome_formula_versions": {"y": "v1"},
    }
    with pytest.raises(ValueError, match="not PIT"):
        ResearchObservation(
            **common,
            features={"x": 1.0},
            feature_available_at_utc={"x": anchor + timedelta(minutes=1)},
            outcomes={"y": 2.0},
            outcome_available_at_utc={"y": anchor + timedelta(minutes=2)},
        )
    with pytest.raises(ValueError, match="not strictly future"):
        ResearchObservation(
            **common,
            features={"x": 1.0},
            feature_available_at_utc={"x": anchor},
            outcomes={"y": 2.0},
            outcome_available_at_utc={"y": anchor},
        )


def test_between_condition_requires_ordered_numeric_bounds():
    with pytest.raises(ValueError, match="upper bound"):
        CohortCondition(
            feature="float_rotation",
            operator="between",
            value=2.0,
            second_value=1.0,
        )


def test_observation_matrix_keeps_incomplete_future_targets_explicitly_skipped():
    store = demo_pit_store()
    event = _event()
    service = FeatureService(StoreFeatureProvider(store, [event]), DEFAULT_CALCULATORS)
    builder = ObservationMatrixBuilder(service, target_factory=TargetFactory(store))
    complete = builder.build(
        [event],
        features=[MatrixFeatureSpec(name="move_from_prev_close_pct")],
        horizons_minutes=(330,),
        target_names=("forward_return_pct",),
    )
    assert len(complete.observations) == 1
    assert complete.skipped == []
    assert "forward_return_pct_330m" in complete.observations[0].outcomes

    incomplete = builder.build(
        [event],
        features=[MatrixFeatureSpec(name="move_from_prev_close_pct")],
        horizons_minutes=(600,),
        target_names=("forward_return_pct",),
    )
    assert incomplete.observations == []
    assert "incomplete_future_targets" in incomplete.skipped[0].reason


def _dated_observation(
    ticker: str, trade_date: date, feature: float, outcome: float
) -> ResearchObservation:
    anchor = datetime.combine(trade_date, datetime.min.time(), tzinfo=UTC)
    return ResearchObservation(
        identity_id=ticker,
        ticker=ticker,
        trade_date=trade_date,
        anchor_ts_utc=anchor,
        features={"x": feature},
        feature_available_at_utc={"x": anchor},
        feature_formula_versions={"x": "v1"},
        outcomes={"return_60m": outcome},
        outcome_available_at_utc={"return_60m": anchor + timedelta(minutes=60)},
        outcome_formula_versions={"return_60m": "v1"},
    )


def test_conditional_robustness_is_deterministic_and_time_clustered():
    observations = []
    for month, winner in [(1, 10.0), (2, 12.0), (3, 14.0)]:
        observations.extend(
            [
                _dated_observation("BASE", date(2025, month, 2), 1.0, 0.0),
                _dated_observation("MATCH", date(2025, month, 3), 3.0, winner),
            ]
        )
    condition = CohortCondition(feature="x", operator="gte", value=2.0)
    config = ResamplingConfig(iterations=200, seed=7, cluster_by="month")
    analyzer = ConditionalRobustnessAnalyzer()
    first = analyzer.evaluate(
        observations,
        outcome="return_60m",
        conditions=[condition],
        expected_direction="higher",
        resampling=config,
        time_slices=3,
    )
    second = analyzer.evaluate(
        observations,
        outcome="return_60m",
        conditions=[condition],
        expected_direction="higher",
        resampling=config,
        time_slices=3,
    )
    assert first == second
    assert first["observed_mean_delta_vs_baseline"] == 6.0
    assert first["cluster_bootstrap"]["cluster_count"] == 3
    assert first["cluster_bootstrap"]["iterations_successful"] == 200
    assert first["cluster_bootstrap"]["ci_lower"] > 0
    assert first["cluster_permutation"]["iterations_successful"] == 200
    assert 0.0 < first["cluster_permutation"]["directional_p_value"] <= 1.0
    assert first["cluster_permutation"]["permutable_cluster_count"] == 3
    assert first["temporal_slices"]["direction_stability_pct"] == 100.0
    assert first["leave_one_month_out"]["effect_summary"]["n"] == 3


def test_conditional_robustness_reports_insufficient_clusters():
    observation = _observation(2.0, 5.0)
    result = ConditionalRobustnessAnalyzer().evaluate(
        [observation],
        outcome="forward_return_pct_60m",
        conditions=[
            CohortCondition(feature="float_rotation", operator="gte", value=1.0)
        ],
        expected_direction="higher",
        resampling=ResamplingConfig(iterations=100, cluster_by="month"),
        time_slices=3,
    )
    assert result["cluster_bootstrap"]["ci_lower"] is None
    assert result["cluster_permutation"]["directional_p_value"] is None
    assert result["warnings"]
