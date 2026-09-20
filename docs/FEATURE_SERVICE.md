# On-demand Feature Service

## Why this exists

Do **not** precompute every possible technical indicator or parameter combination. Store reliable point-in-time source data, expose a bounded library of deterministic feature functions, and compute/cache a feature only when the UI, research engine, backtester or Jev requests it.

Jev is therefore a **research router**, not the calculator.

```text
Massive / filings / news
          ↓
      Raw PIT data
          ↓
     FeatureService ←──────── Jev / Research Engine
          ↓                         ↑
 deterministic formula             │ asks what to test
          ↓                         │
       cache ───────────────→ statistics/backtest
```

## Contract

A request contains:

- `feature`
- `ticker`
- `as_of_utc`
- parameters such as period/lookback
- optional `universe_event_id`
- caller identity

A result must contain:

- value
- exact `available_at_utc`
- `formula_version`
- hash of source state
- quality flags
- cache status

A result is invalid if `available_at_utc > as_of_utc`.

## Initial registered primitives

- move from previous regular close
- cumulative volume since 04:00 ET
- ADR
- RVol vs completed full-session baseline
- float rotation
- OS rotation
- point-in-time market cap
- session VWAP approximation
- PMH/PML known-so-far
- distance to PMH
- backward return over configurable minutes
- volume acceleration

The library should grow only when a new primitive can be precisely defined and tested point-in-time.

## Jev qualitative labels

Textual/fundamental interpretation remains a separate bounded workflow. Jev may label catalyst materiality/novelty, dilution risk, financing pressure, promotionality, etc. Each label must retain the exact source documents and publication timestamps that were available at the simulated time.

## Cache policy

Cache key must include at least:

`feature + ticker + as_of + params + formula_version + event_id`

Changing a formula version invalidates the old cache logically without destroying historical reproducibility.

## Forbidden behavior

- Jev running arbitrary Python or SQL.
- Jev inventing an unregistered feature name and receiving a fabricated value.
- A feature provider returning rows published after `as_of`.
- Final HOD/LOD, final daily volume, final PMH, or later filings leaking into earlier snapshots.
- Internet lookups during a historical simulation unless the source is versioned and timestamp-filtered by the backend.
