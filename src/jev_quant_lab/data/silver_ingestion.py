from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import ClassVar

from jev_quant_lab.data.models import (
    CorporateAction,
    FloatSnapshot,
    FundamentalFact,
    IdentityLink,
    ReferenceSnapshot,
)
from jev_quant_lab.data.storage import LocalStore


class MassiveSilverIngestion:
    """Normalize documented Massive REST payloads into auditable PIT Silver records."""

    FUNDAMENTAL_ALIASES: ClassVar[dict[str, tuple[str, ...]]] = {
        "cash": ("cash", "cash_and_equivalents"),
        "debt": ("total_debt", "long_term_debt", "debt"),
        "revenue": ("revenue", "revenues"),
        "net_income": ("net_income", "net_income_loss"),
        "financing_cash_flow": (
            "net_cash_from_financing_activities",
            "net_cash_flow_from_financing_activities",
        ),
        "free_cash_flow_ttm": ("free_cash_flow",),
    }

    def __init__(self, store: LocalStore):
        self.store = store

    @staticmethod
    def _result(payload: dict) -> dict:
        result = payload.get("results")
        if not isinstance(result, dict):
            raise TypeError("Expected Massive payload.results to be an object")
        return result

    def ingest_reference_payload(
        self,
        payload: dict,
        *,
        as_of_date: date,
        available_from_utc: datetime,
    ) -> tuple[ReferenceSnapshot, IdentityLink]:
        result = self._result(payload)
        ticker = result.get("ticker")
        if not ticker:
            raise ValueError("Ticker details payload is missing ticker")
        shares = result.get("share_class_shares_outstanding")
        weighted = result.get("weighted_shares_outstanding")
        snapshot = ReferenceSnapshot(
            ticker=ticker,
            as_of_date=as_of_date,
            available_from_utc=available_from_utc,
            source="massive_ticker_details",
            market_cap=result.get("market_cap"),
            shares_outstanding=shares,
            weighted_shares_outstanding=weighted,
            primary_exchange=result.get("primary_exchange"),
            security_type=result.get("type"),
            country=result.get("locale"),
            industry=result.get("sic_description"),
            cik=result.get("cik"),
            composite_figi=result.get("composite_figi"),
            share_class_figi=result.get("share_class_figi"),
            list_date=result.get("list_date"),
            quality_flags=([] if shares is not None else ["missing_shares_outstanding"]),
        )
        identity_id = result.get("composite_figi") or result.get("cik") or ticker
        identity = IdentityLink(
            identity_id=identity_id,
            ticker=ticker,
            valid_from=as_of_date,
            available_from_utc=available_from_utc,
            source="massive_ticker_details",
            cik=result.get("cik"),
            composite_figi=result.get("composite_figi"),
            share_class_figi=result.get("share_class_figi"),
            event_type="reference_snapshot",
        )
        self.store.write_silver_models(
            "reference_snapshots",
            [snapshot],
            key_fields=["ticker", "as_of_date", "source"],
        )
        self.store.write_silver_models(
            "identity_links",
            [identity],
            key_fields=["identity_id", "ticker", "valid_from"],
        )
        return snapshot, identity

    def ingest_float_payload(
        self, payload: dict, *, ticker: str, retrieved_at_utc: datetime
    ) -> FloatSnapshot:
        result = self._result(payload)
        float_value = next(
            (
                result[key]
                for key in ("free_float", "float", "float_shares")
                if result.get(key) is not None
            ),
            None,
        )
        if float_value is None:
            raise ValueError("Float payload has no documented float value")
        snapshot = FloatSnapshot(
            ticker=ticker,
            as_of_date=retrieved_at_utc.date(),
            available_from_utc=retrieved_at_utc,
            float_shares=float_value,
            source="massive_float_latest",
            quality_flags=["latest_only_not_backfilled", "ownership_reporting_lag_possible"],
        )
        self.store.write_silver_models(
            "float_snapshots",
            [snapshot],
            key_fields=["ticker", "as_of_date", "source"],
        )
        return snapshot

    def ingest_splits_payload(self, payload: dict) -> list[CorporateAction]:
        results = payload.get("results")
        if not isinstance(results, list):
            raise TypeError("Expected Massive splits payload.results to be a list")
        actions = []
        for result in results:
            split_from = result.get("split_from")
            split_to = result.get("split_to")
            if not result.get("ticker") or not result.get("execution_date"):
                raise ValueError("Split record is missing ticker or execution_date")
            action_type = (
                "reverse_split"
                if result.get("adjustment_type") == "reverse_split" or split_from > split_to
                else "split"
            )
            actions.append(
                CorporateAction(
                    ticker=result["ticker"],
                    action_type=action_type,
                    execution_date=result["execution_date"],
                    split_from=split_from,
                    split_to=split_to,
                    source="massive_stocks_v1_splits",
                )
            )
        if actions:
            self.store.write_silver_models(
                "corporate_actions",
                actions,
                key_fields=["ticker", "execution_date", "split_from", "split_to"],
            )
        return actions

    def ingest_financial_payload(
        self,
        payload: dict,
        *,
        ticker: str,
        statement: str,
    ) -> list[FundamentalFact]:
        results = payload.get("results")
        if not isinstance(results, list):
            raise TypeError("Expected Massive financial payload.results to be a list")
        facts: list[FundamentalFact] = []
        for result in results:
            filing_date_raw = result.get("filing_date")
            if not filing_date_raw:
                raise ValueError("PIT financial ingestion requires filing_date")
            filing_date = date.fromisoformat(filing_date_raw)
            # Current financial endpoints are end-of-day. When only a date exists,
            # the next UTC day is a conservative availability boundary.
            available_from = datetime.combine(
                filing_date + timedelta(days=1), time.min, tzinfo=UTC
            )
            source_period = ":".join(
                str(value)
                for value in (result.get("timeframe"), result.get("period_end"))
                if value is not None
            )
            for metric, aliases in self.FUNDAMENTAL_ALIASES.items():
                source_field = next((name for name in aliases if name in result), None)
                if source_field is None or result[source_field] is None:
                    continue
                facts.append(
                    FundamentalFact(
                        ticker=ticker,
                        metric=metric,
                        value=result[source_field],
                        source=f"massive_{statement}:{source_field}",
                        filing_date=filing_date,
                        available_from_utc=available_from,
                        valid_from=filing_date,
                        source_period=source_period or None,
                        quality_flags=["filing_date_eod_conservative_availability"],
                    )
                )
        if facts:
            self.store.write_silver_models(
                "fundamental_facts",
                facts,
                key_fields=["ticker", "metric", "filing_date", "source_period"],
            )
        return facts
