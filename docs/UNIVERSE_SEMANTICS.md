# Universe semantics — selectable Runner vs Gapper

The application must let the user choose **Runner** or **Gapper** as the research universe. These are different experiments and must never be mixed implicitly.

## Shared default filters

Both presets start with the same Small-Cap shell unless the user changes it:

- U.S. common stocks / ADRs
- price between **$0.30 and $20.00** at the qualification timestamp
- point-in-time market cap **< $200M**
- missing market cap does not qualify by default
- Massive/raw data must be corporate-action aware

## Mode A — Runner universe

A Runner is discovered through time. For each `(identity_id, trade_date)`, scan sequentially from 04:00 ET to 20:00 ET.

Default qualification requires all of these to be known simultaneously:

- current/observed price has already reached at least **+20%** versus the previous completed RTH close;
- cumulative volume since 04:00 ET is **> 1,000,000 shares**;
- price is within $0.30–$20;
- PIT market cap is < $200M.

The first timestamp satisfying all conditions is `eligibility_ts`.

Default membership is `first_qualification_sticky`: once qualified, the stock remains in that day's universe even if it later falls below +20%. This lets the research engine study continuation, exhaustion, fade and backside behavior without hindsight.

With M1 data, a bar high and final bar volume are considered known only at the end of that completed bar. Tick data may later produce exact event timestamps.

Audit fields include `first_move_threshold_ts_utc` and `first_volume_threshold_ts_utc`.

## Mode B — Gapper universe

A Gapper is defined from the **official RTH open** versus the previous completed RTH close:

`gap_pct = 100 * (RTH_open / previous_RTH_close - 1)`

Default positive-gapper qualification:

- official RTH opening gap >= +20%;
- cumulative volume known **before the RTH open** > 1,000,000 shares;
- RTH opening price in $0.30–$20;
- PIT market cap at the opening timestamp < $200M.

The universe becomes knowable at the RTH open, not during premarket. A Gapper universe can therefore be used to study post-open behavior, but must never be used to justify a premarket trade.

For historical M1 backtests, membership can be tagged to the RTH open semantically, but the first simulated signal/entry must obey `next_executable_timestamp`; do not exploit the completed 09:30 bar's high/low/close to pretend a decision existed at 09:30:00.

## Gap is still available inside Runner research

Choosing Runner does **not** discard gap information. After 09:30, official gap, Open→HOD, HOD→Close and every other gap-derived metric can be requested as features/context. Likewise, a Gapper event can use premarket structure, float rotation, fundamentals, technical indicators, etc.

Universe mode defines **how cases enter the sample**, not which later features Jev may inspect.

## Point-in-time rule

For every feature and filter:

`source_available_at <= as_of`

If a value was published later, finalized later, or depends on a future bar/session, it is not available to the strategy at that timestamp.

## Universe versioning

Changing mode or any selection rule creates a new universe version. At minimum version:

- runner vs gapper;
- date range;
- price range;
- market-cap policy;
- movement/gap threshold;
- volume threshold and measurement cutoff;
- scan/session window;
- security type/exchange policy;
- source resolution;
- corporate-action handling;
- missing-data policy.
