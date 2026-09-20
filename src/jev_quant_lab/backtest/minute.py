from __future__ import annotations

import hashlib
import json
import math
from datetime import date, datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, model_validator

from jev_quant_lab.data.models import MinuteBar
from jev_quant_lab.domain.strategy_dsl import Condition, Operator, Side, StrategySpec
from jev_quant_lab.domain.universe import UniverseEvent

EASTERN = ZoneInfo("America/New_York")


class MinuteFeatureSnapshot(BaseModel):
    """PIT feature values visible at one completed minute bar."""

    as_of_utc: datetime
    values: dict[str, Any] = Field(default_factory=dict)
    available_at_utc: dict[str, datetime] = Field(default_factory=dict)
    formula_versions: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_point_in_time(self):
        if self.as_of_utc.tzinfo is None or self.as_of_utc.utcoffset() is None:
            raise ValueError("Snapshot as_of_utc must be timezone-aware")
        if set(self.values) != set(self.available_at_utc):
            raise ValueError("Every snapshot value requires an availability timestamp")
        if set(self.values) != set(self.formula_versions):
            raise ValueError("Every snapshot value requires a formula version")
        for name, available_at in self.available_at_utc.items():
            if available_at.tzinfo is None or available_at.utcoffset() is None:
                raise ValueError(f"Feature availability must be timezone-aware: {name}")
            if available_at > self.as_of_utc:
                raise ValueError(f"Future feature in minute snapshot: {name}")
        for name, value in self.values.items():
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError(f"Non-finite feature in minute snapshot: {name}")
        return self


class MinuteTrade(BaseModel):
    identity_id: str
    ticker: str
    trade_date: date
    partition: Literal["discovery", "validation", "final_holdout"]
    signal_ts_utc: datetime
    entry_ts_utc: datetime
    exit_ts_utc: datetime
    side: Literal["long", "short"]
    entry_quote: float
    entry_fill: float
    exit_quote: float
    exit_fill: float
    shares: int
    stop_price: float
    target_price: float
    exit_reason: str
    gross_pnl: float
    slippage_cost: float
    commission_cost: float
    locate_cost: float
    net_pnl: float
    net_return_pct: float
    mfe_pct: float
    mae_pct: float
    holding_minutes: float


class MinuteBacktestResult(BaseModel):
    strategy_name: str
    strategy_version: int
    strategy_hash: str
    universe_version: str
    partition: Literal["discovery", "validation", "final_holdout"]
    event_id: str
    trade_date: date
    evaluated_bar_count: int
    signal_count: int
    trade: MinuteTrade | None = None
    no_trade_reason: str | None = None
    formula_version: str = "minute_event_backtest_v1"


