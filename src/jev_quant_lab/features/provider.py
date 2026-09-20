from __future__ import annotations

from collections.abc import Iterable
from datetime import time

from jev_quant_lab.data.pit_store import EASTERN, InMemoryPITStore
from jev_quant_lab.domain.feature_request import FeatureRequest
from jev_quant_lab.domain.universe import UniverseEvent


class StoreFeatureProvider:
    def __init__(
        self, store: InMemoryPITStore, universe_events: Iterable[UniverseEvent] | None = None
    ) -> None:
        self.store = store
        self.universe_events = list(universe_events or [])

    def source_state(
        self, request: FeatureRequest, required_sources: tuple[str, ...]
    ) -> dict:
        as_of = request.as_of_utc
        local = as_of.astimezone(EASTERN)
        day = local.date()
        bars = [
            bar
            for bar in self.store.completed_bars(request.ticker, as_of_utc=as_of)
            if bar.window_start_utc.astimezone(EASTERN).date() == day
        ]
        bars = self._scope_bars(bars, request.session_scope)
        previous = self.store.previous_regular_close(request.ticker, day)
        reference = self.store.reference_as_of(request.ticker, as_of)
        float_snapshot = self.store.float_as_of(request.ticker, as_of)
        reference_payload = reference.model_dump(mode="json") if reference else None
        if float_snapshot is not None:
            if reference_payload is None:
                reference_payload = {
                    "ticker": float_snapshot.ticker,
                    "available_from_utc": float_snapshot.available_from_utc.isoformat(),
                    "stale": float_snapshot.stale,
                }
            reference_payload["float_shares"] = float_snapshot.float_shares
            reference_payload["float_available_from_utc"] = (
                float_snapshot.available_from_utc.isoformat()
            )
            reference_payload["float_source"] = float_snapshot.source
            reference_payload["float_stale"] = float_snapshot.stale
        event = next(
            (
                row
                for row in self.universe_events
                if row.ticker == request.ticker.upper()
                and row.trade_date == day
                and (request.universe_event_id is None or row.identity_id == request.universe_event_id)
                and row.eligibility_ts_utc <= as_of
            ),
            None,
        )
        facts = {
            metric: fact.model_dump(mode="json")
            for metric in {row.metric for row in self.store.fundamental_facts}
            if (
                fact := self.store.fundamental_as_of(request.ticker, metric, as_of)
            )
            is not None
        }
        sources = sorted(
            {
                *(bar.source for bar in bars),
                *(row["source"] for row in facts.values()),
                *(([reference.source]) if reference else []),
                *(([float_snapshot.source]) if float_snapshot else []),
            }
        )
        return {
            "bars": [bar.model_dump(mode="json") for bar in bars],
            "daily_bars": [
                row.model_dump(mode="json")
                for row in sorted(self.store.daily_bars, key=lambda item: item.trade_date)
                if row.ticker == request.ticker.upper() and row.trade_date < day
            ],
            "previous_regular_close": previous[0] if previous else None,
            "reference": reference_payload,
            "fundamentals": facts,
            "universe_event": event.model_dump(mode="json") if event else None,
            "required_sources": required_sources,
            "as_of_utc": as_of.isoformat(),
            "_sources": sources,
        }

    @staticmethod
    def _scope_bars(bars: list, scope: str) -> list:
        if scope in {"auto", "extended"}:
            start, end = time(4, 0), time(20, 0)
        elif scope == "premarket":
            start, end = time(4, 0), time(9, 30)
        elif scope == "rth":
            start, end = time(9, 30), time(16, 0)
        elif scope == "afterhours":
            start, end = time(16, 0), time(20, 0)
        else:
            return bars
        return [
            bar
            for bar in bars
            if start <= bar.window_start_utc.astimezone(EASTERN).time() < end
        ]
