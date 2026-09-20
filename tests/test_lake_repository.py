from datetime import date

import polars as pl

from jev_quant_lab.data.models import DailyBar, ReferenceSnapshot
from jev_quant_lab.data.repository import LakePITRepository
from jev_quant_lab.data.storage import LocalStore


def write_models(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    pl.DataFrame([row.model_dump(mode="python") for row in rows]).write_parquet(path)


def test_lake_repository_loads_only_requested_minute_partition(tmp_path):
    store = LocalStore(tmp_path)
    daily = DailyBar(
        ticker="TEST",
        trade_date=date(2025, 1, 1),
        open=10,
        high=11,
        low=9,
        close=10,
        volume=100,
    )
    write_models(
        store.root / "bronze" / "day_bars" / "trade_date=2025-01-01" / "part.parquet",
        [daily],
    )
    reference = ReferenceSnapshot(
        ticker="TEST",
        as_of_date=date(2025, 1, 1),
        available_from_utc="2025-01-01T20:00:00Z",
        market_cap=100_000_000,
        security_type="CS",
        primary_exchange="XNAS",
    )
    write_models(
        store.root / "silver" / "reference_snapshots" / "part.parquet", [reference]
    )
    loaded = LakePITRepository(store).load(date(2025, 1, 2), date(2025, 1, 2))
    assert loaded.minute_bars == []
    assert loaded.daily_bars[0].close == 10
    assert loaded.reference_snapshots[0].market_cap == 100_000_000
