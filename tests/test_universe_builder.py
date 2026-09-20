from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from jev_quant_lab.backtest.engine import assert_signal_after_eligibility
from jev_quant_lab.data.models import CorporateAction, DailyBar, MinuteBar, ReferenceSnapshot
from jev_quant_lab.data.pit_store import InMemoryPITStore
from jev_quant_lab.domain.universe import UniverseSpec
from jev_quant_lab.universe.builder import UniverseBuilder

ET = ZoneInfo("America/New_York")
DAY = date(2025, 1, 2)


def bar(at_et: str, *, high: float, close: float, volume: int, open_: float | None = None):
    start = datetime.fromisoformat(f"{DAY}T{at_et}:00").replace(tzinfo=ET).astimezone(UTC)
    return MinuteBar(
        ticker="TEST",
        window_start_utc=start,
        window_end_utc=start + timedelta(minutes=1),
        open=open_ if open_ is not None else close,
        high=high,
        low=min(close, open_ if open_ is not None else close),
        close=close,
        volume=volume,
        source="demo",
    )


def snapshot(*, stale=False, as_of_date=DAY):
    return ReferenceSnapshot(
        ticker="TEST",
        as_of_date=as_of_date,
        available_from_utc=datetime(2025, 1, 1, tzinfo=UTC),
        market_cap=100_000_000,
        security_type="CS",
        primary_exchange="XNAS",
        stale=stale,
    )


def spec(kind="runner_events", **metadata):
    if kind == "runner_events":
        filters = {"mode": "runner"}
        policy = {"mode": "runner"}
    else:
        filters = {"mode": "gapper"}
        policy = {"mode": "gapper"}
    return UniverseSpec(
        name="test",
        start_date=DAY,
        end_date=DAY,
        kind=kind,
        filters=filters,
        policy=policy,
        metadata_policy={"point_in_time": True, **metadata},
    )


def store(bars, *, snapshots=None, actions=None, previous_close=10.0):
    return InMemoryPITStore(
        minute_bars=bars,
        daily_bars=[
            DailyBar(
                ticker="TEST",
                trade_date=date(2024, 12, 31),
                open=10,
                high=10,
                low=10,
                close=previous_close,
                volume=100,
            )
        ],
        reference_snapshots=snapshots if snapshots is not None else [snapshot()],
        corporate_actions=actions or [],
    )


def test_runner_eligibility_waits_until_all_conditions_are_true_on_closed_bar():
    bars = [
        bar("04:00", high=12.1, close=11.8, volume=400_000),
        bar("04:01", high=11.9, close=11.8, volume=600_000),
        bar("04:02", high=12.2, close=12.0, volume=1),
    ]
    event = UniverseBuilder(store(bars)).build(spec())[0]
    assert event.eligibility_ts_utc == bars[2].window_end_utc
    assert event.first_move_threshold_ts_utc == bars[0].window_end_utc
    assert event.first_volume_threshold_ts_utc == bars[2].window_end_utc
    assert event.cumulative_volume_at_eligibility == 1_000_001


def test_runner_membership_is_sticky_and_signal_before_eligibility_is_rejected():
    bars = [
        bar("04:00", high=11.0, close=11.0, volume=900_000),
        bar("04:01", high=12.0, close=11.5, volume=100_001),
        bar("04:02", high=11.0, close=10.5, volume=1),
    ]
    event = UniverseBuilder(store(bars)).build(spec())[0]
    assert event.is_member_at(bars[2].window_end_utc)
    with pytest.raises(PermissionError):
        assert_signal_after_eligibility(bars[0].window_end_utc, event.eligibility_ts_utc)


def test_gapper_only_exists_at_0930_and_first_m1_execution_is_0931():
    bars = [
        bar("09:28", high=11.0, close=11.0, volume=600_000),
        bar("09:29", high=11.5, close=11.5, volume=400_001),
        bar("09:30", open_=12.5, high=13.0, close=12.7, volume=10),
    ]
    event = UniverseBuilder(store(bars)).build(spec("gapper_events"))[0]
    expected = datetime(2025, 1, 2, 9, 30, tzinfo=ET).astimezone(UTC)
    assert event.eligibility_ts_utc == expected
    assert event.first_executable_ts_utc == bars[2].window_end_utc
    assert not event.is_member_at(expected - timedelta(microseconds=1))


@pytest.mark.parametrize("snapshots", [[], [snapshot(stale=True)]])
def test_missing_or_stale_market_cap_does_not_qualify(snapshots):
    bars = [bar("04:00", high=12.1, close=12.0, volume=1_000_001)]
    assert UniverseBuilder(store(bars, snapshots=snapshots)).build(spec()) == []


def test_configured_market_cap_age_rejects_old_snapshot():
    bars = [bar("04:00", high=12.1, close=12.0, volume=1_000_001)]
    old = snapshot(as_of_date=date(2024, 1, 1))
    assert UniverseBuilder(store(bars, snapshots=[old])).build(
        spec(max_market_cap_age_days=30)
    ) == []


@pytest.mark.parametrize(
    ("action", "raw_close", "expected"),
    [
        (CorporateAction(ticker="TEST", action_type="split", execution_date=DAY, split_from=1, split_to=2), 20.0, 10.0),
        (CorporateAction(ticker="TEST", action_type="reverse_split", execution_date=DAY, split_from=10, split_to=1), 1.0, 10.0),
    ],
)
def test_previous_close_is_adjusted_for_splits_and_reverse_splits(action, raw_close, expected):
    pit = store([], actions=[action], previous_close=raw_close)
    assert pit.previous_regular_close("TEST", DAY)[0] == expected


def test_adjusted_previous_close_drives_runner_move():
    action = CorporateAction(
        ticker="TEST", action_type="reverse_split", execution_date=DAY, split_from=10, split_to=1
    )
    bars = [bar("04:00", high=12.0, close=12.0, volume=1_000_001)]
    event = UniverseBuilder(store(bars, actions=[action], previous_close=1.0)).build(spec())[0]
    assert event.prev_regular_close == 10.0
    assert event.move_from_prev_close_pct_at_eligibility == pytest.approx(20.0)
