from pathlib import Path

import pytest
import yaml

from jev_quant_lab.domain.strategy_dsl import StrategySpec
from jev_quant_lab.domain.universe import (
    GapperFilters,
    GapperPolicy,
    RunnerFilters,
    RunnerPolicy,
    UniverseSpec,
)


def test_example_runner_universe_valid():
    raw = yaml.safe_load(Path("configs/universe.runner.example.yaml").read_text())
    spec = UniverseSpec.model_validate(raw)
    assert spec.kind == "runner_events"
    assert isinstance(spec.filters, RunnerFilters)
    assert isinstance(spec.policy, RunnerPolicy)
    assert spec.filters.min_move_from_prev_close_pct == 20
    assert spec.filters.min_price == 0.30
    assert spec.filters.max_price == 20.0
    assert spec.filters.min_cumulative_volume == 1_000_000
    assert spec.filters.cumulative_volume_operator == "gt"
    assert spec.filters.max_market_cap == 200_000_000
    assert spec.filters.market_cap_upper_operator == "lt"
    assert spec.metadata_policy.allow_missing_market_cap is False
    assert spec.filters.scan_start_et.hour == 4
    assert spec.policy.membership == "first_qualification_sticky"
    assert spec.policy.strategy_may_trade_before_eligibility is False


def test_example_gapper_universe_valid():
    raw = yaml.safe_load(Path("configs/universe.gapper.example.yaml").read_text())
    spec = UniverseSpec.model_validate(raw)
    assert spec.kind == "gapper_events"
    assert isinstance(spec.filters, GapperFilters)
    assert isinstance(spec.policy, GapperPolicy)
    assert spec.filters.min_rth_open_gap_pct == 20
    assert spec.filters.min_preopen_cumulative_volume == 1_000_000
    assert spec.filters.min_price == 0.30
    assert spec.filters.max_price == 20.0
    assert spec.filters.max_market_cap == 200_000_000
    assert spec.policy.membership == "rth_open_sticky"


def test_universe_cannot_allow_pre_eligibility_trading():
    raw = yaml.safe_load(Path("configs/universe.runner.example.yaml").read_text())
    raw["policy"]["strategy_may_trade_before_eligibility"] = True
    with pytest.raises(ValueError):
        UniverseSpec.model_validate(raw)


def test_mode_mismatch_is_rejected():
    raw = yaml.safe_load(Path("configs/universe.gapper.example.yaml").read_text())
    raw["kind"] = "runner_events"
    with pytest.raises(ValueError):
        UniverseSpec.model_validate(raw)


def test_example_strategy_valid():
    raw = yaml.safe_load(Path("configs/strategy.example.yaml").read_text())
    assert StrategySpec.model_validate(raw).name.startswith("pmh_breakout")
