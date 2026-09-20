# Dataset specification

## Design rule: point-in-time first

Every row/feature must answer: **when could a trader have known this value?**

Store timestamps in UTC; derive Eastern Time session columns explicitly.

## Raw / Bronze

### minute_bars
- ticker
- window_start_utc
- window_end_utc
- open, high, low, close
- volume
- transactions
- source_file
- source_version

### day_bars
- ticker
- trade_date
- open, high, low, close, volume

Use previous completed regular-session close as the runner reference unless the universe version explicitly declares another reference.

### ticker_reference_snapshots
- ticker
- as_of_date
- active
- security_type
- primary_exchange
- cik
- composite_figi
- share_class_figi
- market_cap
- share_class_shares_outstanding
- weighted_shares_outstanding
- list_date
- sic_code

### corporate_actions
- identity_id
- action_type
- ex_date / effective_date
- split_factor
- old_ticker / new_ticker

### news
- ticker
- published_utc
- article_id
- title
- description/summary if licensed
- publisher
- source_url
- source_sentiment

### filings / fundamentals
Persist source publication/filing timestamp separately from fiscal period dates.

## Silver

### universe_events
Primary key: `(identity_id, trade_date, eligibility_ts_utc)`

Columns:
- ticker
- prev_regular_close
- qualification_price
- move_from_prev_close_pct_at_eligibility
- session_peak_move_pct_so_far
- cumulative_volume_at_eligibility
- first_move_threshold_ts_utc
- first_volume_threshold_ts_utc
- market_cap_asof
- shares_outstanding_asof
- float_asof (when available from an approved source)
- exchange/type/country/sector/industry
- qualification_price_field
- data_resolution
- data_quality_flags

The event timestamp is the first instant at which **all universe filters are known to be satisfied**.

### minute_feature_panel
Key: `(universe_event_id, minute_ts)`

The panel may retain pre-eligibility bars for context construction, but every row must include:

- `is_tradable_now = minute_ts >= eligibility_ts`
- `minutes_since_eligibility`

The backtester must reject any strategy signal where `is_tradable_now = false`.

Feature families:
1. Runner move/extension from previous close
2. Volume/RVOL/rotation
3. Premarket structure (PMH/PML/range/time of extrema known-so-far)
4. VWAP and distance features
5. Intraday HOD/LOD known-so-far
6. Returns/volatility over multiple horizons
7. Relative volume acceleration/deceleration
8. Candle anatomy
9. Time-of-day / day-of-week
10. Market regime (SPY/QQQ/IWM or registered benchmark)
11. Fundamental point-in-time variables
12. Catalyst/dilution Jev labels

Never store final HOD/LOD as an input feature at an earlier timestamp. They may be targets.

### RTH gap feature
`official_open_gap_pct` is optional and only available once the regular-session opening price is known. It is not allowed in a premarket strategy or premarket universe filter.

## Gold

### event_matrix
One row per runner eligibility event with static/as-of features.

### target_matrix
Targets are future outcomes measured **after the relevant signal/anchor timestamp**, e.g.:
- forward returns
- HOD/LOD phase bucket
- PMH break after eligibility
- VWAP reclaim/fail
- max favorable/adverse excursion at 5/15/30/60 minutes
- threshold-before-threshold labels
- close / next-phase returns

### jev_labels
- event_id
- question_schema_version
- source_state_hash
- decision
- probability distribution
- confidence
- evaluated_at
- model/version when exposed by provider

### experiment_registry
- experiment_id
- parent_ids
- code commit
- dataset version/hash
- universe version
- DSL strategy
- metrics by partition
- rejection/promotion reason

## Massive-specific source handling

Massive flat-file stock data should be retained raw before transformation. Corporate actions/splits must be handled explicitly before using long historical comparisons.
