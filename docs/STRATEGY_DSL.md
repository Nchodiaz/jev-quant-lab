# Strategy DSL

## Why a DSL

The research model should not generate arbitrary trading code. It chooses from a vocabulary whose semantics the backtester understands. This makes experiments reproducible, searchable and resistant to accidental leakage.

## Grammar

### Universe
Reference to a versioned `UniverseSpec`.

### Side
- long
- short

### Entry filters
Boolean conditions over registered point-in-time features.

Operators:
- gt / gte / lt / lte / eq / ne
- between
- in

### Trigger families
- cross_above / cross_below
- close_above / close_below
- reclaim / reject
- breakout / breakdown

### Price semantics
- signal_close
- next_bar_open

No implicit fill assumptions.

### Stops
- percent
- ATR
- structure
- fixed cents

### Targets
- percent
- R multiple
- structure
- fixed cents

### Execution
Explicit slippage, commission, locate cost, sizing cap and same-bar ambiguity policy.

### Validation
Every strategy contains discovery, validation and holdout boundaries.

## Research templates to register next

1. Premarket-high breakout
2. Premarket-high failed breakout / fade
3. VWAP reclaim
4. VWAP rejection
5. Opening-range breakout/breakdown
6. Frontside momentum continuation
7. Parabolic extension mean reversion
8. HOD rejection
9. LOD reclaim
10. Late-day squeeze / power-hour continuation

Each template should expose a small set of meaningful parameters with coarse grids, then require neighborhood/plateau stability instead of optimizing to a single exact value.
