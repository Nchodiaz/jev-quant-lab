import numpy as np


def profit_factor(pnls: list[float]) -> float:
    wins = sum(x for x in pnls if x > 0)
    losses = -sum(x for x in pnls if x < 0)
    return float("inf") if losses == 0 and wins > 0 else (wins / losses if losses else 0.0)


def expectancy(pnls: list[float]) -> float:
    return float(np.mean(pnls)) if pnls else 0.0


def max_drawdown(equity: list[float]) -> float:
    if not equity:
        return 0.0
    arr = np.asarray(equity, dtype=float)
    peak = np.maximum.accumulate(arr)
    return float(np.max(peak - arr))
