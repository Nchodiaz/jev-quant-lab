import json
from datetime import UTC, date, datetime, timedelta

import pytest

from jev_quant_lab.analysis.cohorts import CohortAnalyzer
from jev_quant_lab.analysis.overhead import OverheadResistanceService
from jev_quant_lab.analysis.targets import TargetFactory
from jev_quant_lab.data.models import MinuteBar
from jev_quant_lab.data.storage import LocalStore
from jev_quant_lab.domain.universe import UniverseSpec
from jev_quant_lab.services.demo_pit import DEMO_DATE, demo_pit_store
from jev_quant_lab.universe.builder import UniverseBuilder


def spec(kind: str) -> UniverseSpec:
    mode = "runner" if kind == "runner_events" else "gapper"
    return UniverseSpec(
        name=mode,
        start_date=DEMO_DATE,
        end_date=DEMO_DATE,
        kind=kind,
        filters={"mode": mode},
        policy={"mode": mode},
    )


def test_cohort_analyzers_keep_modes_separate_and_require_close_scope():
    store = demo_pit_store()
    runners = UniverseBuilder(store).build(spec("runner_events"))
    gappers = UniverseBuilder(store).build(spec("gapper_events"))
    analyzer = CohortAnalyzer(store)
    runner_stats = analyzer.runner_stats(
        runners, close_scope="rth", require_complete_sessions=False
    )
    gapper_stats = analyzer.gapper_stats(gappers, require_complete_sessions=False)
    assert runner_stats["sample_count"] > 0
    assert runner_stats["close_scope"] == "rth"
    assert runner_stats["eligibility_to_hod"]["p90"] is not None
    assert runner_stats["peak_extension_from_prev_close"]["n"] > 0
    assert runner_stats["peak_to_close_fade"]["n"] > 0
    assert runner_stats["time_to_lod_minutes"]["n"] > 0
    assert runner_stats["probability_losing_session_vwap_pct"] is not None
    assert sum(runner_stats["path_label_pct"].values()) == pytest.approx(100.0)
    assert runner_stats["formula_version"] == "runner_cohort_v2"
    assert gapper_stats["sample_count"] > 0
    assert gapper_stats["open_to_hod"]["p25"] is not None
    assert gapper_stats["formula_version"] == "gapper_cohort_v2"
    with pytest.raises(ValueError, match="only gapper"):
        analyzer.gapper_stats(runners, require_complete_sessions=False)


def test_runner_vwap_loss_and_path_label_use_post_eligibility_bars():
    store = demo_pit_store()
    event = UniverseBuilder(store).build(spec("runner_events"))[0]
    start = datetime(2025, 1, 3, 0, 59, tzinfo=UTC)
    store.minute_bars.append(
        MinuteBar(
            ticker="RUNR",
            window_start_utc=start,
            window_end_utc=start + timedelta(minutes=1),
            open=6.0,
            high=6.5,
            low=4.5,
            close=5.0,
            volume=100_000,
            source="demo",
        )
    )
    result = CohortAnalyzer(store).runner_stats(
        [event], close_scope="extended", require_complete_sessions=False
    )
    assert result["probability_losing_session_vwap_pct"] == 100.0
    assert result["time_to_first_vwap_loss_minutes"]["n"] == 1
    assert result["path_label_pct"]["spike_and_fade"] == 100.0


def test_targets_are_future_records_and_holdout_firewall_applies(tmp_path):
    store = demo_pit_store()
    event = UniverseBuilder(store).build(spec("runner_events"))[0]
    targets = TargetFactory(store).for_event(event, horizons_minutes=(330,))
    assert targets
    assert all(target.outcome_available_at_utc > target.anchor_ts_utc for target in targets)
    assert TargetFactory(store).for_event(event, horizons_minutes=(600,)) == []
    local = LocalStore(tmp_path)
    path = local.persist_targets(targets, partition="discovery", caller="quant_engine")
    assert path.exists()
    with pytest.raises(PermissionError):
        local.persist_targets(targets, partition="final_holdout", caller="discovery")


def test_universe_event_versions_are_immutable(tmp_path):
    pit = demo_pit_store()
    universe_spec = spec("runner_events")
    events = UniverseBuilder(pit).build(universe_spec)
    local = LocalStore(tmp_path)
    path = local.persist_universe_events(universe_spec, events)
    assert path.exists()
    assert local.persist_universe_events(universe_spec, events) == path
    changed = [events[0].model_copy(update={"qualification_price": 999.0}), *events[1:]]
    with pytest.raises(FileExistsError, match="Immutable universe"):
        local.persist_universe_events(universe_spec, changed)


def test_cohort_analysis_is_immutable_and_registered(tmp_path):
    pit = demo_pit_store()
    universe_spec = spec("runner_events")
    events = UniverseBuilder(pit).build(universe_spec)
    result = CohortAnalyzer(pit).runner_stats(
        events, close_scope="rth", require_complete_sessions=False
    )
    local = LocalStore(tmp_path)
    path = local.persist_cohort_analysis(
        universe_spec,
        events,
        result,
        partition="discovery",
        parameters={"close_scope": "rth", "require_complete_sessions": False},
    )
    assert path.exists()
    assert local.persist_cohort_analysis(
        universe_spec,
        events,
        result,
        partition="discovery",
        parameters={"close_scope": "rth", "require_complete_sessions": False},
    ) == path
    artifact = json.loads(path.read_text(encoding="utf-8"))
    assert artifact["event_hash"]
    assert artifact["result_hash"]
    with local.connect() as connection:
        assert connection.execute(
            "SELECT count(*) FROM cohort_analysis_manifest"
        ).fetchone()[0] == 1
    changed = {**result, "sample_count": result["sample_count"] + 1}
    with pytest.raises(FileExistsError, match="Immutable cohort"):
        local.persist_cohort_analysis(
            universe_spec,
            events,
            changed,
            partition="discovery",
            parameters={"close_scope": "rth", "require_complete_sessions": False},
        )


def test_overhead_resistance_uses_only_prior_sessions():
    store = demo_pit_store()
    start = datetime(2025, 1, 1, 14, 30, tzinfo=UTC)
    store.minute_bars.extend(
        [
            MinuteBar(
                ticker="RUNR",
                window_start_utc=start + timedelta(minutes=index),
                window_end_utc=start + timedelta(minutes=index + 1),
                open=8 + index,
                high=8.5 + index,
                low=7.5 + index,
                close=8.2 + index,
                volume=2_000_000,
                source="demo",
            )
            for index in range(2)
        ]
    )
    as_of = datetime(2025, 1, 2, 14, 35, tzinfo=UTC)
    candidates = OverheadResistanceService(store).candidates(
        ticker="RUNR", as_of_utc=as_of
    )
    assert candidates[0].historical_date == date(2025, 1, 1)
    assert candidates[0].historical_total_volume == 4_000_000
    assert candidates[0].available_at_utc < as_of
