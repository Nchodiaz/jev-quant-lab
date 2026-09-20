from datetime import UTC, date, datetime

import pytest

from jev_quant_lab.data.corporate_actions import CorporateActionAdjuster
from jev_quant_lab.data.models import CorporateAction, IdentityLink, MinuteBar, ReferenceSnapshot
from jev_quant_lab.data.pit_store import InMemoryPITStore
from jev_quant_lab.data.quality import build_quality_report
from jev_quant_lab.data.silver_ingestion import MassiveSilverIngestion
from jev_quant_lab.data.storage import LocalStore


def test_financial_ingestion_uses_filing_date_not_period_end(tmp_path):
    service = MassiveSilverIngestion(LocalStore(tmp_path))
    facts = service.ingest_financial_payload(
        {
            "results": [
                {
                    "tickers": ["TEST"],
                    "period_end": "2025-03-31",
                    "filing_date": "2025-05-10",
                    "timeframe": "quarterly",
                    "revenue": 1_000_000,
                    "net_income": -100_000,
                }
            ]
        },
        ticker="TEST",
        statement="income-statements",
    )
    assert {fact.metric for fact in facts} == {"revenue", "net_income"}
    assert all(fact.available_from_utc == datetime(2025, 5, 11, tzinfo=UTC) for fact in facts)
    assert all(fact.available_from_utc.date() > fact.filing_date for fact in facts)


def test_financial_without_filing_date_is_rejected(tmp_path):
    service = MassiveSilverIngestion(LocalStore(tmp_path))
    with pytest.raises(ValueError, match="requires filing_date"):
        service.ingest_financial_payload(
            {"results": [{"period_end": "2025-03-31", "revenue": 1}]},
            ticker="TEST",
            statement="income-statements",
        )


def test_latest_float_is_not_backfilled_before_retrieval(tmp_path):
    service = MassiveSilverIngestion(LocalStore(tmp_path))
    retrieved = datetime(2025, 6, 1, 12, tzinfo=UTC)
    snapshot = service.ingest_float_payload(
        {"results": {"free_float": 5_000_000}}, ticker="TEST", retrieved_at_utc=retrieved
    )
    store = InMemoryPITStore(float_snapshots=[snapshot])
    assert store.float_as_of("TEST", datetime(2025, 5, 31, tzinfo=UTC)) is None
    assert store.float_as_of("TEST", retrieved) == snapshot


def test_quality_report_turns_staleness_and_missing_market_cap_into_errors():
    snapshot = ReferenceSnapshot(
        ticker="TEST",
        as_of_date=date(2025, 1, 1),
        available_from_utc=datetime(2025, 1, 1, tzinfo=UTC),
        market_cap=None,
    )
    report = build_quality_report(
        InMemoryPITStore(reference_snapshots=[snapshot]),
        ticker="TEST",
        as_of_utc=datetime(2025, 3, 1, tzinfo=UTC),
        max_reference_age_days=30,
    )
    codes = {issue.code for issue in report.issues if issue.severity == "error"}
    assert codes == {"missing_market_cap", "stale_reference"}
    assert report.research_eligible is False


def test_split_adjuster_normalizes_price_and_volume_to_current_basis():
    action = CorporateAction(
        ticker="TEST",
        action_type="split",
        execution_date=date(2025, 1, 2),
        split_from=1,
        split_to=2,
    )
    bar = MinuteBar(
        ticker="TEST",
        window_start_utc=datetime(2025, 1, 1, 15, tzinfo=UTC),
        window_end_utc=datetime(2025, 1, 1, 15, 1, tzinfo=UTC),
        open=100,
        high=110,
        low=90,
        close=100,
        volume=1_000,
    )
    adjusted = CorporateActionAdjuster([action]).minute_bar_to_basis(bar, date(2025, 1, 2))
    assert adjusted.close == 50
    assert adjusted.volume == 2_000
    assert adjusted.adjusted is True


def test_split_payload_creates_reverse_split_record(tmp_path):
    service = MassiveSilverIngestion(LocalStore(tmp_path))
    actions = service.ingest_splits_payload(
        {
            "results": [
                {
                    "ticker": "TEST",
                    "execution_date": "2025-01-02",
                    "split_from": 10,
                    "split_to": 1,
                    "adjustment_type": "reverse_split",
                }
            ]
        }
    )
    assert actions[0].action_type == "reverse_split"
    assert actions[0].historical_price_adjustment_factor == 10


def test_identity_lineage_resolves_ticker_change_to_same_identity():
    links = [
        IdentityLink(
            identity_id="FIGI-1",
            ticker="OLD",
            valid_from=date(2024, 1, 1),
            valid_to=date(2024, 12, 31),
            available_from_utc=datetime(2024, 1, 1, tzinfo=UTC),
            source="test",
            event_type="listing",
        ),
        IdentityLink(
            identity_id="FIGI-1",
            ticker="NEW",
            valid_from=date(2025, 1, 1),
            available_from_utc=datetime(2025, 1, 1, tzinfo=UTC),
            source="test",
            event_type="ticker_change",
        ),
    ]
    store = InMemoryPITStore(identity_links=links)
    assert store.resolve_identity("OLD", date(2024, 6, 1), datetime(2024, 6, 1, tzinfo=UTC)) == "FIGI-1"
    assert store.resolve_identity("NEW", date(2025, 6, 1), datetime(2025, 6, 1, tzinfo=UTC)) == "FIGI-1"


def test_reference_ingestion_preserves_figi_cik_and_market_cap(tmp_path):
    service = MassiveSilverIngestion(LocalStore(tmp_path))
    snapshot, identity = service.ingest_reference_payload(
        {
            "results": {
                "ticker": "TEST",
                "market_cap": 123_000_000,
                "share_class_shares_outstanding": 10_000_000,
                "weighted_shares_outstanding": 11_000_000,
                "type": "CS",
                "primary_exchange": "XNAS",
                "cik": "0001",
                "composite_figi": "FIGI-1",
            }
        },
        as_of_date=date(2025, 1, 1),
        available_from_utc=datetime(2025, 1, 2, tzinfo=UTC),
    )
    assert snapshot.market_cap == 123_000_000
    assert identity.identity_id == "FIGI-1"
