from datetime import date

import numpy as np
import pandas as pd


def demo_events(n: int = 500, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    runner_move = rng.gamma(2.2, 28, n) + 20
    rotation = rng.lognormal(0.1, 0.8, n)
    market_cap = rng.lognormal(np.log(45_000_000), 0.9, n)
    catalyst = rng.beta(2.2, 1.8, n)
    dilution = rng.beta(1.6, 2.3, n)
    eligibility_minute = rng.integers(0, 330, n)  # 04:00 through ~09:30 ET demo range
    continuation = (
        0.40
        + 0.16 * (rotation > 1.2)
        + 0.12 * (catalyst > 0.65)
        - 0.12 * (dilution > 0.65)
    )
    continuation = np.clip(continuation, 0.05, 0.90)
    win = rng.random(n) < continuation
    return pd.DataFrame(
        {
            "ticker": [f"D{i:04d}" for i in range(n)],
            "trade_date": pd.date_range(date(2025, 1, 2), periods=n, freq="D"),
            "runner_move_pct_at_eligibility": runner_move,
            "eligibility_minute_from_0400": eligibility_minute,
            "pm_volume_rotation": rotation,
            "market_cap": market_cap,
            "jev_catalyst_strength": catalyst,
            "jev_dilution_risk": dilution,
            "target_frontside_continuation": win.astype(int),
        }
    )
