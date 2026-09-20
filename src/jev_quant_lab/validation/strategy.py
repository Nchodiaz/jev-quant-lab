from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date
from typing import Any

from pydantic import BaseModel, Field

from jev_quant_lab.backtest.minute import MinuteBacktestResult, MinuteTrade
from jev_quant_lab.validation.metrics import expectancy, max_drawdown, profit_factor


class CostScenario(BaseModel):
    name: str = Field(min_length=1)
    slippage_bps: float = Field(ge=0)
    commission_per_share: float = Field(ge=0)
    locate_cost_per_share: float = Field(default=0.0, ge=0)


class StrategyPerformanceAnalyzer:
    """Aggregate a frozen strategy run; never selects parameters or models."""

    def summarize(self, results: list[MinuteBacktestResult]) -> dict[str, Any]:
        if not results:
            raise ValueError("Strategy performance requires event results")
        strategy_hashes = {row.strategy_hash for row in results}
        universe_versions = {row.universe_version for row in results}
        partitions = {row.partition for row in results}
        if len(strategy_hashes) != 1:
            raise ValueError("Cannot mix strategy versions in one performance report")
        if len(universe_versions) != 1:
            raise ValueError("Cannot mix universe versions in one performance report")
        if len(partitions) != 1:
            raise ValueError("Cannot mix research partitions in one performance report")
        trades = sorted(
            [row.trade for row in results if row.trade is not None],
            key=lambda row: (row.entry_ts_utc, row.identity_id),
        )
        net_pnls = [row.net_pnl for row in trades]
        gross_pnls = [row.gross_pnl for row in trades]
        equity = []
        running = 0.0
        for value in net_pnls:
            running += value
            equity.append(running)
        no_trade_reasons = Counter(
            row.no_trade_reason for row in results if row.trade is None
        )
        ticker_pnl: dict[str, float] = defaultdict(float)
        month_pnl: dict[str, float] = defaultdict(float)
        ticker_absolute_pnl: dict[str, float] = defaultdict(float)
        month_absolute_pnl: dict[str, float] = defaultdict(float)
        for trade in trades:
            ticker_pnl[trade.ticker] += trade.net_pnl
            month_pnl[trade.trade_date.strftime("%Y-%m")] += trade.net_pnl
            ticker_absolute_pnl[trade.ticker] += abs(trade.net_pnl)
            month_absolute_pnl[trade.trade_date.strftime("%Y-%m")] += abs(
                trade.net_pnl
            )
        absolute_pnl = sum(abs(row.net_pnl) for row in trades)
        return {
            "strategy_hash": next(iter(strategy_hashes)),
            "universe_version": next(iter(universe_versions)),
            "partition": next(iter(partitions)),
            "event_count": len(results),
            "trade_count": len(trades),
            "no_trade_count": len(results) - len(trades),
            "no_trade_reasons": dict(sorted(no_trade_reasons.items())),
            "win_rate_pct": (
                100.0 * sum(value > 0 for value in net_pnls) / len(net_pnls)
                if net_pnls
                else None
            ),
            "gross_expectancy_usd": expectancy(gross_pnls),
            "net_expectancy_usd": expectancy(net_pnls),
            "net_profit_factor": profit_factor(net_pnls),
            "net_total_pnl_usd": sum(net_pnls),
            "max_drawdown_usd": max_drawdown([0.0, *equity]),
            "average_net_return_pct": expectancy(
                [row.net_return_pct for row in trades]
            ),
            "average_mfe_pct": expectancy([row.mfe_pct for row in trades]),
            "average_mae_pct": expectancy([row.mae_pct for row in trades]),
            "average_holding_minutes": expectancy(
                [row.holding_minutes for row in trades]
            ),
            "slippage_cost_usd": sum(row.slippage_cost for row in trades),
            "commission_cost_usd": sum(row.commission_cost for row in trades),
            "locate_cost_usd": sum(row.locate_cost for row in trades),
            "top_ticker_absolute_pnl_share_pct": self._top_absolute_share(
                ticker_absolute_pnl, absolute_pnl
            ),
            "top_month_absolute_pnl_share_pct": self._top_absolute_share(
                month_absolute_pnl, absolute_pnl
            ),
            "ticker_net_pnl": dict(sorted(ticker_pnl.items())),
            "month_net_pnl": dict(sorted(month_pnl.items())),
            "formula_version": "strategy_performance_v1",
        }

    @staticmethod
    def _top_absolute_share(values: dict[str, float], total: float) -> float | None:
        if not values or total == 0:
            return None
        return 100.0 * max(abs(value) for value in values.values()) / total


