from __future__ import annotations

import argparse
import json
from datetime import UTC, date, datetime, time, timedelta

from jev_quant_lab.analysis.batch_matrix import BatchedObservationMatrixBuilder
from jev_quant_lab.analysis.matrix import MatrixFeatureSpec
from jev_quant_lab.config import settings
from jev_quant_lab.data.ingestion import MassiveIngestionService
from jev_quant_lab.data.massive_client import MassiveFlatFileAdapter, MassiveRestClient
from jev_quant_lab.data.repository import LakePITRepository
from jev_quant_lab.data.silver_ingestion import MassiveSilverIngestion
from jev_quant_lab.data.storage import LocalStore
from jev_quant_lab.domain.universe import UniverseSpec
from jev_quant_lab.research.diagnostics import ExperimentDiagnostics
from jev_quant_lab.research.experiments import ExperimentRegistry
from jev_quant_lab.universe.batch import BatchedUniverseBuilder


def _flat_adapter() -> MassiveFlatFileAdapter:
    return MassiveFlatFileAdapter(
        settings.massive_s3_access_key or "",
        settings.massive_s3_secret_key or "",
        endpoint_url=settings.massive_s3_endpoint,
        bucket=settings.massive_s3_bucket,
    )


def ingest_market_day(trade_date: date) -> None:
    store = LocalStore()
    adapter = _flat_adapter()
    ingestion = MassiveIngestionService(store)
    raw_root = store.root / "raw"
    minute = adapter.download_day("minute", trade_date, raw_root)
    daily = adapter.download_day("day", trade_date, raw_root)
    print(ingestion.import_minute_flat_file(minute, trade_date))
    print(ingestion.import_day_flat_file(daily, trade_date))


def enrich_ticker(ticker: str, as_of_date: date, include_financials: bool) -> None:
    store = LocalStore()
    silver = MassiveSilverIngestion(store)
    available_from = datetime.combine(
        as_of_date + timedelta(days=1), time.min, tzinfo=UTC
    )
    with MassiveRestClient(
        settings.massive_api_key or "", raw_root=store.root / "raw"
    ) as client:
        silver.ingest_reference_payload(
            client.ticker_details(ticker, as_of_date),
            as_of_date=as_of_date,
            available_from_utc=available_from,
        )
        silver.ingest_splits_payload(client.splits(ticker))
        if include_financials:
            for statement in (
                "balance-sheets",
                "income-statements",
                "cash-flow-statements",
            ):
                silver.ingest_financial_payload(
                    client.financial_statement(
                        statement, ticker, filing_date_lte=as_of_date
                    ),
                    ticker=ticker,
                    statement=statement,
                )


def _universe_spec_from_args(args: argparse.Namespace) -> UniverseSpec:
    mode = args.mode
    shared = {
        "min_price": args.min_price,
        "max_price": args.max_price,
        "max_market_cap": args.max_market_cap,
    }
    if mode == "runner":
        filters = {
            **shared,
            "mode": "runner",
            "min_move_from_prev_close_pct": args.min_move,
            "min_cumulative_volume": args.min_volume,
        }
        kind = "runner_events"
    else:
        filters = {
            **shared,
            "mode": "gapper",
            "min_rth_open_gap_pct": args.min_move,
            "min_preopen_cumulative_volume": args.min_volume,
        }
        kind = "gapper_events"
    return UniverseSpec(
        name=args.name or f"cli_{mode}",
        start_date=args.start_date,
        end_date=args.end_date,
        kind=kind,
        filters=filters,
        policy={"mode": mode},
        metadata_policy={
            "point_in_time": True,
            "allow_missing_market_cap": False,
            "max_market_cap_age_days": args.max_reference_age_days,
        },
    )


def build_universe_range(args: argparse.Namespace) -> None:
    spec = _universe_spec_from_args(args)
    local = LocalStore()
    result, path = BatchedUniverseBuilder(
        LakePITRepository(local)
    ).build_and_persist(spec, batch_days=args.batch_days)
    print(
        json.dumps(
            {
                "event_count": len(result.events),
                "batch_count": len(result.batches),
                "batches": [row.model_dump(mode="json") for row in result.batches],
                "artifact_path": str(path),
            },
            indent=2,
        )
    )


