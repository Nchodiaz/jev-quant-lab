from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from jev_quant_lab.data.models import DailyBar, FundamentalFact, MinuteBar, ReferenceSnapshot
from jev_quant_lab.data.pit_store import InMemoryPITStore
from jev_quant_lab.domain.feature_request import FeatureRequest
from jev_quant_lab.features.calculators import DEFAULT_CALCULATORS, FeatureDataUnavailable
from jev_quant_lab.features.provider import StoreFeatureProvider
from jev_quant_lab.features.registry import FeatureRegistry, RegisteredFeature
from jev_quant_lab.features.service import FeatureService, MemoryFeatureCache

ET = ZoneInfo("America/New_York")
AS_OF = datetime(2025, 1, 2, 9, 32, tzinfo=ET).astimezone(UTC)


def minute(at: str, *, high: float, low: float, close: float, volume: int) -> MinuteBar:
    start = datetime.fromisoformat(f"2025-01-02T{at}:00").replace(tzinfo=ET).astimezone(UTC)
    return MinuteBar(
        ticker="TEST",
        window_start_utc=start,
        window_end_utc=start + timedelta(minutes=1),
        open=close,
        high=high,
        low=low,
        close=close,
        volume=volume,
        source="demo",
    )


def make_store(*, reference=True, facts=None):
    bars = [
        minute("09:28", high=11, low=10, close=10.5, volume=100),
        minute("09:29", high=12, low=10.5, close=11.5, volume=200),
        minute("09:30", high=50, low=11, close=12, volume=300),
        minute("09:31", high=13, low=11.5, close=12.5, volume=400),
    ]
    snapshots = []
    if reference:
        snapshots = [
            ReferenceSnapshot(
                ticker="TEST",
                as_of_date=date(2025, 1, 2),
                available_from_utc=datetime(2025, 1, 1, tzinfo=UTC),
                market_cap=100_000_000,
                shares_outstanding=10_000_000,
                float_shares=5_000_000,
                security_type="CS",
                primary_exchange="XNAS",
                source="demo_reference",
            )
        ]
    return InMemoryPITStore(
        minute_bars=bars,
        daily_bars=[
            DailyBar(ticker="TEST", trade_date=date(2025, 1, 1), open=10, high=11, low=9, close=10, volume=1_000)
        ],
        reference_snapshots=snapshots,
        fundamental_facts=facts or [],
    )


def compute(store, feature, *, as_of=AS_OF, params=None, scope="extended"):
    service = FeatureService(StoreFeatureProvider(store), DEFAULT_CALCULATORS)
    return service.compute(
        FeatureRequest(
            feature=feature,
            ticker="TEST",
            as_of_utc=as_of,
            params=params or {},
            session_scope=scope,
            requested_by="test",
        )
    )


def test_m1_feature_uses_only_bars_closed_by_as_of():
    inside_bar = datetime(2025, 1, 2, 9, 30, 30, tzinfo=ET).astimezone(UTC)
    result = compute(make_store(), "hod_so_far", as_of=inside_bar)
    assert result.value == 12
    assert result.available_at_utc <= inside_bar


def test_pmh_and_hod_are_known_so_far_not_final_values():
    store = make_store()
    preopen = datetime(2025, 1, 2, 9, 30, tzinfo=ET).astimezone(UTC)
    assert compute(store, "pm_high_so_far", as_of=preopen).value == 12
    assert compute(store, "hod_so_far", as_of=preopen).value == 12
    assert compute(store, "hod_so_far", as_of=AS_OF).value == 50


def test_fundamental_is_unavailable_before_filing_available_from():
    fact = FundamentalFact(
        ticker="TEST",
        metric="cash",
        value=2_000_000,
        source="massive_financials",
        filing_date=date(2025, 1, 3),
        available_from_utc=datetime(2025, 1, 3, 21, 0, tzinfo=UTC),
    )
    with pytest.raises(FeatureDataUnavailable):
        compute(make_store(facts=[fact]), "cash_and_equivalents_pit")
    later = datetime(2025, 1, 4, 12, 0, tzinfo=UTC)
    # Add a same-day completed bar so the provider can still satisfy bar-based catalog state.
    result = compute(make_store(facts=[fact]), "cash_and_equivalents_pit", as_of=later)
    assert result.value == 2_000_000
    assert result.available_at_utc == fact.available_from_utc


@pytest.mark.parametrize("feature", ["float_shares_pit", "shares_outstanding_pit"])
def test_missing_float_or_os_fails_explicitly(feature):
    with pytest.raises(FeatureDataUnavailable, match="unavailable"):
        compute(make_store(reference=False), feature)


def test_feature_result_contains_audit_contract():
    result = compute(make_store(), "moving_average", params={"kind": "sma", "period": 2})
    assert result.feature_name == "moving_average"
    assert result.params == {"kind": "sma", "period": 2, "source": "close"}
    assert result.source == ["demo", "demo_reference"]
    assert result.formula_version == "v1"
    assert result.cache_hit is False


def test_formula_version_change_logically_invalidates_cache():
    cache = MemoryFeatureCache()
    provider = StoreFeatureProvider(make_store())
    request = FeatureRequest(
        feature="versioned",
        ticker="TEST",
        as_of_utc=AS_OF,
        requested_by="test",
    )

    def registry(version):
        result = FeatureRegistry()
        result.register(
            RegisteredFeature(
                name="versioned",
                family="test",
                description="test",
                formula_version=version,
                required_sources=("bars",),
                implementation_status="phase1",
            )
        )
        return result

    calls = {"count": 0}

    def calculator(source_state, params):
        calls["count"] += 1
        return {"value": calls["count"], "available_at_utc": AS_OF}

    first_service = FeatureService(provider, {"versioned": calculator}, registry("v1"), cache)
    assert first_service.compute(request).value == 1
    assert first_service.compute(request).cache_hit is True
    second_service = FeatureService(provider, {"versioned": calculator}, registry("v2"), cache)
    assert second_service.compute(request).value == 2
    assert calls["count"] == 2


def test_source_state_change_invalidates_cache():
    store = make_store()
    cache = MemoryFeatureCache()
    service = FeatureService(StoreFeatureProvider(store), DEFAULT_CALCULATORS, cache=cache)
    request = FeatureRequest(
        feature="hod_so_far", ticker="TEST", as_of_utc=AS_OF, requested_by="test"
    )
    assert service.compute(request).cache_hit is False
    assert service.compute(request).cache_hit is True
    store.minute_bars[-1].high = 14
    assert service.compute(request).cache_hit is False
