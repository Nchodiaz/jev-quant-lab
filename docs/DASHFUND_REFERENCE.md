# DashFund compatibility reference

Source basis: `Manual_DashFund_Pro_FINAL_1_0(4).pdf` and `DashFund_Pro_FINAL_1_0(4).txt` supplied by the user.

The app should initially reproduce the useful deterministic concepts from DashFund as registered feature primitives, while preserving point-in-time semantics.

## Formulas to preserve

- Market Cap = current/as-of price × Shares Outstanding known at the same time.
- ADR % = mean of `(High_D - Low_D) / Close_D × 100` over completed daily sessions.
- RVol = cumulative volume today / mean volume of completed full sessions. Note: this is not normalized by time of day.
- Float Rotation = cumulative volume today / Float.
- Runway months = Cash / `|FCF_TTM|` × 12 when FCF TTM < 0.
- PMH % = `(PremarketHigh - PrevClose_RTH) / PrevClose_RTH × 100`.
- PMH→Open % = `(Open_RTH - PremarketHigh) / PremarketHigh × 100`.
- Open→HOD % = `(High_RTH - Open_RTH) / Open_RTH × 100`.
- HOD→Close % = `(Close_RTH - High_RTH) / High_RTH × 100`.
- Open→Close % = `(Close_RTH - Open_RTH) / Open_RTH × 100`.

## Important differences for this project

DashFund's historical sample is based on completed RTH gap sessions. Jev Quant Lab instead uses event-driven **runner eligibility**, because premarket strategies must be discoverable without knowing the 09:30 open.

Therefore final PMH, final HOD, final daily volume and official RTH gap may be useful as targets or post-event descriptors, but cannot leak into a strategy before they are actually known.
