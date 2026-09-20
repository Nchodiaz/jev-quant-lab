# Experiment protocol

## 1. Freeze the universe
Version the universe before research begins.

## 2. Freeze data/feature versions
Every experiment records raw source versions, feature formula versions and Jev schema versions.

## 3. Discovery
Allowed:
- exploratory cohorts
- feature interactions
- coarse parameter sweeps
- baseline ML
- Jev research routing

Not allowed:
- final holdout access
- manual cherry-picking from future partitions

## 4. Validation
Use a later time block. Evaluate:
- net expectancy after costs
- minimum trade count
- profit factor / win rate where relevant
- drawdown
- month/ticker concentration
- direction/regime concentration
- degradation vs discovery

## 5. Robustness
Before holdout:
- perturb thresholds and time windows
- inspect parameter neighborhoods / plateaus
- slippage/fee sensitivity
- leave-one-month-out
- leave-largest-winners-out
- top-N ticker contribution
- bootstrap / Monte Carlo sequencing
- walk-forward windows

## 6. Multiple testing
The experiment registry must count every tested hypothesis, including failures. Do not report a strategy as if it were the only test performed. Add false-discovery / selection-bias controls as the search volume grows.

For frozen conditional experiments, empirical p-values require the declared
within-cluster permutation design. Group completed tests by partition, outcome and cluster
scheme. Report both Benjamini-Hochberg and Benjamini-Yekutieli adjustments; use BY as the
conservative reference when dependence between tests is unknown. Tests without sufficient
clusters or within-cluster label variation remain explicitly unavailable and cannot enter
the corrected family.

## 7. Complexity budget
Prefer fewer conditions. Record number of filters, free parameters and interactions. Reject strategies whose edge requires razor-thin exact thresholds without a stable neighborhood.

## 8. Final holdout
Run once for promotion. If the strategy is modified after seeing holdout results, that holdout is burned and a new untouched period is required.

## 9. Strategy promotion
Promotion should be deterministic. Jev may comment/score but cannot override a failed validation gate.
