from datetime import UTC, date, datetime, timedelta

import pytest

from jev_quant_lab.backtest.minute import MinuteBacktestResult, MinuteTrade
from jev_quant_lab.validation.strategy import (
    CostScenario,
    CostSensitivityAnalyzer,
    StrategyPerformanceAnalyzer,
    WalkForwardAnalyzer,
)


def _result(day_index: int, pnl: float, *, ticker: str = "TEST") -> MinuteBacktestResult:
    trade_date = date(2025, 1, 1) + timedelta(days=day_index)
    entry_ts = datetime.combine(trade_date, datetime.min.time(), tzinfo=UTC)
    shares = 100
    entry = 10.0
    exit_ = entry + pnl / shares
    trade = MinuteTrade(
        identity_id=f"ID-{day_index}",
        ticker=ticker,
        trade_date=trade_date,
        partition="validation",
        signal_ts_utc=entry_ts,
        entry_ts_utc=entry_ts,
        exit_ts_utc=entry_ts + timedelta(minutes=5),
        side="long",
        entry_quote=entry,
        entry_fill=entry,
        exit_quote=exit_,
        exit_fill=exit_,
        shares=shares,
        stop_price=9.5,
        target_price=11.0,
        exit_reason="time_exit",
        gross_pnl=pnl,
        slippage_cost=0.0,
        commission_cost=0.0,
        locate_cost=0.0,
        net_pnl=pnl,
        net_return_pct=100.0 * pnl / (entry * shares),
        mfe_pct=max(0.0, 100.0 * pnl / (entry * shares)),
        mae_pct=min(0.0, 100.0 * pnl / (entry * shares)),
        holding_minutes=5.0,
    )
    return MinuteBacktestResult(
        strategy_name="fixed",
        strategy_version=1,
        strategy_hash="strategy-hash",
        universe_version="universe-v1",
        partition="validation",
        event_id=f"EVENT-{day_index}",
        trade_date=trade_date,
        evaluated_bar_count=5,
        signal_count=1,
        trade=trade,
    )


def test_strategy_performance_includes_costs_drawdown_and_concentration():
    results = [_result(0, -100.0), _result(1, 200.0), _result(2, 50.0, ticker="ALT")]
    report = StrategyPerformanceAnalyzer().summarize(results)
    assert report["trade_count"] == 3
    assert report["net_total_pnl_usd"] == 150.0
    assert report["net_expectancy_usd"] == 50.0
    assert report["max_drawdown_usd"] == 100.0
    assert report["net_profit_factor"] == 2.5
    assert report["top_ticker_absolute_pnl_share_pct"] == pytest.approx(300 / 350 * 100)


def test_declared_cost_sensitivity_never_selects_a_scenario():
    results = [_result(0, 100.0), _result(1, 100.0)]
    report = CostSensitivityAnalyzer().evaluate(
        results,
        [
            CostScenario(name="base", slippage_bps=0, commission_per_share=0),
            CostScenario(
                name="stressed", slippage_bps=50, commission_per_share=0.01
            ),
        ],
    )
    assert report["selection_performed"] is False
    assert report["scenarios"][0]["net_total_pnl_usd"] == pytest.approx(200.0)
    assert report["scenarios"][1]["net_total_pnl_usd"] < 200.0


def test_walk_forward_keeps_strategy_frozen_and_orders_folds():
    results = [_result(index, 10.0 + index) for index in range(8)]
    report = WalkForwardAnalyzer().evaluate(results, folds=3)
    assert report["fold_count"] == 3
    assert report["strategy_refit_performed"] is False
    assert all(
        row["train_end_date"] < row["test_start_date"] for row in report["folds"]
    )
    assert report["all_test_folds_profitable"] is True


def test_strategy_report_rejects_mixed_strategy_versions():
    first = _result(0, 10.0)
    second = _result(1, 10.0).model_copy(update={"strategy_hash": "other"})
    with pytest.raises(ValueError, match="mix strategy"):
        StrategyPerformanceAnalyzer().summarize([first, second])
