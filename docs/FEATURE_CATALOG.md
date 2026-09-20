# Feature catalog v0.5

The canonical taxonomy is `docs/DASHFUND_DATA_TAXONOMY.md`. This catalog defines how features enter the on-demand Feature Service.

All registered features must declare:

- `name`
- `family`
- `description`
- `formula_version`
- `required_sources`
- parameter schema
- timeframe/session scope where applicable
- point-in-time safety rule
- `available_at`
- null/stale policy
- source/provenance metadata

## Core families

1. `identity_reference`
2. `universe_membership`
3. `capital_structure`
4. `fundamentals`
5. `current_move`
6. `volume_participation`
7. `volatility`
8. `premarket_extended`
9. `vwap_anchors`
10. `historical_gapper_stats`
11. `historical_runner_stats`
12. `statistical_levels`
13. `overhead_resistance`
14. `technical_trend`
15. `technical_momentum`
16. `technical_volatility`
17. `technical_volume`
18. `technical_structure`
19. `technical_candles`
20. `catalyst_filings`
21. `jev_labels`
22. `market_regime`
23. `data_quality`

## Important rule

Selecting `runner_events` or `gapper_events` changes **sample membership**, not the feature vocabulary. Jev may request any registered feature that is legal at the requested `as_of` timestamp.

Examples:

- a Runner after 09:30 may request `official_rth_gap_pct`;
- a Gapper may request Float Rotation, PMH structure, dilution risk or Overhead Resistance;
- a premarket Runner may **not** request official RTH open/gap because those values do not yet exist.

## Parameterized technical features

Technical indicators should be registered as bounded parameterized calculators rather than thousands of precomputed columns. Example request:

```json
{
  "feature": "ema",
  "parameters": {"period": 20, "source": "close"},
  "timeframe": "1m",
  "session_scope": "extended",
  "as_of": "2026-09-20T08:17:00-04:00"
}
```

If a requested indicator is not registered, Jev must receive `unsupported_feature`; the system must not silently approximate it.
