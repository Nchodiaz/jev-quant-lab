from __future__ import annotations

from datetime import datetime, timedelta

from pydantic import BaseModel

from jev_quant_lab.data.pit_store import InMemoryPITStore
from jev_quant_lab.domain.universe import UniverseEvent


class TargetValue(BaseModel):
    identity_id: str
    ticker: str
    trade_date: str
    anchor_ts_utc: datetime
    target_name: str
    horizon_minutes: int
    value: float
    outcome_available_at_utc: datetime
    source: str
    formula_version: str = "future_path_v1"


class TargetFactory:
    """Future outcomes; these records must never be exposed by FeatureService."""

    def __init__(self, store: InMemoryPITStore):
        self.store = store

    def for_event(
        self, event: UniverseEvent, horizons_minutes: tuple[int, ...] = (5, 15, 30, 60)
    ) -> list[TargetValue]:
        bars = [
            bar
            for bar in self.store.all_bars(event.ticker, event.trade_date)
            if bar.window_start_utc >= event.first_executable_ts_utc
        ]
        anchor = event.qualification_price
        output: list[TargetValue] = []
        for horizon in horizons_minutes:
            cutoff = event.first_executable_ts_utc + timedelta(minutes=horizon)
            if not bars or max(bar.window_end_utc for bar in bars) < cutoff:
                continue
            selected = [
                bar
                for bar in bars
                if bar.window_end_utc <= cutoff
            ]
            if not selected:
                continue
            values = {
                "mfe_pct": 100.0 * (max(bar.high for bar in selected) / anchor - 1.0),
                "mae_pct": 100.0 * (min(bar.low for bar in selected) / anchor - 1.0),
                "forward_return_pct": 100.0 * (selected[-1].close / anchor - 1.0),
            }
            for name, value in values.items():
                output.append(
                    TargetValue(
                        identity_id=event.identity_id or event.ticker,
                        ticker=event.ticker,
                        trade_date=event.trade_date.isoformat(),
                        anchor_ts_utc=event.first_executable_ts_utc,
                        target_name=name,
                        horizon_minutes=horizon,
                        value=value,
                        outcome_available_at_utc=cutoff,
                        source="completed_future_minute_bars",
                    )
                )
        return output
