from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from jev_quant_lab.data.models import DailyBar, FundamentalFact, MinuteBar, ReferenceSnapshot
from jev_quant_lab.data.pit_store import InMemoryPITStore

ET = ZoneInfo("America/New_York")
DEMO_DATE = date(2025, 1, 2)


def _bar(ticker: str, at_et: str, open_: float, high: float, low: float, close: float, volume: int):
    start = datetime.fromisoformat(f"{DEMO_DATE}T{at_et}:00").replace(tzinfo=ET).astimezone(UTC)
    return MinuteBar(
        ticker=ticker,
        window_start_utc=start,
        window_end_utc=start + timedelta(minutes=1),
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=volume,
        transactions=max(1, volume // 500),
        source="demo",
    )


def demo_pit_store() -> InMemoryPITStore:
    runner = [
        _bar("RUNR", "04:00", 10.0, 10.5, 9.9, 10.4, 300_000),
        _bar("RUNR", "04:01", 10.4, 12.1, 10.3, 11.8, 350_000),
        _bar("RUNR", "04:02", 11.8, 11.9, 11.4, 11.6, 300_000),
        _bar("RUNR", "04:03", 11.6, 12.2, 11.5, 12.0, 100_001),
    ]
    runner += [
        _bar("RUNR", f"09:{minute:02d}", 12 + minute / 100, 12.2 + minute / 100, 11.9, 12.1 + minute / 100, 30_000 + minute * 100)
        for minute in range(20, 36)
    ]
    gapper = [
        _bar("GAPR", "09:20", 11.0, 11.2, 10.8, 11.1, 350_000),
        _bar("GAPR", "09:25", 11.1, 11.5, 11.0, 11.4, 350_000),
        _bar("GAPR", "09:29", 11.4, 11.8, 11.3, 11.7, 300_001),
        _bar("GAPR", "09:30", 13.0, 13.5, 12.7, 13.2, 220_000),
        _bar("GAPR", "09:31", 13.2, 13.8, 13.0, 13.6, 180_000),
        _bar("GAPR", "09:32", 13.6, 13.7, 13.1, 13.3, 140_000),
    ]
    available = datetime(2025, 1, 1, 20, 0, tzinfo=UTC)
    references = [
        ReferenceSnapshot(
            ticker=ticker,
            as_of_date=date(2025, 1, 1),
            available_from_utc=available,
            market_cap=market_cap,
            shares_outstanding=shares,
            float_shares=float_shares,
            primary_exchange="XNAS",
            security_type="CS",
            country="US",
            sector="Health Care",
            industry="Biotechnology",
            source="demo_reference",
        )
        for ticker, market_cap, shares, float_shares in [
            ("RUNR", 120_000_000, 10_000_000, 5_000_000),
            ("GAPR", 91_000_000, 7_000_000, 3_500_000),
        ]
    ]
    facts = []
    for ticker in ("RUNR", "GAPR"):
        facts.extend(
            [
                FundamentalFact(
                    ticker=ticker,
                    metric="cash",
                    value=8_000_000,
                    source="demo_filing",
                    filing_date=date(2024, 11, 14),
                    available_from_utc=datetime(2024, 11, 14, 22, 0, tzinfo=UTC),
                    source_period="2024-Q3",
                ),
                FundamentalFact(
                    ticker=ticker,
                    metric="free_cash_flow_ttm",
                    value=-12_000_000,
                    source="demo_filing",
                    filing_date=date(2024, 11, 14),
                    available_from_utc=datetime(2024, 11, 14, 22, 0, tzinfo=UTC),
                    source_period="TTM-2024-Q3",
                ),
            ]
        )
    daily = [
        DailyBar(ticker=ticker, trade_date=date(2024, 12, 31), open=9.5, high=10.5, low=9, close=10, volume=900_000, source="demo")
        for ticker in ("RUNR", "GAPR")
    ]
    return InMemoryPITStore(
        minute_bars=runner + gapper,
        daily_bars=daily,
        reference_snapshots=references,
        fundamental_facts=facts,
    )
