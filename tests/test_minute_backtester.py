from datetime import UTC, date, datetime, time, timedelta

import pytest

from jev_quant_lab.backtest.minute import (
    MinuteEventBacktester,
    MinuteFeatureSnapshot,
)
from jev_quant_lab.data.models import MinuteBar
from jev_quant_lab.domain.strategy_dsl import (
    EntrySpec,
    ExecutionSpec,
    ExitSpec,
    Side,
    StopSpec,
    StrategySpec,
    TargetSpec,
    TimeWindow,
    Trigger,
    ValidationSpec,
)
from jev_quant_lab.domain.universe import UniverseEvent

TRADE_DATE = date(2025, 1, 2)


def _event(first_executable: datetime | None = None) -> UniverseEvent:
    first = first_executable or datetime(2025, 1, 2, 14, 31, tzinfo=UTC)
    return UniverseEvent(
        universe_kind="runner_events",
        ticker="TEST",
        trade_date=TRADE_DATE,
        eligibility_ts_utc=datetime(2025, 1, 2, 14, 31, tzinfo=UTC),
        first_executable_ts_utc=first,
        eligibility_reason="test",
        prev_regular_close=8.0,
        qualification_price=10.0,
        identity_id="TEST-EVENT",
        source="demo",
    )


def _strategy(*, side: Side = Side.LONG) -> StrategySpec:
    return StrategySpec(
        name="fixed_cross",
        universe="frozen-universe-v1",
        side=side,
        entry=EntrySpec(
            window=TimeWindow(start_et=time(9, 30), end_et=time(10, 0)),
            trigger=Trigger(kind="cross_above", lhs="close", rhs="level"),
            price="next_bar_open",
        ),
        exit=ExitSpec(
            stop=StopSpec(kind="percent", value=5.0),
            target=TargetSpec(kind="rr", value=2.0),
            time_exit_et=time(10, 0),
        ),
        execution=ExecutionSpec(
            slippage_bps=10,
            commission_per_share=0.003,
            max_position_usd=10_000,
            same_bar_policy="worst_case",
        ),
        validation=ValidationSpec(
            min_trades=1,
            discovery_start=date(2025, 1, 1),
            discovery_end=date(2025, 1, 31),
            validation_start=date(2025, 2, 1),
            validation_end=date(2025, 2, 28),
            holdout_start=date(2025, 3, 1),
            holdout_end=date(2025, 3, 31),
        ),
    )


def _bars() -> list[MinuteBar]:
    start = datetime(2025, 1, 2, 14, 30, tzinfo=UTC)
    prices = [
        (9.7, 9.9, 9.6, 9.8),
        (9.8, 10.3, 9.7, 10.2),
        (10.3, 11.6, 10.2, 11.4),
        (11.4, 11.5, 11.0, 11.1),
    ]
    return [
        MinuteBar(
            ticker="TEST",
            window_start_utc=start + timedelta(minutes=index),
            window_end_utc=start + timedelta(minutes=index + 1),
            open=open_,
            high=high,
            low=low,
            close=close,
            volume=100_000,
            source="demo",
        )
        for index, (open_, high, low, close) in enumerate(prices)
    ]


def _snapshots(bars: list[MinuteBar]) -> list[MinuteFeatureSnapshot]:
    return [
        MinuteFeatureSnapshot(
            as_of_utc=bar.window_end_utc,
            values={"level": 10.0},
            available_at_utc={"level": bar.window_end_utc},
            formula_versions={"level": "test_v1"},
        )
        for bar in bars
    ]


def test_minute_backtester_executes_next_open_with_costs_and_target():
    bars = _bars()
    result = MinuteEventBacktester().run(
        _strategy(),
        _event(),
        bars,
        _snapshots(bars),
        universe_version="frozen-universe-v1",
        partition="discovery",
    )
    assert result.trade is not None
    assert result.trade.signal_ts_utc == bars[1].window_end_utc
    assert result.trade.entry_ts_utc == bars[2].window_start_utc
    assert result.trade.entry_quote == 10.3
    assert result.trade.exit_reason == "target"
    assert result.trade.slippage_cost > 0
    assert result.trade.commission_cost > 0
    assert result.trade.locate_cost == 0
    assert result.trade.net_pnl < result.trade.gross_pnl
    assert result.formula_version == "minute_event_backtest_v1"


def test_minute_backtester_does_not_reuse_preeligibility_cross():
    bars = _bars()
    result = MinuteEventBacktester().run(
        _strategy(),
        _event(first_executable=bars[2].window_end_utc),
        bars,
        _snapshots(bars),
        universe_version="frozen-universe-v1",
        partition="discovery",
    )
    assert result.trade is None
    assert result.no_trade_reason == "no_entry_signal"


def test_minute_snapshot_rejects_future_feature():
    as_of = datetime(2025, 1, 2, 14, 31, tzinfo=UTC)
    with pytest.raises(ValueError, match="Future feature"):
        MinuteFeatureSnapshot(
            as_of_utc=as_of,
            values={"level": 10.0},
            available_at_utc={"level": as_of + timedelta(minutes=1)},
            formula_versions={"level": "test_v1"},
        )


def test_final_holdout_requires_promotion_caller():
    strategy = _strategy()
    event = _event().model_copy(update={"trade_date": date(2025, 3, 2)})
    with pytest.raises(PermissionError, match="promotion"):
        MinuteEventBacktester().run(
            strategy,
            event,
            _bars(),
            _snapshots(_bars()),
            universe_version="frozen-universe-v1",
            partition="final_holdout",
        )
