# Jev research workflow

## Principle

Jev is a probabilistic research router and contextual labeler. It may decide which registered data/feature it wants next, but deterministic code remains responsible for calculations, point-in-time retrieval, joins, backtests, costs and statistical validation.

## Stage A: contextual labels
Use Jev where the input is messy text/state and the output can be bounded:
- catalyst materiality
- catalyst novelty
- dilution risk
- financing pressure
- promotionality
- squeeze-environment characteristics

Store every answer with source timestamps and schema version.

## Stage B: research routing
Build a compact state from completed experiments:
- universe definition and sample size
- baseline distributions
- feature-family summaries
- interaction summaries
- rejected/accepted experiments
- correlation/overlap with existing strategies

Ask independent questions such as:
- Choice: which registered feature family deserves the next compute budget?
- Choice: which registered strategy template fits the evidence?
- Noul: is interaction X worth a deterministic parameter sweep?
- Score: how robust/plausible is this hypothesis on an ordinal scale?

## Stage C: deterministic search
The app expands registered ranges and runs the actual statistics/backtests.

## Stage D: feedback
Return only discovery + validation summaries to Jev. Never expose final holdout outcomes during iterative research.

## Promotion gate
Jev cannot promote a strategy alone. Promotion is deterministic and should require at least:
- minimum trade count
- positive net expectancy after costs
- acceptable drawdown
- OOS persistence
- parameter-neighborhood stability
- no fatal concentration in one ticker/month/regime
- final untouched holdout pass


## On-demand calculation loop

Jev/research does not need a fully precomputed matrix of every indicator. It receives the registered feature catalog, asks for specific deterministic primitives/interactions, and the Feature Service computes/caches them at the requested `as_of` timestamp. Unknown features are rejected rather than invented.
