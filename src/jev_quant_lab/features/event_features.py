from __future__ import annotations

import polars as pl


def add_intraday_features(df: pl.DataFrame) -> pl.DataFrame:
    required = {"ticker", "ts", "open", "high", "low", "close", "volume"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"Missing columns: {sorted(missing)}")

    return (
        df.sort(["ticker", "ts"])
        .with_columns([
            (pl.col("volume") / pl.col("volume").rolling_median(window_size=20).over("ticker"))
                .alias("volume_ratio_1m_vs_20m_median"),
            pl.col("high").cum_max().over("ticker").alias("running_high"),
            pl.col("low").cum_min().over("ticker").alias("running_low"),
        ])
    )
