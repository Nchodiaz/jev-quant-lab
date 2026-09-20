# Phase 3 status — deterministic conditional research

## Implemented foundation

`ResearchObservation` is the explicit boundary between point-in-time features and future
outcomes. Every feature stores its availability timestamp and formula version and must be
available no later than the event anchor. Every target stores its own formula version and
must become available strictly after that anchor. Non-scalar conditional features and
non-finite outcomes are rejected.

`ObservationMatrixBuilder` requests registered features through `FeatureService`, obtains
future-only outcomes through `TargetFactory`, and emits an observation only when every
requested input and horizon is complete. Missing features and incomplete horizons remain
visible as skipped records with a reason; rows are never silently filled.

`ConditionalCohortExplorer` applies one or more declared conditions and compares the
matched, unmatched and baseline distributions. It reports coverage, missing-feature count,
minimum-sample status, distribution quantiles, deltas and stable condition/observation
hashes. It does not search thresholds, rank conditions or select a winning strategy.

The Streamlit workbench exposes a bounded one-feature/one-target conditional comparison
and can persist it using the same immutable Gold lineage registry as ordinary cohort
aggregates.

## Experiment accounting

Every executed conditional comparison is registered before its observation matrix is
built. Definitions and state transitions are append-only JSON artifacts backed by DuckDB
tables. Repeating an identical hypothesis creates another experiment ID and therefore
increments the true test count. Successful, failed and rejected attempts remain visible;
an existing terminal outcome cannot be replaced.

Definitions record the frozen universe/event hashes, feature and target formula versions,
declared conditions, hypothesis, partition and complexity budget. Outcomes record their
result hash and immutable cohort artifact, while failures retain their error and skipped-row
audit. The standard Discovery/Validation/Final Holdout firewall applies before registration.

The workbench permits up to eight manually declared conditions combined with AND. Every
filter and threshold contributes to the experiment complexity record. This remains a
manual interaction definition, not an automatic interaction search.

## Selection-risk diagnostics

The Experiment Audit workspace summarizes registered attempts, repeated definitions,
status counts, feature/outcome concentration, matched sample sizes and effect deltas. It
also reports result concentration by ticker and month, the largest absolute outcome's
share, and the matched mean after removing the largest winner.

Bonferroni alpha, expected nominal false positives and the familywise probability under an
explicit independence assumption are shown only as workload diagnostics. The application
does not produce p-values or adjusted discovery claims without a declared resampling design.

Robustness runs now include a deterministic permutation test that shuffles the frozen
condition labels within the declared month or ticker clusters. It reports empirical
directional and two-sided p-values only when at least two clusters exist and at least one
cluster contains label variation. The audit groups valid tests by partition, outcome and
cluster scheme, then reports Benjamini-Hochberg and the more conservative
Benjamini-Yekutieli adjusted p-values. The within-cluster exchangeability assumption and
the dependence guarantees of each correction remain explicit in the output.

## Frozen-condition robustness

A declared conditional experiment can optionally run deterministic cluster resampling by
calendar month or ticker. The seed, iteration count and confidence level are part of the
experiment definition. The output includes a percentile interval and expected-direction
stability, while reporting unsuccessful draws instead of silently replacing them.

The same frozen condition is evaluated across contiguous chronological slices and with
leave-one-month-out and leave-one-ticker-out diagnostics. No threshold is refit in any
slice. Fewer than two clusters or dates yields an explicit unavailable result and warning,
not a fabricated interval.

## Fixed temporal baselines

The Baseline Models workspace evaluates Ridge regression or logistic regression with fixed
hyperparameters. Each expanding-window fold fits its scaler and model only on earlier trade
dates, then evaluates the next contiguous block. Regression is compared with a historical
mean predictor; classification is compared with a prior-probability predictor.

Feature and outcome formula versions must be uniform, all inputs must be numeric and PIT,
and folds with insufficient samples or a single training class are explicitly skipped. The
registry stores out-of-time predictions, fold boundaries, coefficients in standardized
feature space, Dummy comparisons and failures. No model or hyperparameter search occurs,
and the UI does not expose Final Holdout.

## Batched observation materialization

`BatchedObservationMatrixBuilder` scans a frozen universe in bounded date windows, creates
PIT features and complete future targets, writes compact Parquet shards, and releases each
window's source bars before continuing. A manifest freezes universe/event hashes, feature
and target formula versions, horizons, batch size, partition, row counts and output hash.

The complete artifact is published with an atomic directory rename. Reusing the same
definition verifies and reloads the existing shards; Discovery callers cannot materialize
Validation or Final Holdout. Empty horizons and unavailable features are stored as skipped
records with reasons rather than imputed.

## Direct execution from materialized matrices

Each matrix now stores its frozen universe events alongside the Parquet shards and exposes
its definition, matrix version and verified output hash when loaded. Public discovery and
validation loaders enforce the partition firewall, validate event lineage and recompute the
artifact hash before returning observations.

Conditional cohorts and fixed temporal baselines can execute directly from that loaded
object. Their registered definitions and result audits retain the matrix version, output
hash and artifact path and explicitly record `recalculated: false`. The Materialized
Research workspace exposes this path without offering Final Holdout, feature recomputation,
threshold search, model selection or hyperparameter tuning.

## Still pending

- broader nonlinear baselines only after a fixed comparison protocol is approved;
- parameter sweeps remain intentionally disabled until their experiment-counting and
  holdout controls exist.
