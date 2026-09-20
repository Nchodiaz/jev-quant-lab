from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from jev_quant_lab.data.pit_store import InMemoryPITStore


class DataQualityIssue(BaseModel):
    code: str
    severity: Literal["info", "warning", "error"]
    field: str
    message: str


class DataQualityReport(BaseModel):
    ticker: str
    as_of_utc: datetime
    issues: list[DataQualityIssue] = Field(default_factory=list)

    @property
    def research_eligible(self) -> bool:
        return not any(issue.severity == "error" for issue in self.issues)


def build_quality_report(
    store: InMemoryPITStore,
    *,
    ticker: str,
    as_of_utc: datetime,
    max_reference_age_days: int | None = None,
) -> DataQualityReport:
    issues: list[DataQualityIssue] = []
    reference = store.reference_as_of(ticker, as_of_utc)
    if reference is None:
        issues.append(
            DataQualityIssue(
                code="missing_reference_snapshot",
                severity="error",
                field="reference",
                message="No PIT reference snapshot is available.",
            )
        )
    else:
        if reference.market_cap is None:
            issues.append(
                DataQualityIssue(
                    code="missing_market_cap",
                    severity="error",
                    field="market_cap",
                    message="Market cap is missing; default universe policy rejects the ticker.",
                )
            )
        if reference.is_stale_at(as_of_utc, max_reference_age_days):
            issues.append(
                DataQualityIssue(
                    code="stale_reference",
                    severity="error",
                    field="reference",
                    message="Reference snapshot exceeds the configured freshness policy.",
                )
            )
        if reference.shares_outstanding is None:
            issues.append(
                DataQualityIssue(
                    code="missing_shares_outstanding",
                    severity="warning",
                    field="shares_outstanding",
                    message="OS-based features are unavailable.",
                )
            )
        if reference.sector is None:
            issues.append(
                DataQualityIssue(
                    code="missing_sector",
                    severity="info",
                    field="sector",
                    message="No provider-native sector is available; SIC is not silently mapped.",
                )
            )
        same_date_references = [
            row
            for row in store.reference_snapshots
            if row.ticker == ticker.upper()
            and row.as_of_date == reference.as_of_date
            and row.available_from_utc <= as_of_utc
        ]
        market_caps = {row.market_cap for row in same_date_references if row.market_cap is not None}
        if len(market_caps) > 1:
            issues.append(
                DataQualityIssue(
                    code="conflicting_market_cap",
                    severity="error",
                    field="market_cap",
                    message="Multiple PIT sources disagree for the same snapshot date.",
                )
            )
    float_snapshot = store.float_as_of(ticker, as_of_utc)
    reference_float = reference.float_shares if reference else None
    if float_snapshot is None and reference_float is None:
        issues.append(
            DataQualityIssue(
                code="missing_float",
                severity="warning",
                field="float_shares",
                message="Float-dependent features remain N/A.",
            )
        )
    identity = store.resolve_identity(ticker, as_of_utc.date(), as_of_utc)
    if identity == ticker.upper():
        issues.append(
            DataQualityIssue(
                code="ticker_identity_fallback",
                severity="warning",
                field="identity_id",
                message="No CIK/FIGI lineage was available; ticker fallback is being used.",
            )
        )
    active_identity_ids = {
        row.identity_id
        for row in store.identity_links
        if row.ticker == ticker.upper()
        and row.available_from_utc <= as_of_utc
        and row.valid_from <= as_of_utc.date()
        and (row.valid_to is None or as_of_utc.date() <= row.valid_to)
    }
    if len(active_identity_ids) > 1:
        issues.append(
            DataQualityIssue(
                code="conflicting_identity_lineage",
                severity="error",
                field="identity_id",
                message="Overlapping identity links resolve the ticker to multiple identities.",
            )
        )
    completed = store.completed_bars(ticker, as_of_utc=as_of_utc)
    if completed and any(not bar.adjusted for bar in completed):
        issues.append(
            DataQualityIssue(
                code="raw_unadjusted_bars",
                severity="info",
                field="bars",
                message="Raw Massive bars are unadjusted; comparison utilities must apply split policy.",
            )
        )
    return DataQualityReport(ticker=ticker, as_of_utc=as_of_utc, issues=issues)