def materialize_observation_range(args: argparse.Namespace) -> None:
    spec = _universe_spec_from_args(args)
    local = LocalStore()
    repository = LakePITRepository(local)
    universe = BatchedUniverseBuilder(repository).build(
        spec, batch_days=args.batch_days
    )
    local.persist_universe_events(spec, universe.events)
    result = BatchedObservationMatrixBuilder(repository).build(
        spec,
        universe.events,
        features=[MatrixFeatureSpec(name=name) for name in args.feature],
        horizons_minutes=tuple(args.horizon or [60]),
        target_names=tuple(args.target or ["forward_return_pct"]),
        partition=args.partition,
        batch_days=args.batch_days,
    )
    print(
        json.dumps(
            {
                "matrix_version": result.matrix_version,
                "artifact_path": str(result.artifact_path),
                "observation_count": len(result.observations),
                "skipped_count": len(result.skipped),
                "batch_count": len(result.batches),
                "cache_hit": result.cache_hit,
            },
            indent=2,
        )
    )


def experiment_summary(partition: str | None, limit: int, nominal_alpha: float) -> None:
    store = LocalStore()
    registry = ExperimentRegistry(store)
    diagnostics = (
        ExperimentDiagnostics(store).report(
            partition=partition, nominal_alpha=nominal_alpha
        )
        if partition
        else None
    )
    print(
        json.dumps(
            {
                "partition": partition or "all",
                "status_counts": registry.status_counts(partition=partition),
                "recent": registry.recent(partition=partition, limit=limit),
                "selection_risk": diagnostics,
            },
            indent=2,
        )
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Jev Quant Lab Massive ingestion")
    commands = parser.add_subparsers(dest="command", required=True)
    day_parser = commands.add_parser("ingest-market-day")
    day_parser.add_argument("--date", required=True, type=date.fromisoformat)
    ticker_parser = commands.add_parser("enrich-ticker")
    ticker_parser.add_argument("--ticker", required=True)
    ticker_parser.add_argument("--as-of-date", required=True, type=date.fromisoformat)
    ticker_parser.add_argument("--skip-financials", action="store_true")
    range_parser = commands.add_parser("build-universe-range")
    range_parser.add_argument("--mode", choices=["runner", "gapper"], required=True)
    range_parser.add_argument("--start-date", required=True, type=date.fromisoformat)
    range_parser.add_argument("--end-date", required=True, type=date.fromisoformat)
    range_parser.add_argument("--name")
    range_parser.add_argument("--batch-days", type=int, default=20)
    range_parser.add_argument("--min-price", type=float, default=0.30)
    range_parser.add_argument("--max-price", type=float, default=20.0)
    range_parser.add_argument("--max-market-cap", type=float, default=200_000_000)
    range_parser.add_argument("--min-move", type=float, default=20.0)
    range_parser.add_argument("--min-volume", type=int, default=1_000_000)
    range_parser.add_argument("--max-reference-age-days", type=int, default=7)
    matrix_parser = commands.add_parser("materialize-observation-range")
    matrix_parser.add_argument("--mode", choices=["runner", "gapper"], required=True)
    matrix_parser.add_argument("--start-date", required=True, type=date.fromisoformat)
    matrix_parser.add_argument("--end-date", required=True, type=date.fromisoformat)
    matrix_parser.add_argument("--name")
    matrix_parser.add_argument("--batch-days", type=int, default=20)
    matrix_parser.add_argument("--min-price", type=float, default=0.30)
    matrix_parser.add_argument("--max-price", type=float, default=20.0)
    matrix_parser.add_argument("--max-market-cap", type=float, default=200_000_000)
    matrix_parser.add_argument("--min-move", type=float, default=20.0)
    matrix_parser.add_argument("--min-volume", type=int, default=1_000_000)
    matrix_parser.add_argument("--max-reference-age-days", type=int, default=7)
    matrix_parser.add_argument("--feature", action="append", required=True)
    matrix_parser.add_argument("--target", action="append")
    matrix_parser.add_argument("--horizon", action="append", type=int)
    matrix_parser.add_argument(
        "--partition", choices=["discovery", "validation"], default="discovery"
    )
    summary_parser = commands.add_parser("experiment-summary")
    summary_parser.add_argument(
        "--partition", choices=["discovery", "validation", "final_holdout"]
    )
    summary_parser.add_argument("--limit", type=int, default=20)
    summary_parser.add_argument("--nominal-alpha", type=float, default=0.05)
    args = parser.parse_args()
    if args.command == "ingest-market-day":
        ingest_market_day(args.date)
    elif args.command == "enrich-ticker":
        enrich_ticker(args.ticker, args.as_of_date, not args.skip_financials)
    elif args.command == "build-universe-range":
        build_universe_range(args)
    elif args.command == "materialize-observation-range":
        materialize_observation_range(args)
    else:
        experiment_summary(args.partition, args.limit, args.nominal_alpha)


if __name__ == "__main__":
    main()
