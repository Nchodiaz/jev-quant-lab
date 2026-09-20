from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, ClassVar

import httpx


class MassiveRestClient:
    """Thin documented-endpoint adapter. Bulk historical ingestion should use Flat Files."""

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.massive.com",
        raw_root: Path | None = None,
    ):
        if not api_key:
            raise ValueError("Massive API key is required")
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.client = httpx.Client(timeout=30)
        self.raw_root = Path(raw_root) if raw_root else None

    def _get(self, path: str, params: dict | None = None) -> dict:
        params = dict(params or {})
        params["apiKey"] = self.api_key
        r = self.client.get(f"{self.base_url}{path}", params=params)
        r.raise_for_status()
        payload = r.json()
        self._preserve_raw(path, payload)
        return payload

    def _preserve_raw(self, path: str, payload: dict) -> Path | None:
        if self.raw_root is None:
            return None
        timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        path_hash = hashlib.sha256(path.encode()).hexdigest()[:12]
        destination = self.raw_root / "massive" / "rest" / f"{timestamp}_{path_hash}.json"
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
        return destination

    def ticker_details(self, ticker: str, as_of: date | None = None) -> dict:
        params = {"date": as_of.isoformat()} if as_of else None
        return self._get(f"/v3/reference/tickers/{ticker}", params)

    def news(self, ticker: str, limit: int = 100) -> dict:
        return self._get("/v2/reference/news", {"ticker": ticker, "limit": limit})

    def aggregates(self, ticker: str, multiplier: int, timespan: str, start: str, end: str, adjusted: bool = False) -> dict:
        path = f"/v2/aggs/ticker/{ticker}/range/{multiplier}/{timespan}/{start}/{end}"
        return self._get(path, {"adjusted": str(adjusted).lower(), "sort": "asc", "limit": 50000})

    def splits(self, ticker: str, *, limit: int = 1000) -> dict:
        return self._get("/stocks/v1/splits", {"ticker": ticker, "limit": limit})

    def financial_statement(
        self,
        statement: str,
        ticker: str,
        *,
        filing_date_lte: date | None = None,
        limit: int = 100,
    ) -> dict:
        allowed = {"balance-sheets", "income-statements", "cash-flow-statements", "ratios"}
        if statement not in allowed:
            raise ValueError(f"Unsupported financial statement: {statement}")
        ticker_param = "ticker" if statement == "ratios" else "tickers"
        params: dict[str, Any] = {ticker_param: ticker, "limit": limit}
        if filing_date_lte:
            params["filing_date.lte"] = filing_date_lte.isoformat()
        return self._get(f"/stocks/financials/v1/{statement}", params)

    def close(self) -> None:
        self.client.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()


class MassiveFlatFileAdapter:
    """Contract for bulk ingestion. Implement against the user's Massive S3-compatible access.

    Official stock paths used by the design:
      us_stocks_sip/minute_aggs_v1
      us_stocks_sip/day_aggs_v1
      us_stocks_sip/trades_v1
      us_stocks_sip/quotes_v1

    Do not guess credential semantics here; wire the exact current Massive Flat Files auth
    documented for the user's plan when implementing this adapter.
    """

    dataset_paths: ClassVar[dict[str, str]] = {
        "minute": "us_stocks_sip/minute_aggs_v1",
        "day": "us_stocks_sip/day_aggs_v1",
        "trades": "us_stocks_sip/trades_v1",
        "quotes": "us_stocks_sip/quotes_v1",
    }

    def __init__(
        self,
        access_key: str,
        secret_key: str,
        *,
        endpoint_url: str = "https://files.massive.com",
        bucket: str = "flatfiles",
        s3_client=None,
    ) -> None:
        if not access_key or not secret_key:
            raise ValueError("Massive Flat Files access key and secret key are required")
        self.bucket = bucket
        self.endpoint_url = endpoint_url
        if s3_client is not None:
            self.client = s3_client
        else:
            import boto3
            from botocore.config import Config

            session = boto3.Session(
                aws_access_key_id=access_key,
                aws_secret_access_key=secret_key,
            )
            self.client = session.client(
                "s3",
                endpoint_url=endpoint_url,
                config=Config(signature_version="s3v4"),
            )

    @classmethod
    def object_key(cls, dataset: str, trade_date: date) -> str:
        if dataset not in cls.dataset_paths:
            raise ValueError(f"Unknown Massive Flat Files dataset: {dataset}")
        return (
            f"{cls.dataset_paths[dataset]}/{trade_date:%Y}/{trade_date:%m}/"
            f"{trade_date:%Y-%m-%d}.csv.gz"
        )

    def download_day(self, dataset: str, trade_date: date, raw_root: Path) -> Path:
        key = self.object_key(dataset, trade_date)
        destination = Path(raw_root) / "massive" / "flatfiles" / key
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            return destination
        temporary = destination.with_suffix(destination.suffix + ".partial")
        self.client.download_file(self.bucket, key, str(temporary))
        temporary.replace(destination)
        return destination
