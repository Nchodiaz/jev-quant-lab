# DashFund Pro data taxonomy for Jev Quant Lab

DashFund Pro is not treated as "PMH only". Its entire analytical vocabulary becomes a **classified feature/metric catalog**. The original Pine implementation is a reference definition; production calculations may be improved (for example exact M1/tick VWAP rather than a 30m approximation) but must retain formula version and provenance.

The important distinction is:

- **features/context**: can be known at the requested `as_of` timestamp;
- **cohort statistics**: summaries built only from permitted historical/discovery cases;
- **targets/outcomes**: may use future information and are never exposed as entry features;
- **derived display levels**: deterministic projections built from statistics;
- **quality/provenance**: tells Jev whether a number should be trusted.

## 1. Identity and static/reference context

- ticker / identity lineage (CIK/FIGI when possible)
- exchange
- security type
- sector
- industry / SIC
- country
- IPO/listing age
- split/reverse-split history
- earnings timestamp / days-to-earnings when available PIT

## 2. Capital structure and fundamentals

DashFund-compatible fields:

- Market Cap
- Shares Outstanding
- Float
- Float / OS
- Non-Float = 100% - Float/OS
- Insider Ownership (only from a trustworthy PIT source; never infer Non-Float = insiders)
- Cash & equivalents
- Free Cash Flow TTM
- Runway proxy = Cash / |FCF TTM| * 12 when FCF < 0

Extended research fields may include debt, revenue, current assets/liabilities, financing cash flow and share-count change.

Every field stores `value`, `source`, `source_period`, `published_at`, `available_at`, and a stale/conflict flag where applicable.

## 3. Current price / movement state

- previous completed RTH close / gap-fill reference
- current price
- move-now from previous RTH close (DashFund `Gap Now*` semantics)
- official RTH open, once known
- official RTH gap, once known
- running HOD / LOD known-so-far
- session peak move known-so-far
- distance from session peak
- session phase
- minutes since Runner eligibility

## 4. Volatility and participation

DashFund-compatible:

- ADR(N), default 14 completed days
- RVol(N), default 90 completed sessions
- Volume Today (PH + MH + AH accumulated so far)
- Float Rotation = accumulated volume / Float
- Max Vol Hist
- `is_new_volume_ATH`

Additional on-demand primitives:

- OS Rotation
- cumulative dollar volume
- transaction count and transaction rate when available
- volume by phase
- volume MA/median/z-score
- volume acceleration
- same-clock-time RVOL
- realized volatility / true range / ATR

## 5. Premarket / extended-hours structure

Point-in-time:

- PM open
- PMH/PML known-so-far
- PM range
- PMH/PML timestamp known-so-far
- distance to PMH/PML
- PM volume and dollar volume
- PM volume / Float and / OS
- PMH phase bucket

Completed-session/cohort outcomes when permitted:

- final PMH % from previous close
- PMH→Open %
- which session printed the final all-session HOD: PH / MH / AH

## 6. Historical Gapper statistics — DashFund family

For a selected historical **Gapper cohort**, retain N and sample coverage, then compute:

- Gap count
- Avg Gap
- Median Gap
- Avg PMH
- Median PMH
- PMH Samples / total cases
- Avg PMH→Open
- Median PMH→Open
- Avg Open→HOD
- Median Open→HOD
- Avg HOD→Close
- Avg Open→Close
- Red Close count + %
- Close < Prev Close count + %
- Gap Fill count + %
- HOD in PH count + %
- HOD in MH count + %
- HOD in AH count + %

These are cohort statistics, not magical constants. Mean, median, N, coverage and later percentiles/distributions should all be stored.

## 7. Historical Runner statistics — analogous family

Runner research needs an equivalent family anchored to `eligibility_ts`, not 09:30:

- Runner count
- Avg/Median move at eligibility
- Avg/Median eligibility→future HOD
- Avg/Median eligibility→close
- Avg/Median post-eligibility MFE/MAE by horizon
- Avg/Median peak extension after eligibility
- Avg/Median peak→close/fade
- probability of making a new high after eligibility
- probability of losing previous close / VWAP / eligibility price
- time-to-HOD / time-to-LOD distributions
- final HOD phase PH/MH/AH
- close red / close below previous close

This gives Jev a comparable statistical vocabulary whether the user chooses Gapper or Runner.

## 8. Statistical levels / projections

DashFund-derived display features:

- Prev Close / Gap Fill level
- Open Today
- Avg / Median Gap price levels
- Avg / Median PMH price levels
- Avg / Median Open→HOD levels
- Avg Open→Close level
- synthetic close via Avg Open→HOD then Avg HOD→Close

The synthetic close must stay explicitly labelled `synthetic`, because composing means is not equal to the direct expected close.

## 9. Overhead Resistance family

Preserve the complete idea, not only a line:

For completed historical sessions, store total PH+MH+AH volume plus RTH open, RTH close and RTH VWAP. Rank the highest-volume historical sessions. A candidate is active while its historical volume remains above today's accumulated volume.

Per candidate expose:

- historical date
- historical total volume
- RTH open
- RTH close
- RTH VWAP
- current accumulated volume
- active/inactive flag
- distance from current price to overhead VWAP
- historical volume / current-volume ratio

The Pine version uses a 30m VWAP approximation; Jev Quant Lab should support `dashfund_30m_approx` for parity and a higher-quality `m1_or_tick_vwap` formula as a separately versioned feature.

## 10. General technical-indicator grammar

Do not precompute every permutation. Register parameterized families that Jev may request on demand:

### Trend
- SMA / EMA / WMA
- MA slope
- price distance to MA
- moving-average cross

### Momentum
- backward return / ROC
- RSI
- MACD
- stochastic if later justified

### Volatility / bands
- ATR / true range
- realized volatility
- Bollinger Bands
- Keltner-style channels
- range expansion/contraction

### Volume
- volume SMA/median
- RVOL variants
- volume z-score
- volume acceleration
- dollar volume
- Float / OS rotation

### Anchors / structure
- VWAP and VWAP slope
- previous close
- RTH open
- PMH/PML
- HOD/LOD known-so-far
- opening-range high/low
- highest/lowest over N bars
- breakout/reclaim/reject/cross events

### Candle / sequence
- body %, upper/lower wick %
- close location value
- consecutive green/red bars
- N-bar range and compression

A request must declare `indicator`, `parameters`, `timeframe`, `session_scope`, `as_of`, and `formula_version`.

## 11. Catalyst, filing and dilution context

Deterministic source metadata:

- news count / news timestamps
- 8-K, 10-Q, 10-K, S-1, F-1, 424B/prospectus family and other filing types
- days since filing/offering/reverse split

Jev-bounded classifications can include:

- catalyst type
- catalyst strength
- catalyst novelty
- catalyst specificity
- promotionality
- dilution risk
- financing pressure
- fundamental quality
- squeeze context

Always persist the exact source set and model/prompt version that produced a Jev label.

## 12. Market regime and cross-sectional context

- SPY / QQQ / IWM return and volatility known-so-far
- number of Runners qualified so far today
- number of Gappers known at/after open
- median move and volume of the currently known universe
- day-of-week / calendar context

Never use end-of-day cross-sectional totals at an earlier timestamp.

## 13. Data quality / lineage

Every important result should be auditable with:

- source provider and dataset
- source timestamp / published timestamp
- `available_at_utc`
- formula version
- raw-input hash / cache key
- split-adjustment policy
- session/timezone policy
- stale flag
- missing-data flag
- source-conflict flag
- M1 vs tick resolution

Jev should see data-quality metadata whenever confidence in a feature materially affects research decisions.
