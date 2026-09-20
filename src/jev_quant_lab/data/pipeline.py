from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

from jev_quant_lab.data.ingestion import MassiveIngestionService
from jev_quant_lab.data.massive_client import MassiveFlatFileAdapter, MassiveRestClient
from jev_quant_lab.data.silver_ingestion import MassiveSilverIngestion
from jev_quant_lab.data.storage import LocalStore


class MassivePhase2Pipeline:
    """Explicit orchestration; API/bulk credentials remain injected, never persisted."""

    def __init__(
        self,
        *,
        store: LocalStore,
        flat_files: MassiveFlatFileAdapter,
        rest: MassiveRestClient,
    ) -> None:
        self.store = store
        self.flat_files = flat_files
        self.rest = rest
        self.bronze = MassiveIngestionService(store)
        self.silver = MassiveSilverIngestion(store)

    def ingest_market_day(self, trade_date: date) -> dict[str, Path]:
        raw_root = self.store.root / "raw"
        minute_raw = self.flat_files.download_day("minute", trade_date, raw_root)
        day_raw = self.flat_files.download_day("day", trade_date, raw_root)
        return {
            "minute_bronze": self.bronze.import_minute_flat_file(minute_raw, trade_date),
            "day_bronze": self.bronze.import_day_flat_file(day_raw, trade_date),
        }

    def enrich_ticker(
        self,
        *,
        ticker: str,
        reference_as_of_date: date,
        include_financials: bool = True,
    ) -> dict[str, int]:
        # Ticker details queried for D are conservatively enabled at D+1 00:00 UTC.
        available_from = datetime.combine(
            reference_as_of_date + timedelta(days=1), time.min, tzinfo=UTC
        )
        reference_payload = self.rest.ticker_details(ticker, reference_as_of_date)
        self.silver.ingest_reference_payload(
            reference_payload,
            as_of_date=reference_as_of_date,
            available_from_utc=available_from,
        )
        actions = self.silver.ingest_splits_payload(self.rest.splits(ticker))
        fact_count = 0
        if include_financials:
            for statement in (
                "balance-sheets",
                "income-statements",
                "cash-flow-statements",
            ):
                payload = self.rest.financial_statement(
                    statement,
                    ticker,
                    filing_date_lte=reference_as_of_date,
                )
                fact_count += len(
                    self.silver.ingest_financial_payload(
                        payload, ticker=ticker, statement=statement
                    )
                )
        return {"reference_snapshots": 1, "corporate_actions": len(actions), "facts": fact_count}
