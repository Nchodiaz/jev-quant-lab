from __future__ import annotations

from datetime import date

from jev_quant_lab.data.models import CorporateAction, MinuteBar


class CorporateActionAdjuster:
    def __init__(self, actions: list[CorporateAction]):
        self.actions = actions

    def factors(
        self, ticker: str, from_date: date, to_date: date
    ) -> tuple[float, float]:
        price_factor = 1.0
        for action in self.actions:
            if (
                action.ticker == ticker.upper()
                and from_date < action.execution_date <= to_date
            ):
                price_factor *= action.historical_price_adjustment_factor
        volume_factor = 1.0 / price_factor
        return price_factor, volume_factor

    def minute_bar_to_basis(self, bar: MinuteBar, to_date: date) -> MinuteBar:
        from_date = bar.window_start_utc.date()
        price_factor, volume_factor = self.factors(bar.ticker, from_date, to_date)
        return bar.model_copy(
            update={
                "open": bar.open * price_factor,
                "high": bar.high * price_factor,
                "low": bar.low * price_factor,
                "close": bar.close * price_factor,
                "volume": round(bar.volume * volume_factor),
                "adjusted": price_factor != 1.0,
            }
        )
