from __future__ import annotations

from datetime import date, datetime, time

from pydantic import BaseModel

from jev_quant_lab.data.corporate_actions import CorporateActionAdjuster
from jev_quant_lab.data.models import MinuteBar
from jev_quant_lab.data.pit_store import EASTERN, InMemoryPITStore


class OverheadCandidate(BaseModel):
    ticker: str
    historical_date: date
    historical_total_volume: int
    rth_open: float
    rth_close: float
    rth_vwap: float
    current_accumulated_volume: int
    active: bool
    distance_to_vwap_pct: float
    historical_to_current_volume_ratio: float | None
    available_at_utc: datetime
    formula_version: str = "m1_hlc3_vwap_v1"


def _rth(bars: list[MinuteBar]) -> list[MinuteBar]:
    return [
        bar
        for bar in bars
        if time(9, 30)
        <= bar.window_start_utc.astimezone(EASTERN).time()
        < time(16, 0)
    ]


def _vwap(bars: list[MinuteBar]) -> float:
    volume = sum(bar.volume for bar in bars)
    if volume <= 0:
        raise ValueError("Historical RTH VWAP requires positive volume")
    return sum(((bar.high + bar.low + bar.close) / 3.0) * bar.volume for bar in bars) / volume


class OverheadResistanceService:
    def __init__(self, store: InMemoryPITStore):
        self.store = store

    def candidates(
        self,
        *,
        ticker: str,
        as_of_utc: datetime,
        max_candidates: int = 5,
    ) -> list[OverheadCandidate]:
        if not 1 <= max_candidates <= 5:
            raise ValueError("max_candidates must be between 1 and 5")
        current_date = as_of_utc.astimezone(EASTERN).date()
        current = self.store.completed_bars(ticker, as_of_utc=as_of_utc)
        current = [
            bar
            for bar in current
            if bar.window_start_utc.astimezone(EASTERN).date() == current_date
        ]
        if not current:
            return []
        current_volume = sum(bar.volume for bar in current)
        current_price = current[-1].close
        dates = sorted(
            {
                bar.window_start_utc.astimezone(EASTERN).date()
                for bar in self.store.minute_bars
                if bar.ticker == ticker.upper()
                and bar.window_start_utc.astimezone(EASTERN).date() < current_date
            }
        )
        sessions = []
        for historical_date in dates:
            bars = self.store.all_bars(ticker, historical_date)
            session = [
                bar
                for bar in bars
                if time(4, 0)
                <= bar.window_start_utc.astimezone(EASTERN).time()
                < time(20, 0)
            ]
            rth = _rth(bars)
            if not session or not rth:
                continue
            sessions.append(
                (
                    sum(bar.volume for bar in session),
                    historical_date,
                    rth,
                    max(bar.window_end_utc for bar in session),
                )
            )
        adjuster = CorporateActionAdjuster(self.store.corporate_actions)
        ranked = []
        for historical_volume, historical_date, rth, available_at in sessions:
            _, volume_factor = adjuster.factors(ticker, historical_date, current_date)
            ranked.append(
                (
                    round(historical_volume * volume_factor),
                    historical_date,
                    rth,
                    available_at,
                )
            )
        output = []
        for adjusted_historical_volume, historical_date, rth, available_at in sorted(
            ranked, reverse=True, key=lambda item: item[0]
        )[:max_candidates]:
            adjusted_rth = [adjuster.minute_bar_to_basis(bar, current_date) for bar in rth]
            historical_vwap = _vwap(adjusted_rth)
            output.append(
                OverheadCandidate(
                    ticker=ticker,
                    historical_date=historical_date,
                    historical_total_volume=adjusted_historical_volume,
                    rth_open=adjusted_rth[0].open,
                    rth_close=adjusted_rth[-1].close,
                    rth_vwap=historical_vwap,
                    current_accumulated_volume=current_volume,
                    active=adjusted_historical_volume > current_volume,
                    distance_to_vwap_pct=100.0
                    * (current_price / historical_vwap - 1.0),
                    historical_to_current_volume_ratio=(
                        adjusted_historical_volume / current_volume if current_volume else None
                    ),
                    available_at_utc=available_at,
                )
            )
        return output
