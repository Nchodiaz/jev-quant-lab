from jev_quant_lab.domain.feature_request import FeatureRequest
from jev_quant_lab.domain.universe import UniverseSpec
from jev_quant_lab.features.calculators import DEFAULT_CALCULATORS
from jev_quant_lab.features.provider import StoreFeatureProvider
from jev_quant_lab.features.service import FeatureService
from jev_quant_lab.services.demo_pit import DEMO_DATE, demo_pit_store
from jev_quant_lab.universe.builder import UniverseBuilder


def universe_spec(kind: str) -> UniverseSpec:
    mode = "runner" if kind == "runner_events" else "gapper"
    return UniverseSpec(
        name=f"demo_{mode}",
        start_date=DEMO_DATE,
        end_date=DEMO_DATE,
        kind=kind,
        filters={"mode": mode},
        policy={"mode": mode},
    )


def test_demo_builds_both_universes_and_computes_audited_feature():
    store = demo_pit_store()
    runner_events = UniverseBuilder(store).build(universe_spec("runner_events"))
    gapper_events = UniverseBuilder(store).build(universe_spec("gapper_events"))
    assert runner_events
    assert gapper_events
    assert all(event.universe_kind == "runner_events" for event in runner_events)
    assert all(event.eligibility_ts_utc.hour >= 9 for event in gapper_events)

    event = runner_events[0]
    service = FeatureService(StoreFeatureProvider(store, runner_events), DEFAULT_CALCULATORS)
    result = service.compute(
        FeatureRequest(
            feature="move_from_prev_close_pct",
            ticker=event.ticker,
            as_of_utc=event.first_executable_ts_utc,
            universe_event_id=event.identity_id,
            requested_by="test",
        )
    )
    assert result.available_at_utc <= result.as_of_utc
    assert result.source
    assert result.formula_version