class MinuteEventBacktester:
    """Execute one frozen DSL strategy against one event with completed M1 bars."""

    def run(
        self,
        strategy: StrategySpec,
        event: UniverseEvent,
        bars: list[MinuteBar],
        snapshots: list[MinuteFeatureSnapshot],
        *,
        universe_version: str,
        partition: Literal["discovery", "validation", "final_holdout"],
        caller: Literal["research", "validation", "promotion"] = "research",
    ) -> MinuteBacktestResult:
        self._validate_scope(
            strategy,
            event,
            universe_version=universe_version,
            partition=partition,
            caller=caller,
        )
        ordered = sorted(bars, key=lambda row: row.window_start_utc)
        self._validate_bars(event, ordered)
        snapshot_by_time = {row.as_of_utc: row for row in snapshots}
        if len(snapshot_by_time) != len(snapshots):
            raise ValueError("Duplicate minute feature snapshot timestamp")

        evaluated = 0
        signal_count = 0
        previous_values: dict[str, Any] | None = None
        for index, bar in enumerate(ordered):
            if bar.window_end_utc < event.first_executable_ts_utc:
                continue
            local_time = bar.window_end_utc.astimezone(EASTERN).time().replace(tzinfo=None)
            window = strategy.entry.window
            if local_time < window.start_et or local_time > window.end_et:
                continue
            values = self._values(bar, snapshot_by_time.get(bar.window_end_utc))
            evaluated += 1
            if self._entry_matches(strategy, values, previous_values):
                signal_count += 1
                if strategy.entry.price == "next_bar_open":
                    if index + 1 >= len(ordered):
                        return self._empty_result(
                            strategy,
                            event,
                            universe_version,
                            partition,
                            evaluated,
                            signal_count,
                            "no_next_bar_for_entry",
                        )
                    entry_index = index + 1
                    entry_quote = ordered[entry_index].open
                    entry_ts = ordered[entry_index].window_start_utc
                    scan_index = entry_index
                else:
                    entry_index = index
                    entry_quote = bar.close
                    entry_ts = bar.window_end_utc
                    scan_index = index + 1
                if entry_ts < event.first_executable_ts_utc:
                    raise PermissionError("Entry precedes event first executable timestamp")
                trade = self._execute_trade(
                    strategy,
                    event,
                    ordered,
                    snapshot_by_time,
                    signal_ts=bar.window_end_utc,
                    entry_ts=entry_ts,
                    entry_quote=entry_quote,
                    entry_index=entry_index,
                    scan_index=scan_index,
                    partition=partition,
                )
                if trade is None:
                    return self._empty_result(
                        strategy,
                        event,
                        universe_version,
                        partition,
                        evaluated,
                        signal_count,
                        "same_bar_ambiguity_skipped",
                    )
                return MinuteBacktestResult(
                    strategy_name=strategy.name,
                    strategy_version=strategy.version,
                    strategy_hash=self._strategy_hash(strategy),
                    universe_version=universe_version,
                    partition=partition,
                    event_id=event.identity_id or f"{event.ticker}-{event.trade_date}",
                    trade_date=event.trade_date,
                    evaluated_bar_count=evaluated,
                    signal_count=signal_count,
                    trade=trade,
                )
            previous_values = values
        return self._empty_result(
            strategy,
            event,
            universe_version,
            partition,
            evaluated,
            signal_count,
            "no_entry_signal",
        )

    def _execute_trade(
        self,
        strategy: StrategySpec,
        event: UniverseEvent,
        bars: list[MinuteBar],
        snapshots: dict[datetime, MinuteFeatureSnapshot],
        *,
        signal_ts: datetime,
        entry_ts: datetime,
        entry_quote: float,
        entry_index: int,
        scan_index: int,
        partition: Literal["discovery", "validation", "final_holdout"],
    ) -> MinuteTrade | None:
        side = strategy.side.value
        direction = 1.0 if strategy.side == Side.LONG else -1.0
        execution = strategy.execution
        slip = execution.slippage_bps / 10_000.0
        entry_fill = entry_quote * (1.0 + direction * slip)
        entry_values = self._values(
            bars[entry_index], snapshots.get(bars[entry_index].window_end_utc)
        )
        stop_price = self._stop_price(strategy, entry_fill, entry_values)
        target_price = self._target_price(
            strategy, entry_fill, stop_price, entry_values
        )
        self._validate_exit_geometry(side, entry_fill, stop_price, target_price)
        shares = int(execution.max_position_usd // entry_fill)
        if shares < 1:
            raise ValueError("max_position_usd is too small for one share")

        highs = []
        lows = []
        exit_quote = None
        exit_ts = None
        exit_reason = None
        for bar in bars[scan_index:]:
            highs.append(bar.high)
            lows.append(bar.low)
            hit_stop = bar.low <= stop_price if side == "long" else bar.high >= stop_price
            hit_target = (
                bar.high >= target_price if side == "long" else bar.low <= target_price
            )
            if hit_stop and hit_target:
                policy = execution.same_bar_policy
                if policy == "skip":
                    return None
                stop_first = policy in {"worst_case", "stop_first"}
                exit_quote = stop_price if stop_first else target_price
                exit_reason = "stop_same_bar" if stop_first else "target_same_bar"
                exit_ts = bar.window_end_utc
                break
            if hit_stop:
                exit_quote = stop_price
                exit_reason = "stop"
                exit_ts = bar.window_end_utc
                break
            if hit_target:
                exit_quote = target_price
                exit_reason = "target"
                exit_ts = bar.window_end_utc
                break
            time_exit = strategy.exit.time_exit_et
            if time_exit is not None:
                local_end = bar.window_end_utc.astimezone(EASTERN).time().replace(tzinfo=None)
                if local_end >= time_exit:
                    exit_quote = bar.close
                    exit_reason = "time_exit"
                    exit_ts = bar.window_end_utc
                    break
        if exit_quote is None:
            final = bars[-1]
            exit_quote = final.close
            exit_reason = "end_of_data"
            exit_ts = final.window_end_utc
            if not highs:
                highs.append(final.high)
                lows.append(final.low)

        exit_fill = exit_quote * (1.0 - direction * slip)
        gross_pnl = direction * (exit_quote - entry_quote) * shares
        execution_pnl = direction * (exit_fill - entry_fill) * shares
        commission = execution.commission_per_share * shares * 2.0
        locate = execution.locate_cost_per_share * shares if side == "short" else 0.0
        net_pnl = execution_pnl - commission - locate
        favorable = (
            (max(highs) - entry_fill) / entry_fill
            if side == "long"
            else (entry_fill - min(lows)) / entry_fill
        )
        adverse = (
            (min(lows) - entry_fill) / entry_fill
            if side == "long"
            else (entry_fill - max(highs)) / entry_fill
        )
        return MinuteTrade(
            identity_id=event.identity_id or event.ticker,
            ticker=event.ticker,
            trade_date=event.trade_date,
            partition=partition,
            signal_ts_utc=signal_ts,
            entry_ts_utc=entry_ts,
            exit_ts_utc=exit_ts,
            side=side,
            entry_quote=entry_quote,
            entry_fill=entry_fill,
            exit_quote=exit_quote,
            exit_fill=exit_fill,
            shares=shares,
            stop_price=stop_price,
            target_price=target_price,
            exit_reason=exit_reason,
            gross_pnl=gross_pnl,
            slippage_cost=max(0.0, gross_pnl - execution_pnl),
            commission_cost=commission,
            locate_cost=locate,
            net_pnl=net_pnl,
            net_return_pct=100.0 * net_pnl / (entry_fill * shares),
            mfe_pct=100.0 * favorable,
            mae_pct=100.0 * adverse,
            holding_minutes=(exit_ts - entry_ts).total_seconds() / 60.0,
        )

    @staticmethod
    def _values(
        bar: MinuteBar, snapshot: MinuteFeatureSnapshot | None
    ) -> dict[str, Any]:
        values = {
            "open": bar.open,
            "high": bar.high,
            "low": bar.low,
            "close": bar.close,
            "volume": bar.volume,
            "transactions": bar.transactions,
        }
        if snapshot is not None:
            values.update(snapshot.values)
        return values

    def _entry_matches(
        self,
        strategy: StrategySpec,
        current: dict[str, Any],
        previous: dict[str, Any] | None,
    ) -> bool:
        entry = strategy.entry
        if not all(self._condition(row, current) for row in entry.all):
            return False
        if entry.any and not any(self._condition(row, current) for row in entry.any):
            return False
        if not all(self._condition(row, current) for row in entry.trigger.confirmation):
            return False
        lhs = self._required(current, entry.trigger.lhs)
        rhs = self._operand(current, entry.trigger.rhs)
        kind = entry.trigger.kind
        if kind in {"close_above"}:
            return lhs > rhs
        if kind in {"close_below"}:
            return lhs < rhs
        if previous is None:
            return False
        previous_lhs = self._required(previous, entry.trigger.lhs)
        previous_rhs = self._operand(previous, entry.trigger.rhs)
        if kind in {"cross_above", "reclaim", "breakout"}:
            return previous_lhs <= previous_rhs and lhs > rhs
        return previous_lhs >= previous_rhs and lhs < rhs

    def _condition(self, condition: Condition, values: dict[str, Any]) -> bool:
        actual = self._required(values, condition.feature)
        expected = condition.value
        operations = {
            Operator.GT: lambda: actual > expected,
            Operator.GTE: lambda: actual >= expected,
            Operator.LT: lambda: actual < expected,
            Operator.LTE: lambda: actual <= expected,
            Operator.EQ: lambda: actual == expected,
            Operator.NE: lambda: actual != expected,
            Operator.BETWEEN: lambda: expected[0] <= actual <= expected[1],
            Operator.IN: lambda: actual in expected,
        }
        try:
            return bool(operations[condition.op]())
        except (IndexError, TypeError) as exc:
            raise ValueError(f"Invalid condition value for {condition.feature}") from exc

    @staticmethod
    def _required(values: dict[str, Any], name: str) -> Any:
        if name not in values or values[name] is None:
            raise ValueError(f"Missing PIT input for strategy: {name}")
        return values[name]

    def _operand(self, values: dict[str, Any], operand: str | float) -> float:
        return float(self._required(values, operand)) if isinstance(operand, str) else operand

    def _stop_price(
        self, strategy: StrategySpec, entry: float, values: dict[str, Any]
    ) -> float:
        spec = strategy.exit.stop
        direction = 1.0 if strategy.side == Side.LONG else -1.0
        if spec.kind == "percent":
            return entry * (1.0 - direction * float(spec.value) / 100.0)
        if spec.kind == "fixed_cents":
            return entry - direction * float(spec.value)
        if spec.kind == "atr":
            return entry - direction * float(spec.value) * float(self._required(values, "atr"))
        return float(self._required(values, str(spec.value)))

    def _target_price(
        self,
        strategy: StrategySpec,
        entry: float,
        stop: float,
        values: dict[str, Any],
    ) -> float:
        spec = strategy.exit.target
        direction = 1.0 if strategy.side == Side.LONG else -1.0
        if spec.kind == "percent":
            return entry * (1.0 + direction * float(spec.value) / 100.0)
        if spec.kind == "fixed_cents":
            return entry + direction * float(spec.value)
        if spec.kind == "rr":
            return entry + direction * abs(entry - stop) * float(spec.value)
        return float(self._required(values, str(spec.value)))

    @staticmethod
    def _validate_exit_geometry(
        side: str, entry: float, stop: float, target: float
    ) -> None:
        valid = stop < entry < target if side == "long" else target < entry < stop
        if not valid:
            raise ValueError("Stop/target geometry is inconsistent with strategy side")

    @staticmethod
    def _validate_bars(event: UniverseEvent, bars: list[MinuteBar]) -> None:
        if not bars:
            raise ValueError("Minute backtest requires bars")
        previous_end = None
        for bar in bars:
            if bar.ticker != event.ticker:
                raise ValueError("Backtest bar ticker does not match universe event")
            if bar.window_end_utc.astimezone(EASTERN).date() != event.trade_date:
                raise ValueError("Backtest bar date does not match universe event")
            if previous_end is not None and bar.window_start_utc < previous_end:
                raise ValueError("Minute bars overlap or are duplicated")
            previous_end = bar.window_end_utc

    @staticmethod
    def _validate_scope(
        strategy: StrategySpec,
        event: UniverseEvent,
        *,
        universe_version: str,
        partition: str,
        caller: str,
    ) -> None:
        if strategy.universe != universe_version:
            raise ValueError("Strategy universe version does not match backtest universe")
        if partition == "final_holdout" and caller != "promotion":
            raise PermissionError("Final Holdout is accessible only to promotion evaluation")
        validation = strategy.validation
        bounds = {
            "discovery": (validation.discovery_start, validation.discovery_end),
            "validation": (validation.validation_start, validation.validation_end),
            "final_holdout": (validation.holdout_start, validation.holdout_end),
        }
        start, end = bounds[partition]
        if not start <= event.trade_date <= end:
            raise ValueError(f"Event date lies outside strategy {partition} bounds")

    @classmethod
    def _empty_result(
        cls,
        strategy: StrategySpec,
        event: UniverseEvent,
        universe_version: str,
        partition: Literal["discovery", "validation", "final_holdout"],
        evaluated: int,
        signal_count: int,
        reason: str,
    ) -> MinuteBacktestResult:
        return MinuteBacktestResult(
            strategy_name=strategy.name,
            strategy_version=strategy.version,
            strategy_hash=cls._strategy_hash(strategy),
            universe_version=universe_version,
            partition=partition,
            event_id=event.identity_id or f"{event.ticker}-{event.trade_date}",
            trade_date=event.trade_date,
            evaluated_bar_count=evaluated,
            signal_count=signal_count,
            no_trade_reason=reason,
        )

    @staticmethod
    def _strategy_hash(strategy: StrategySpec) -> str:
        return hashlib.sha256(
            json.dumps(
                strategy.model_dump(mode="json"),
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
