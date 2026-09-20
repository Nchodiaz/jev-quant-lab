from __future__ import annotations

from datetime import date
from pathlib import Path

from pydantic import BaseModel

from jev_quant_lab.data.repository import LakePITRepository
from jev_quant_lab.domain.universe import UniverseEvent, UniverseSpec
from jev_quant_lab.universe.builder import UniverseBuilder


class UniverseBatchAudit(BaseModel):
    start_date: date
    end_date: date
    minute_bar_count: int
    ticker_count: int
    event_count: int


class BatchedUniverseResult(BaseModel):
    events: list[UniverseEvent]
    batches: list[UniverseBatchAudit]


class BatchedUniverseBuilder:
    """Build a date-range universe without retaining every M1 bar at once."""

    def __init__(self, repository: LakePITRepository):
        self.repository = repository

    def build(
        self, spec: UniverseSpec, *, batch_days: int = 20
    ) -> BatchedUniverseResult:
        events: list[UniverseEvent] = []
        audits: list[UniverseBatchAudit] = []
        seen: set[tuple] = set()
        for batch_start, batch_end, pit_store in self.repository.iter_load(
            spec.start_date, spec.end_date, batch_days=batch_days
        ):
            batch_spec = spec.model_copy(
                update={"start_date": batch_start, "end_date": batch_end}
            )
            batch_events = UniverseBuilder(pit_store).build(batch_spec)
            for event in batch_events:
                key = (
                    event.universe_kind,
                    event.identity_id or event.ticker,
                    event.trade_date,
                    event.eligibility_ts_utc,
                )
                if key in seen:
                    raise ValueError(f"Duplicate universe event across batches: {key}")
                seen.add(key)
                events.append(event)
            audits.append(
                UniverseBatchAudit(
                    start_date=batch_start,
                    end_date=batch_end,
                    minute_bar_count=len(pit_store.minute_bars),
                    ticker_count=len(pit_store.tickers()),
                    event_count=len(batch_events),
                )
            )
        events.sort(
            key=lambda event: (
                event.trade_date,
                event.eligibility_ts_utc,
                event.ticker,
            )
        )
        return BatchedUniverseResult(events=events, batches=audits)

    def build_and_persist(
        self, spec: UniverseSpec, *, batch_days: int = 20
    ) -> tuple[BatchedUniverseResult, Path]:
        result = self.build(spec, batch_days=batch_days)
        path = self.repository.store.persist_universe_events(spec, result.events)
        return result, path
