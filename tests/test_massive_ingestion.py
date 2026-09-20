from datetime import date
from gzip import open as gzip_open

import polars as pl

from jev_quant_lab.data.ingestion import MassiveIngestionService
from jev_quant_lab.data.massive_client import MassiveFlatFileAdapter, MassiveRestClient
from jev_quant_lab.data.storage import LocalStore


def test_massive_flat_file_key_matches_documented_layout():
    assert MassiveFlatFileAdapter.object_key("minute", date(2025, 11, 5)) == (
        "us_stocks_sip/minute_aggs_v1/2025/11/2025-11-05.csv.gz"
    )


def test_minute_ingestion_preserves_raw_and_writes_bronze(tmp_path):
    incoming = tmp_path / "incoming.csv.gz"
    with gzip_open(incoming, "wt", encoding="utf-8") as handle:
        handle.write("ticker,volume,open,close,high,low,window_start,transactions\n")
        handle.write("TEST,100,10,10.5,11,9.5,1735813800000000000,25\n")

    store = LocalStore(tmp_path / "lake")
    service = MassiveIngestionService(store)
    bronze = service.import_minute_flat_file(incoming, date(2025, 1, 2))

    raw = (
        store.root
        / "raw"
        / "massive"
        / "flatfiles"
        / "minute_aggs_v1"
        / "2025"
        / "01"
        / "2025-01-02.csv.gz"
    )
    assert raw.exists()
    assert raw.read_bytes() == incoming.read_bytes()
    frame = pl.read_parquet(bronze)
    assert frame.height == 1
    assert frame["source"][0] == "massive_flat_files"
    assert frame["adjusted"][0] is False
    assert frame["window_end_utc"][0] > frame["window_start_utc"][0]

    with store.connect() as connection:
        manifest = connection.execute("SELECT row_count FROM ingestion_manifest").fetchone()
    assert manifest == (1,)


def test_day_ingestion_writes_previous_close_source(tmp_path):
    incoming = tmp_path / "day.csv.gz"
    with gzip_open(incoming, "wt", encoding="utf-8") as handle:
        handle.write("ticker,volume,open,close,high,low,window_start,transactions\n")
        handle.write("TEST,1000,9,10,11,8,1735776000000000000,50\n")
    service = MassiveIngestionService(LocalStore(tmp_path / "lake"))
    destination = service.import_day_flat_file(incoming, date(2025, 1, 2))
    frame = pl.read_parquet(destination)
    assert frame["close"][0] == 10
    assert frame["trade_date"][0] == date(2025, 1, 2)
    assert frame["adjusted"][0] is False


def test_ratios_endpoint_uses_singular_ticker_parameter(monkeypatch):
    client = MassiveRestClient("secret")
    captured = {}

    def fake_get(path, params):
        captured.update({"path": path, "params": params})
        return {"results": []}

    monkeypatch.setattr(client, "_get", fake_get)
    client.financial_statement("ratios", "TEST")
    assert captured["params"]["ticker"] == "TEST"
    assert "tickers" not in captured["params"]
    client.close()
