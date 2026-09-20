from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from jev_quant_lab.data.models import MinuteBar, ReferenceSnapshot
from jev_quant_lab.data.pit_store import EASTERN, InMemoryPITStore
from jev_quant_lab.domain.universe import (
    GapperFilters,
    RunnerFilters,
    UniverseEvent,
    UniverseSpec,
)

UTC = ZoneInfo("UTC")


def _compare(value: float, threshold: float, operator: str) -> bool:
    if operator == "gt":
        return value > threshold
    if operator == "gte":
        return value >= threshold
    if operator == "lt":
        return value < threshold
    if operator == "lte":
        return value <= threshold
    raise ValueError(f"Unsupported operator: {operator}")


def _local_dt(day: date, at: time) -> datetime:
    return datetime.combine(day, at, tzinfo=EASTERN)


class UniverseBuilder:
    def __init__(self, store: InMemoryPITStore):
        self.store = store

    def build(self, spec: UniverseSpec) -> list[UniverseEvent]:
        events: list[UniverseEvent] = []
        day = spec.start_date
        while day <= spec.end_date:
            for ticker in self.store.tickers():
                event = (
                    self._build_runner(ticker, day, spec)
                    if spec.kind == "runner_events"
                    else self._build_gapper(ticker, day, spec)
                )
                if event is not None:
                    events.append(event)
            day += timedelta(days=1)
        return sorted(events, key=lambda event: (event.eligibility_ts_utc, event.ticker))

    def _reference_is_eligible(
        self,
        snapshot: ReferenceSnapshot | None,
        at_utc: datetime,
        spec: UniverseSpec,
    ) -> bool:
        if snapshot is None or snapshot.market_cap is None:
            return spec.metadata_policy.allow_missing_market_cap
        max_age = spec.metadata_policy.max_market_cap_age_days
        if snapshot.is_stale_at(at_utc.astimezone(EASTERN), max_age):
            return False
        filters = spec.filters
        if filters.max_market_cap is not None and not _compare(
            snapshot.market_cap,
            filters.max_market_cap,
            filters.market_cap_upper_operator,
        ):
            return False
        if filters.min_market_cap is not None and snapshot.market_cap < filters.min_market_cap:
            return False
        if filters.security_types and snapshot.security_type not in filters.security_types:
            return False
        return not (filters.exchanges and snapshot.primary_exchange not in filters.exchanges)

    def _session_bars(
        self, ticker: str, trade_date: date, start: time, end: time
    ) -> list[MinuteBar]:
        start_dt = _local_dt(trade_date, start)
        end_dt = _local_dt(trade_date, end)
        return [
            bar
            for bar in self.store.all_bars(ticker, trade_date)
            if bar.window_start_utc.astimezone(EASTERN) >= start_dt
            and bar.window_end_utc.astimezone(EASTERN) <= end_dt
        ]

    def _build_runner(
        self, ticker: str, trade_date: date, spec: UniverseSpec
    ) -> UniverseEvent | None:
        filters = spec.filters
        assert isinstance(filters, RunnerFilters)
        previous = self.store.previous_regular_close(ticker, trade_date)
        if previous is None or previous[0] <= 0:
            return None
        prev_close, _ = previous
        cumulative_volume = 0
        first_move_ts: datetime | None = None
        first_volume_ts: datetime | None = None

        for bar in self._session_bars(
            ticker, trade_date, filters.scan_start_et, filters.scan_end_et
        ):
            cumulative_volume += bar.volume
            known_at = bar.window_end_utc
            qualification_price = getattr(bar, filters.qualification_price_field)
            move_pct = 100.0 * (qualification_price / prev_close - 1.0)
            threshold_price = prev_close * (
                1.0 + filters.min_move_from_prev_close_pct / 100.0
            )
            move_ok = qualification_price >= threshold_price
            volume_ok = _compare(
                cumulative_volume,
                filters.min_cumulative_volume,
                filters.cumulative_volume_operator,
            )
            if move_ok and first_move_ts is None:
                first_move_ts = known_at
            if volume_ok and first_volume_ts is None:
                first_volume_ts = known_at
            price_ok = filters.min_price <= qualification_price <= filters.max_price
            snapshot = self.store.reference_as_of(ticker, known_at)
            reference_ok = self._reference_is_eligible(snapshot, known_at, spec)
            if not (move_ok and volume_ok and price_ok and reference_ok):
                continue
            return UniverseEvent(
                universe_kind="runner_events",
                ticker=ticker,
                trade_date=trade_date,
                eligibility_ts_utc=known_at,
                first_executable_ts_utc=known_at,
                eligibility_reason="all_runner_conditions_true_on_completed_bar",
                prev_regular_close=prev_close,
                qualification_price=qualification_price,
                market_cap_asof=snapshot.market_cap if snapshot else None,
                market_cap_available_at_utc=snapshot.available_from_utc if snapshot else None,
                cumulative_volume_at_eligibility=cumulative_volume,
                security_type=snapshot.security_type if snapshot else None,
                primary_exchange=snapshot.primary_exchange if snapshot else None,
                identity_id=self.store.resolve_identity(ticker, trade_date, known_at),
                source=bar.source if bar.source in {"massive", "demo"} else "massive",
                move_from_prev_close_pct_at_eligibility=move_pct,
                session_peak_move_pct_so_far=max(
                    100.0 * (seen.high / prev_close - 1.0)
                    for seen in self._session_bars(
                        ticker, trade_date, filters.scan_start_et, filters.scan_end_et
                    )
                    if seen.window_end_utc <= known_at
                ),
                first_move_threshold_ts_utc=first_move_ts,
                first_volume_threshold_ts_utc=first_volume_ts,
                data_quality_flags=list(snapshot.quality_flags) if snapshot else ["missing_market_cap"],
            )
        return None

    def _build_gapper(
        self, ticker: str, trade_date: date, spec: UniverseSpec
    ) -> UniverseEvent | None:
        filters = spec.filters
        assert isinstance(filters, GapperFilters)
        previous = self.store.previous_regular_close(ticker, trade_date)
        if previous is None or previous[0] <= 0:
            return None
        prev_close, _ = previous
        all_bars = self.store.all_bars(ticker, trade_date)
        open_local = _local_dt(trade_date, filters.rth_open_et)
        opening_bar = next(
            (
                bar
                for bar in all_bars
                if bar.window_start_utc.astimezone(EASTERN) == open_local
            ),
            None,
        )
        if opening_bar is None:
            return None
        preopen_volume = sum(
            bar.volume
            for bar in all_bars
            if _local_dt(trade_date, filters.premarket_start_et)
            <= bar.window_start_utc.astimezone(EASTERN)
            and bar.window_end_utc.astimezone(EASTERN) <= open_local
        )
        gap_pct = 100.0 * (opening_bar.open / prev_close - 1.0)
        if filters.gap_direction == "positive":
            gap_ok = gap_pct >= filters.min_rth_open_gap_pct
        elif filters.gap_direction == "negative":
            gap_ok = gap_pct <= -filters.min_rth_open_gap_pct
        else:
            gap_ok = abs(gap_pct) >= filters.min_rth_open_gap_pct
        price_ok = filters.min_price <= opening_bar.open <= filters.max_price
        volume_ok = _compare(
            preopen_volume,
            filters.min_preopen_cumulative_volume,
            filters.preopen_volume_operator,
        )
        eligibility_ts = open_local.astimezone(UTC)
        snapshot = self.store.reference_as_of(ticker, eligibility_ts)
        if not (
            gap_ok
            and price_ok
            and volume_ok
            and self._reference_is_eligible(snapshot, eligibility_ts, spec)
        ):
            return None
        return UniverseEvent(
            universe_kind="gapper_events",
            ticker=ticker,
            trade_date=trade_date,
            eligibility_ts_utc=eligibility_ts,
            first_executable_ts_utc=opening_bar.window_end_utc,
            eligibility_reason="official_rth_open_gap_and_preopen_filters_true",
            prev_regular_close=prev_close,
            qualification_price=opening_bar.open,
            market_cap_asof=snapshot.market_cap if snapshot else None,
            market_cap_available_at_utc=snapshot.available_from_utc if snapshot else None,
            cumulative_volume_at_eligibility=preopen_volume,
            security_type=snapshot.security_type if snapshot else None,
            primary_exchange=snapshot.primary_exchange if snapshot else None,
            identity_id=self.store.resolve_identity(ticker, trade_date, eligibility_ts),
            source=opening_bar.source if opening_bar.source in {"massive", "demo"} else "massive",
            official_rth_open=opening_bar.open,
            official_rth_gap_pct=gap_pct,
            preopen_cumulative_volume=preopen_volume,
            data_quality_flags=list(snapshot.quality_flags) if snapshot else ["missing_market_cap"],
        )
