from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from jev_quant_lab.data.models import (
    CorporateAction,
    DailyBar,
    FloatSnapshot,
    FundamentalFact,
    IdentityLink,
    MinuteBar,
    ReferenceSnapshot,
)

EASTERN = ZoneInfo("America/New_York")


class PointInTimeError(ValueError):
    pass


class InMemoryPITStore:
    """Small deterministic PIT store used by tests, UI demos and adapters.

    Production ingestion persists the same records in DuckDB/Parquet. All read methods
    enforce publication/bar-close availability rather than trusting callers to filter it.
    """

    def __init__(
        self,
        *,
        minute_bars: list[MinuteBar] | None = None,
        daily_bars: list[DailyBar] | None = None,
        reference_snapshots: list[ReferenceSnapshot] | None = None,
        fundamental_facts: list[FundamentalFact] | None = None,
        float_snapshots: list[FloatSnapshot] | None = None,
        corporate_actions: list[CorporateAction] | None = None,
        identity_links: list[IdentityLink] | None = None,
    ) -> None:
        self.minute_bars = list(minute_bars or [])
        self.daily_bars = list(daily_bars or [])
        self.reference_snapshots = list(reference_snapshots or [])
        self.fundamental_facts = list(fundamental_facts or [])
        self.float_snapshots = list(float_snapshots or [])
        self.corporate_actions = list(corporate_actions or [])
        self.identity_links = list(identity_links or [])

    def tickers(self) -> list[str]:
        return sorted({bar.ticker for bar in self.minute_bars})

    def completed_bars(
        self,
        ticker: str,
        *,
        as_of_utc: datetime,
        start_utc: datetime | None = None,
    ) -> list[MinuteBar]:
        ticker = ticker.upper()
        rows = [
            bar
            for bar in self.minute_bars
            if bar.ticker == ticker
            and bar.window_end_utc <= as_of_utc
            and (start_utc is None or bar.window_start_utc >= start_utc)
        ]
        return sorted(rows, key=lambda row: row.window_start_utc)

    def all_bars(self, ticker: str, trade_date: date) -> list[MinuteBar]:
        ticker = ticker.upper()
        rows = [
            bar
            for bar in self.minute_bars
            if bar.ticker == ticker
            and bar.window_start_utc.astimezone(EASTERN).date() == trade_date
        ]
        return sorted(rows, key=lambda row: row.window_start_utc)

    def reference_as_of(self, ticker: str, as_of_utc: datetime) -> ReferenceSnapshot | None:
        local_date = as_of_utc.astimezone(EASTERN).date()
        rows = [
            row
            for row in self.reference_snapshots
            if row.ticker == ticker.upper()
            and row.available_from_utc <= as_of_utc
            and row.as_of_date <= local_date
        ]
        return max(rows, key=lambda row: (row.as_of_date, row.available_from_utc), default=None)

    def fundamental_as_of(
        self, ticker: str, metric: str, as_of_utc: datetime
    ) -> FundamentalFact | None:
        local_date = as_of_utc.astimezone(EASTERN).date()
        rows = [
            row
            for row in self.fundamental_facts
            if row.ticker == ticker.upper()
            and row.metric == metric
            and row.available_from_utc <= as_of_utc
            and (row.valid_from is None or row.valid_from <= local_date)
            and (row.valid_to is None or local_date <= row.valid_to)
        ]
        return max(rows, key=lambda row: (row.filing_date, row.available_from_utc), default=None)

    def float_as_of(self, ticker: str, as_of_utc: datetime) -> FloatSnapshot | None:
        local_date = as_of_utc.astimezone(EASTERN).date()
        rows = [
            row
            for row in self.float_snapshots
            if row.ticker == ticker.upper()
            and row.available_from_utc <= as_of_utc
            and row.as_of_date <= local_date
        ]
        return max(rows, key=lambda row: (row.as_of_date, row.available_from_utc), default=None)

    def previous_regular_close(self, ticker: str, trade_date: date) -> tuple[float, date] | None:
        rows = [
            row
            for row in self.daily_bars
            if row.ticker == ticker.upper() and row.trade_date < trade_date
        ]
        previous = max(rows, key=lambda row: row.trade_date, default=None)
        if previous is None:
            return None
        factor = 1.0
        for action in self.corporate_actions:
            if (
                action.ticker == ticker.upper()
                and previous.trade_date < action.execution_date <= trade_date
            ):
                factor *= action.historical_price_adjustment_factor
        return previous.close * factor, previous.trade_date

    def resolve_identity(self, ticker: str, trade_date: date, as_of_utc: datetime) -> str:
        rows = [
            row
            for row in self.identity_links
            if row.ticker == ticker.upper()
            and row.available_from_utc <= as_of_utc
            and row.valid_from <= trade_date
            and (row.valid_to is None or trade_date <= row.valid_to)
        ]
        if rows:
            return max(rows, key=lambda row: (row.valid_from, row.available_from_utc)).identity_id
        snapshot = self.reference_as_of(ticker, as_of_utc)
        if snapshot is not None:
            return snapshot.composite_figi or snapshot.cik or ticker.upper()
        return ticker.upper()
