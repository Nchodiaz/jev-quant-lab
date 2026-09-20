from __future__ import annotations

import hashlib
import shutil
from datetime import date
from pathlib import Path
from typing import ClassVar

import polars as pl

from jev_quant_lab.data.storage import LocalStore


class MassiveIngestionService:
    """Preserve immutable provider files, then normalize them into Bronze Parquet."""

    MINUTE_COLUMNS: ClassVar[set[str]] = {
        "ticker",
        "volume",
        "open",
        "close",
        "high",
        "low",
        "window_start",
        "transactions",
    }
    DAY_COLUMNS: ClassVar[set[str]] = {
        "ticker",
        "volume",
        "open",
        "close",
        "high",
        "low",
    }

    def __init__(self, store: LocalStore):
        self.store = store

    @staticmethod
    def sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with Path(path).open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def preserve_raw_file(self, source: Path, dataset: str, trade_date: date) -> Path:
        source = Path(source)
        destination = (
            self.store.root
            / "raw"
            / "massive"
            / "flatfiles"
            / dataset
            / f"{trade_date:%Y}"
            / f"{trade_date:%m}"
            / f"{trade_date:%Y-%m-%d}.csv.gz"
        )
        destination.parent.mkdir(parents=True, exist_ok=True)
        if source.resolve() != destination.resolve():
            if destination.exists() and self.sha256(destination) != self.sha256(source):
                raise FileExistsError(f"RAW file already exists with different content: {destination}")
            if not destination.exists():
                shutil.copy2(source, destination)
        return destination

    def import_minute_flat_file(self, source: Path, trade_date: date) -> Path:
        raw_path = self.preserve_raw_file(source, "minute_aggs_v1", trade_date)
        frame = pl.read_csv(raw_path)
        missing = self.MINUTE_COLUMNS - set(frame.columns)
        if missing:
            raise ValueError(f"Massive minute file missing columns: {sorted(missing)}")
        normalized = (
            frame.select(sorted(self.MINUTE_COLUMNS))
            .with_columns(
                pl.from_epoch("window_start", time_unit="ns").dt.replace_time_zone("UTC").alias("window_start_utc"),
                pl.lit(trade_date).cast(pl.Date).alias("trade_date"),
                pl.lit("massive_flat_files").alias("source"),
                pl.lit(str(raw_path)).alias("source_file"),
                pl.lit(self.sha256(raw_path)).alias("source_hash"),
                pl.lit(False).alias("adjusted"),
            )
            .with_columns(
                (pl.col("window_start_utc") + pl.duration(minutes=1)).alias("window_end_utc")
            )
            .drop("window_start")
            .sort(["ticker", "window_start_utc"])
        )
        destination = (
            self.store.root
            / "bronze"
            / "minute_bars"
            / f"trade_date={trade_date.isoformat()}"
            / "part-0.parquet"
        )
        destination.parent.mkdir(parents=True, exist_ok=True)
        normalized.write_parquet(destination)
        self.store.record_ingestion(
            dataset="minute_aggs_v1",
            trade_date=trade_date,
            raw_path=raw_path,
            raw_sha256=self.sha256(raw_path),
            bronze_path=destination,
            row_count=normalized.height,
        )
        return destination

    def import_day_flat_file(self, source: Path, trade_date: date) -> Path:
        raw_path = self.preserve_raw_file(source, "day_aggs_v1", trade_date)
        frame = pl.read_csv(raw_path)
        missing = self.DAY_COLUMNS - set(frame.columns)
        if missing:
            raise ValueError(f"Massive day file missing columns: {sorted(missing)}")
        normalized = (
            frame.select(sorted(self.DAY_COLUMNS))
            .with_columns(
                pl.lit(trade_date).cast(pl.Date).alias("trade_date"),
                pl.lit("massive_flat_files").alias("source"),
                pl.lit(str(raw_path)).alias("source_file"),
                pl.lit(self.sha256(raw_path)).alias("source_hash"),
                pl.lit(False).alias("adjusted"),
            )
            .sort("ticker")
        )
        destination = (
            self.store.root
            / "bronze"
            / "day_bars"
            / f"trade_date={trade_date.isoformat()}"
            / "part-0.parquet"
        )
        destination.parent.mkdir(parents=True, exist_ok=True)
        normalized.write_parquet(destination)
        self.store.record_ingestion(
            dataset="day_aggs_v1",
            trade_date=trade_date,
            raw_path=raw_path,
            raw_sha256=self.sha256(raw_path),
            bronze_path=destination,
            row_count=normalized.height,
        )
        return destination
