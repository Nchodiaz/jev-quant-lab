# Jev Quant Lab v0.5

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Tests](https://img.shields.io/badge/tests-78%20passing-2ea44f)

Localhost quantitative research laboratory for point-in-time Small-Cap research with Massive data and a future Jev-guided research loop.

## Why this project matters

This is a portfolio project focused on the parts of analytics that are easy to miss in a notebook:

- point-in-time data modeling that prevents look-ahead bias;
- reproducible Bronze, Silver and Gold data layers;
- bounded ingestion and analysis for datasets larger than memory;
- explicit data-quality, provenance and missing-data rules;
- temporal validation, baseline comparisons and experiment auditing;
- a Streamlit interface that lets a user inspect cohorts and results without touching code.

**Stack:** Python, Polars, pandas, DuckDB, PyArrow, scikit-learn, Plotly, Streamlit, Pydantic and pytest.

> The repository runs with clearly labelled synthetic demo data. Real market data and credentials stay local and are never committed.

## Core idea

The user first chooses a research universe:

- **Runner**: event-driven, can qualify from 04:00 ET onward when it becomes +20% or more from previous RTH close, >1M cumulative volume, $0.30–$20 and PIT market cap < $200M.
- **Gapper**: official RTH open gap >=20%, >1M pre-open volume, $0.30–$20 and PIT market cap < $200M. It is only knowable at the RTH open and therefore is not a premarket selector.

After sample membership is defined, both modes can use the same rich feature universe.

## Data philosophy

We do not reduce the research database to PMH or a handful of columns. We preserve rich raw data and classify the analytical vocabulary into:

- identity/reference;
- capital structure and fundamentals;
- current move/session state;
- volume/volatility;
- premarket/extended structure;
- historical Gapper statistics;
- analogous Runner statistics;
- statistical levels;
- Overhead Resistance;
- parameterized technical indicators;
- catalyst/filing/Jev labels;
- market regime;
- data-quality/provenance.

See `docs/DASHFUND_DATA_TAXONOMY.md`.

## Jev's future role

Jev will not be asked to calculate raw mathematics. It will receive structured research state, request registered features/interactions, rank hypotheses and guide the next deterministic experiment. The Feature Service calculates requested values point-in-time and caches them by formula version.

## Phase 1 status

Implemented:

- deterministic Runner and Gapper builders with distinct semantics;
- completed-M1-bar availability, sticky membership and next-executable Gapper timestamp;
- split/reverse-split-adjusted previous close;
- PIT reference/fundamental records with missing/stale rejection;
- bounded on-demand Feature Service with version/source-aware cache;
- Massive REST and S3-compatible Flat Files adapters;
- immutable RAW preservation, Bronze Parquet normalization and DuckDB ingestion manifest;
- physically separated Gold discovery/validation/final-holdout directories and access firewall;
- Streamlit workbench for universe construction, classified context and manual feature requests;
- clearly labelled synthetic PIT data for running the whole UI without credentials.

Planned calculators remain visible as `N/A`; they are never synthesized silently. Real Jev remains behind `MockJevAdapter`.

## Local setup

```powershell
python -m pip install -e ".[dev]"
Copy-Item .env.example .env
python -m streamlit run app.py
```

Open `http://localhost:8501`. The built-in data source is deliberately labelled as synthetic demo data.
The sidebar can instead select `Local Massive lake`; that route reads bounded date partitions from
`data/bronze/minute_bars`, completed daily bars from `data/bronze/day_bars`, and PIT reference,
fundamental and corporate-action Parquet records from the corresponding `data/silver` folders.
Missing required layers produce no eligible cases rather than falling back to demo data.

## Massive credentials and data lake

REST uses `MASSIVE_API_KEY`. Bulk Flat Files use their separate S3-compatible credentials:

```dotenv
MASSIVE_API_KEY=
MASSIVE_S3_ACCESS_KEY=
MASSIVE_S3_SECRET_KEY=
MASSIVE_S3_ENDPOINT=https://files.massive.com
MASSIVE_S3_BUCKET=flatfiles
```

The adapters never embed credentials in source or persisted request metadata. Large historical files are retained under `data/raw`, normalized into `data/bronze`, and recorded in `data/research.duckdb`. Massive Flat Files are unadjusted; corporate actions must be applied explicitly before historical comparisons.

```powershell
python -m jev_quant_lab.data.cli ingest-market-day --date 2025-01-02
python -m jev_quant_lab.data.cli enrich-ticker --ticker TEST --as-of-date 2025-01-01
python -m jev_quant_lab.data.cli build-universe-range `
  --mode runner --start-date 2025-01-01 --end-date 2025-12-31 --batch-days 20
python -m jev_quant_lab.data.cli experiment-summary --partition discovery --limit 20
python -m jev_quant_lab.data.cli materialize-observation-range `
  --mode runner --start-date 2025-01-01 --end-date 2025-12-31 `
  --feature move_from_prev_close_pct --feature float_rotation `
  --target forward_return_pct --horizon 60 --partition discovery
```

`build-universe-range` loads M1 partitions in bounded windows, reuses the smaller PIT
reference layers, verifies that no event is duplicated across batch boundaries and writes
one immutable Silver universe version for the complete requested range.
`materialize-observation-range` performs a second bounded pass over that universe and writes
compact, hash-verified Gold observation shards. Source M1 bars are released after each date
batch; incomplete features and future horizons remain explicit skipped records.

## Verification

Audit on 29 December 2026: 78 automated tests passed and Ruff reported no lint errors. The test run did not require a live market-data account; SOCKS proxy environments may need the optional `httpx[socks]` dependency.


```powershell
pytest -q
ruff check .
```

Phase 2 data-quality, cohort, target and Overhead semantics are documented in
[`docs/PHASE2_STATUS.md`](docs/PHASE2_STATUS.md).

The workbench can persist cohort aggregates as immutable Gold artifacts. Each artifact
records its universe/event lineage, analysis parameters, formula version and result hash;
the same analysis identity cannot be silently overwritten with different results.

The first deterministic Phase 3 component is documented in
[`docs/PHASE3_STATUS.md`](docs/PHASE3_STATUS.md): PIT feature/future-target observation
matrices and bounded conditional cohort comparisons, without automatic threshold search.
Every executed comparison receives a unique experiment ID and is counted even when it
fails or repeats an earlier definition.
The Experiment Audit page and `experiment-summary` command expose descriptive
multiple-testing and concentration warnings without claiming statistical significance.
Conditional experiments can additionally run seeded month/ticker cluster bootstrap,
chronological-slice stability and leave-one-group-out checks without refitting thresholds.
Their robustness output includes an explicit within-cluster permutation design. The Audit
page groups valid empirical p-values by outcome and cluster scheme and reports both BH and
conservative BY false-discovery adjustments.
The Baseline Models page provides fixed Ridge/logistic expanding-window evaluations against
Dummy predictors; preprocessing is fitted inside each training fold and no tuning occurs.
The Materialized Research page verifies an immutable Gold observation matrix and runs those
registered conditional or fixed-baseline analyses directly from its compact shards. Each
experiment records the matrix version and output hash and confirms that bars, features and
targets were not recalculated.

See `SETUP_WINDOWS.md` for the Windows starter.

## Portfolio context

**Ignacio Díaz Guidet** — Junior Data Analyst · Python · SQL · data quality

[LinkedIn](https://www.linkedin.com/in/nachodiazg/) · [Portfolio](https://github.com/Nchodiaz)
