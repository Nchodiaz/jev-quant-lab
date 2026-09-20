# Architecture

## Goal

A localhost research factory where the user chooses a tradable small-cap **runner definition** and the system builds a point-in-time dataset, discovers candidate edges, expresses them through a constrained strategy language, and subjects them to deterministic validation.

## Components

### 1. Event-driven Runner Universe Builder
The universe is not a 09:30 snapshot and not a hindsight symbol list. It is discovered sequentially through the session.

Primary key:

`(identity_id, trade_date, eligibility_ts_utc)`

Example: a +20% runner with >=1M cumulative volume becomes eligible the first time both conditions are known to be true. If that happens at 06:41 ET, research/trading may begin from 06:41 onward. Nothing may use the future fact that the ticker later qualifies.

With 1-minute data, qualification based on a minute high is only known at that completed bar's end. Tick data can later provide exact crossing timestamps.

### 2. Data Lake
- Raw: source files/responses untouched.
- Bronze: normalized types/timestamps/source IDs.
- Silver: point-in-time joins, adjusted identities, runner eligibility events, derived deterministic features.
- Gold: event matrix, minute feature panel, targets, Jev labels, experiment-ready datasets.

### 3. Feature Registry + On-demand Feature Service
No anonymous columns. Each registered feature declares formula version, parameters, required source inputs and point-in-time semantics. Features are computed **on demand** and cached; the system does not materialize every indicator/period combination in advance. Jev may request a registered feature, but deterministic code owns the calculation and availability checks. See `docs/FEATURE_SERVICE.md`.

### 4. Jev Research Layer
Jev receives compact research state and answers independent bounded questions:
- Choice: which registered feature family/template to explore.
- Noul: whether an interaction merits compute.
- Score: catalyst/dilution/context levels when deterministic code is too brittle.

Jev does not calculate statistics, fabricate columns or read the final holdout.

### 5. Strategy DSL
All candidates are serialized as YAML/JSON. A strategy consists of universe, side, signal window, filters, trigger, exits, execution assumptions and validation plan.

Hard rule: `signal_ts >= universe_event.eligibility_ts`.

### 6. Quant Engine
Expands bounded parameter grids, backtests candidates, records experiment lineage and rejects strategies that fail minimum sample, costs or OOS checks.

### 7. Strategy Library
Only validated strategies are promoted. Store definition, data version, metrics, parameter plateau, OOS history and correlations.
