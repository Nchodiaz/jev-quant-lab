from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import TypeVar

import polars as pl
from pydantic import BaseModel

from jev_quant_lab.data.models import (
    CorporateAction,
    DailyBar,
    FloatSnapshot,
    FundamentalFact,
    IdentityLink,
    MinuteBar,
    ReferenceSnapshot,
)
from jev_quant_lab.data.pit_store import InMemoryPITStore
from jev_quant_lab.data.storage import LocalStore

ModelT = TypeVar("ModelT", bound=BaseModel)


class LakePITRepository:
    """Load a bounded date slice from the local Bronze/Silver lake into the PIT core."""

    def __init__(self, store: LocalStore):
        self.store = store

    @staticmethod
    def _models(paths: list[Path], model: type[ModelT]) -> list[ModelT]:
        if not paths:
            return []
        frames = [pl.read_parquet(path) for path in paths]
        return [model.model_validate(row) for row in pl.concat(frames, how="diagonal").to_dicts()]

    def _dated_paths(self, dataset: str, start_date: date, end_date: date) -> list[Path]:
        root = self.store.root / "bronze" / dataset
        paths = []
        if not root.exists():
            return paths
        day = start_date
        while day <= end_date:
            partition = root / f"trade_date={day.isoformat()}"
            paths.extend(sorted(partition.glob("*.parquet")))
            day = date.fromordinal(day.toordinal() + 1)
        return paths

    def load(self, start_date: date, end_date: date) -> InMemoryPITStore:
        if end_date < start_date:
            raise ValueError("end_date must be >= start_date")
        minute_bars = self._models(
            self._dated_paths("minute_bars", start_date, end_date), MinuteBar
        )
        daily_bars, references, facts, floats, actions, identities = self._static_data(
            end_date
        )
        return InMemoryPITStore(
            minute_bars=minute_bars,
            daily_bars=daily_bars,
            reference_snapshots=references,
            fundamental_facts=facts,
            float_snapshots=floats,
            corporate_actions=actions,
            identity_links=identities,
        )

    def iter_load(
        self,
        start_date: date,
        end_date: date,
        *,
        batch_days: int = 20,
    ) -> Iterator[tuple[date, date, InMemoryPITStore]]:
        """Load minute bars in bounded date windows while reusing static PIT layers."""
        if end_date < start_date:
            raise ValueError("end_date must be >= start_date")
        if batch_days < 1:
            raise ValueError("batch_days must be >= 1")
        static = self._static_data(end_date)
        batch_start = start_date
        while batch_start <= end_date:
            batch_end = min(
                batch_start + timedelta(days=batch_days - 1), end_date
            )
            minute_bars = self._models(
                self._dated_paths("minute_bars", batch_start, batch_end), MinuteBar
            )
            daily_bars, references, facts, floats, actions, identities = static
            yield (
                batch_start,
                batch_end,
                InMemoryPITStore(
                    minute_bars=minute_bars,
                    daily_bars=daily_bars,
                    reference_snapshots=references,
                    fundamental_facts=facts,
                    float_snapshots=floats,
                    corporate_actions=actions,
                    identity_links=identities,
                ),
            )
            batch_start = batch_end + timedelta(days=1)

    def _static_data(
        self, end_date: date
    ) -> tuple[
        list[DailyBar],
        list[ReferenceSnapshot],
        list[FundamentalFact],
        list[FloatSnapshot],
        list[CorporateAction],
        list[IdentityLink],
    ]:
        # Include earlier completed daily bars so previous-close and ADR queries work.
        daily_paths = sorted((self.store.root / "bronze" / "day_bars").glob("**/*.parquet"))
        daily_bars = [
            row
            for row in self._models(daily_paths, DailyBar)
            if row.trade_date <= end_date
        ]
        silver = self.store.root / "silver"
        references = self._models(
            sorted((silver / "reference_snapshots").glob("**/*.parquet")), ReferenceSnapshot
        )
        facts = self._models(
            sorted((silver / "fundamental_facts").glob("**/*.parquet")), FundamentalFact
        )
        floats = self._models(
            sorted((silver / "float_snapshots").glob("**/*.parquet")), FloatSnapshot
        )
        actions = self._models(
            sorted((silver / "corporate_actions").glob("**/*.parquet")), CorporateAction
        )
        identities = self._models(
            sorted((silver / "identity_links").glob("**/*.parquet")), IdentityLink
        )
        return daily_bars, references, facts, floats, actions, identities
