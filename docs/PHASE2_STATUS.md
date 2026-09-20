# Phase 2 status — data quality, cohorts and targets

## Quality controls now enforced

- Reference staleness is computed from `as_of_date` and the versioned universe policy.
- Missing or stale market cap blocks default universe membership.
- Latest-only float snapshots become available at retrieval time and are never backfilled.
- Financial facts require `filing_date`; date-only EOD records become available at 00:00 UTC the following day.
- Conflicting market-cap snapshots and overlapping identity links are reported as errors.
- Ticker lineage uses FIGI/CIK-backed temporal `IdentityLink` records where available.
- Massive Flat Files remain immutable and unadjusted in RAW/Bronze. Comparison services apply explicit split price and volume factors.
- M1 HLC3 VWAP and DashFund 30m approximation have separate feature names and formula versions.

## Phase 2 calculations

`CohortAnalyzer` provides separate Runner and Gapper summaries. Every numeric distribution includes count, mean, median, minimum, p10, p25, p75, p90 and maximum. Runner close scope is mandatory (`rth` or `extended`) and completed sessions are required by default. Gapper statistics include sample/coverage, gap, PMH, PMH-to-open, open-to-HOD, HOD-to-close, open-to-close, gap fill, close behavior and HOD phase. Runner statistics include eligibility move, eligibility-to-HOD/close, peak extension, peak-to-close fade, MFE/MAE horizons, new-HOD probability, eligibility-price and cumulative-session-VWAP loss, time-to-HOD/LOD and HOD phase. Its four path labels are exhaustive combinations of a new post-eligibility HOD and holding the eligibility price at the selected close.

Cohort aggregates can be written as immutable Gold artifacts. Their manifests contain the universe version, exact event hash, parameters, formula version and result hash; a DuckDB lineage registry records every artifact. Reusing an analysis identity with changed results is rejected.

`TargetFactory` creates future-only MFE, MAE and forward-return records. A target is emitted only after its complete horizon exists. Targets are persisted under the selected Gold partition and are not registered as features.

`OverheadResistanceService` ranks prior high-volume sessions, applies corporate-action normalization, calculates RTH M1 VWAP and exposes active state, current-volume relationship and distance.

## Massive orchestration

`MassivePhase2Pipeline` downloads daily minute/day Flat Files into RAW, normalizes Bronze, and enriches selected tickers with ticker details, current split history and filing-date-filtered financial statements. The experimental float endpoint remains deliberately outside the hard-coded client because Massive currently documents it with a `vX` path; captured payloads can be normalized through `MassiveSilverIngestion.ingest_float_payload` without inventing a versioned contract.

`BatchedUniverseBuilder` scans long local-lake ranges in bounded date windows. Minute bars
exist in memory for only one window at a time, while daily/reference/fundamental/action
layers are loaded once and reused. Batch boundaries are audited and duplicate events are
rejected before one immutable Silver universe artifact is written.

## Still pending

- a provider-confirmed versioned float endpoint path;
- automated ticker-event ingestion from the experimental `vX` endpoint;
- batched cohort aggregation; universe and PIT/target observation construction are already
  batched, while interactive cohort aggregation still uses the bounded in-memory core.
