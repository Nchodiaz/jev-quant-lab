# Roadmap

## Phase 0 — scaffold (included)
- Domain schemas
- Strategy DSL
- Demo Streamlit UI
- DuckDB/Parquet storage contract
- Massive adapter interfaces
- Mock Jev adapter
- Holdout firewall primitive

## Phase 1 — universe + data
- Bulk Massive minute/day flat-file downloader
- Daily screen at configurable as-of time
- Ticker identity and corporate-action handling
- Point-in-time ticker/fundamental snapshots
- Data quality report

## Phase 2 — feature/target factory
- Premarket/RTH/AH phase definitions
- Runner move/extension, RVOL, rotations, VWAP, PMH/PML, HOD/LOD-so-far
- Multi-horizon MFE/MAE and forward returns
- Target definitions and leakage tests

## Phase 3 — deterministic research
- Cohort explorer (mean/median/quantiles/distributions) — implemented
- Conditional statistics — implemented for explicitly declared conditions
- Up to eight manually declared feature conditions — implemented; no automatic search
- Fixed Ridge/logistic temporal baselines — implemented without tuning
- Direct conditional/baseline execution from hash-verified materialized matrices — implemented
- Experiment registry — implemented for conditional tests, including failed attempts
- Selection-risk and concentration audit — implemented descriptively
- Frozen-condition cluster bootstrap and temporal stability — implemented
- Cluster-permutation p-values with BH/BY experiment-family correction — implemented
- Batched PIT/target observation matrices — implemented
- Parameter sweeps — disabled pending multiple-testing controls

## Phase 4 — Jev
- Real TypeSafe adapter
- Catalyst/dilution/context labeling
- Research-priority decisions
- Cost/token telemetry and caching

## Phase 5 — strategy validation
- Minute event backtester
- Costs/slippage/short locate assumptions
- Walk-forward
- Monte Carlo/resampling
- parameter plateau analysis
- multiple-testing controls / deflated selection metrics

## Phase 6 — strategy library
- Promotion/rejection gates
- Correlation and regime dependence
- Portfolio of strategies
- Export to executable strategy specs for downstream engines
