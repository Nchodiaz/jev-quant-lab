from datetime import UTC, datetime

import pytest

from jev_quant_lab.backtest.engine import (
    assert_signal_after_eligibility,
    resolve_same_bar_long,
)


def test_same_bar_worst_case():
    result = resolve_same_bar_long(10, 9, 12, low=8.5, high=12.5, policy="worst_case")
    assert result.exit == 9
    assert result.reason == "stop_same_bar"


def test_signal_cannot_precede_runner_eligibility():
    eligible = datetime(2025, 1, 2, 11, 41, tzinfo=UTC)
    signal = datetime(2025, 1, 2, 11, 40, tzinfo=UTC)
    with pytest.raises(PermissionError):
        assert_signal_after_eligibility(signal, eligible)


def test_signal_at_eligibility_is_allowed():
    eligible = datetime(2025, 1, 2, 11, 41, tzinfo=UTC)
    assert_signal_after_eligibility(eligible, eligible)
