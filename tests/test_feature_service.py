from datetime import UTC, datetime

import pytest

from jev_quant_lab.domain.feature_request import FeatureRequest
from jev_quant_lab.features.service import FeatureService


class Provider:
    def source_state(self, request, required_sources):
        return {"required_sources": required_sources, "x": 2}


def calc(source_state, params):
    return {"value": source_state["x"] * params.get("k", 1), "available_at_utc": TS}


TS = datetime(2025, 1, 2, 12, 0, tzinfo=UTC)


def test_registered_feature_is_cached():
    service = FeatureService(Provider(), {"move_from_prev_close_pct": calc})
    req = FeatureRequest(feature="move_from_prev_close_pct", ticker="TEST", as_of_utc=TS, requested_by="test")
    first = service.compute(req)
    second = service.compute(req)
    assert first.value == 2
    assert first.cache_hit is False
    assert second.cache_hit is True


def test_unknown_feature_rejected():
    service = FeatureService(Provider(), {})
    req = FeatureRequest(feature="made_up_magic_indicator", ticker="TEST", as_of_utc=TS, requested_by="test")
    with pytest.raises(KeyError):
        service.compute(req)


def test_future_available_value_rejected():
    def bad_calc(source_state, params):
        return {
            "value": 1,
            "available_at_utc": datetime(2025, 1, 2, 12, 1, tzinfo=UTC),
        }

    service = FeatureService(Provider(), {"move_from_prev_close_pct": bad_calc})
    req = FeatureRequest(feature="move_from_prev_close_pct", ticker="TEST", as_of_utc=TS, requested_by="test")
    with pytest.raises(ValueError, match="available_at > as_of"):
        service.compute(req)


def test_registry_rejects_unbounded_or_unknown_parameters():
    service = FeatureService(Provider(), {"rsi": calc})
    too_large = FeatureRequest(
        feature="rsi",
        ticker="TEST",
        as_of_utc=TS,
        params={"period": 101},
        requested_by="test",
    )
    unknown = FeatureRequest(
        feature="rsi",
        ticker="TEST",
        as_of_utc=TS,
        params={"python": "exec"},
        requested_by="test",
    )
    with pytest.raises(ValueError, match="above maximum"):
        service.compute(too_large)
    with pytest.raises(ValueError, match="unsupported_parameter"):
        service.compute(unknown)
