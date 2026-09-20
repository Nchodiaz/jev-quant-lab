# Target catalog v0.1

Targets are labels, never input features before their outcome window closes.

## Continuous future targets
From an anchor timestamp/price:
- forward_return_1m / 2m / 5m / 10m / 15m / 30m / 60m
- MFE and MAE at 5/15/30/60m
- close_return
- return_to_final_HOD / final_LOD (research label only)

## Structural outcomes
- breaks_PMH_before_X
- breaks_PML_before_X
- reclaims_VWAP_before_X
- rejects_VWAP_before_X
- makes_new_HOD_after_X
- makes_new_LOD_after_X
- fills_gap_before_X
- closes_above/below VWAP/open/prev_close

## Timing targets
- final_HOD_time
- final_LOD_time
- HOD_phase
- LOD_phase
- minutes_to_PMH_break
- minutes_to_VWAP_reclaim

## Threshold-before-threshold
Generic label:

`upper_threshold reached before lower_threshold within horizon`

Thresholds may be percentages, ATR units or registered structures. This allows the same engine to evaluate directional edges without embedding one fixed trading style.

## Strategy-level targets
Once a strategy is defined, the backtester produces:
- trade P&L / R
- win/loss/breakeven
- MFE/MAE while in trade
- holding time
- entry/exit reason
- gross/net expectancy
- slippage and fee contribution

## Leakage rule
A target may be transformed into a feature only for observations whose timestamp is strictly after the target outcome became known, and must then receive a new semantic name.