class CostSensitivityAnalyzer:
    def evaluate(
        self,
        results: list[MinuteBacktestResult],
        scenarios: list[CostScenario],
    ) -> dict[str, Any]:
        if not scenarios or len({row.name for row in scenarios}) != len(scenarios):
            raise ValueError("Cost scenarios must be a non-empty uniquely named list")
        trades = [row.trade for row in results if row.trade is not None]
        output = []
        for scenario in scenarios:
            pnls = [self._net_pnl(trade, scenario) for trade in trades]
            output.append(
                {
                    **scenario.model_dump(mode="json"),
                    "trade_count": len(pnls),
                    "net_total_pnl_usd": sum(pnls),
                    "net_expectancy_usd": expectancy(pnls),
                    "net_profit_factor": profit_factor(pnls),
                    "profitable": sum(pnls) > 0 if pnls else False,
                }
            )
        return {
            "scenarios": output,
            "all_scenarios_profitable": all(row["profitable"] for row in output),
            "formula_version": "declared_cost_sensitivity_v1",
            "selection_performed": False,
        }

    @staticmethod
    def _net_pnl(trade: MinuteTrade, scenario: CostScenario) -> float:
        direction = 1.0 if trade.side == "long" else -1.0
        slip = scenario.slippage_bps / 10_000.0
        entry_fill = trade.entry_quote * (1.0 + direction * slip)
        exit_fill = trade.exit_quote * (1.0 - direction * slip)
        execution_pnl = direction * (exit_fill - entry_fill) * trade.shares
        commission = scenario.commission_per_share * trade.shares * 2.0
        locate = (
            scenario.locate_cost_per_share * trade.shares
            if trade.side == "short"
            else 0.0
        )
        return execution_pnl - commission - locate


class WalkForwardAnalyzer:
    """Report a frozen strategy across expanding chronological event windows."""

    def evaluate(
        self, results: list[MinuteBacktestResult], *, folds: int = 3
    ) -> dict[str, Any]:
        if folds < 2 or folds > 10:
            raise ValueError("folds must be between 2 and 10")
        dates = sorted({row.trade_date for row in results})
        if len(dates) < folds + 1:
            raise ValueError(f"Walk-forward requires at least {folds + 1} event dates")
        blocks = self._split_ordered(dates, folds + 1)
        output = []
        analyzer = StrategyPerformanceAnalyzer()
        for fold_index in range(1, len(blocks)):
            train_dates = {
                value for block in blocks[:fold_index] for value in block
            }
            test_dates = set(blocks[fold_index])
            train = [row for row in results if row.trade_date in train_dates]
            test = [row for row in results if row.trade_date in test_dates]
            output.append(
                {
                    "fold": fold_index,
                    "train_start_date": min(train_dates).isoformat(),
                    "train_end_date": max(train_dates).isoformat(),
                    "test_start_date": min(test_dates).isoformat(),
                    "test_end_date": max(test_dates).isoformat(),
                    "train": analyzer.summarize(train),
                    "test": analyzer.summarize(test),
                }
            )
        return {
            "fold_count": len(output),
            "folds": output,
            "all_test_folds_profitable": all(
                row["test"]["net_total_pnl_usd"] > 0 for row in output
            ),
            "formula_version": "frozen_strategy_walk_forward_v1",
            "strategy_refit_performed": False,
        }

    @staticmethod
    def _split_ordered(values: list[date], parts: int) -> list[list[date]]:
        quotient, remainder = divmod(len(values), parts)
        output = []
        start = 0
        for index in range(parts):
            size = quotient + (1 if index < remainder else 0)
            output.append(values[start : start + size])
            start += size
        return output
