
import pytest

from supplychainx.data.generate import DEMO
from supplychainx.db.repository import load_planning_input
from supplychainx.domain import CostConfig, Strategy
from supplychainx.optimization.check import check_plan
from supplychainx.optimization.model import solve
from tests.factories import tiny_input


@pytest.mark.parametrize("days", [15, 30, 180])
def test_long_delays_still_give_every_strategy_figures(seeded, forecast_model, days: int) -> None:
    costs = CostConfig(time_limit_s=3.0)
    inp = load_planning_input(
        seeded, DEMO.model_copy(update={"delay_days": days}), forecast_model, costs=costs)
    plans = {s: solve(inp, s, costs) for s in Strategy}
    for plan in plans.values():
        assert plan.solved, plan.strategy
        assert check_plan(inp, plan) == []
        assert plan.lost_units <= plans[Strategy.WAIT].lost_units


def test_a_solver_that_finds_nothing_falls_back_to_moving_nothing() -> None:
    inp = tiny_input(on_hand={"WH-1": 0, "WH-2": 0}, offers=[])
    plan = solve(inp, Strategy.COMBINED, CostConfig(time_limit_s=1e-9))
    assert plan.solved and not plan.meets_target and check_plan(inp, plan) == []
