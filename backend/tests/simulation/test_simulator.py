import pytest

from supplychainx.domain import BookedLine, CostConfig, DemandSeries, Strategy
from supplychainx.optimization.model import solve
from supplychainx.simulation.simulator import SimConfig, risk_band, simulate

from ..factories import tiny_input


def noisy(std: float = 3.0):
    return tiny_input(demand=[
        DemandSeries(product_id="P1", warehouse_id=w, mean=[m] * 10, error_std=std)
        for w, m in (("WH-1", 10.0), ("WH-2", 2.0))
    ])


@pytest.mark.parametrize("strategy", list(Strategy))
def test_without_noise_matches_the_optimizer(strategy: Strategy) -> None:
    inp = tiny_input()
    plan = solve(inp, strategy, CostConfig())
    result = simulate(inp, plan, {}, SimConfig(runs=3))
    assert result.lost_units_mean == plan.lost_units
    assert result.cost_p50_cents == plan.total_cost_cents == result.cost_p90_cents


def test_wait_is_certain_to_run_out() -> None:
    inp = tiny_input()
    booked = [BookedLine(order_line_id="L3", product_id="P1", warehouse_id="WH-1", day=3, qty=1)]
    plan = solve(inp, Strategy.WAIT, CostConfig())
    result = simulate(inp.model_copy(update={"booked": booked}), plan, {}, SimConfig(runs=4))
    assert (result.lost_units_mean, result.stockout_probability, result.risk) == (60, 1.0, "high")
    assert result.order_lines_affected_mean == 1


def test_supplier_slips_make_things_worse() -> None:
    inp = tiny_input()
    plan = solve(inp, Strategy.ALTERNATIVE, CostConfig())
    result = simulate(inp, plan, {"SUP-2": [2]}, SimConfig(runs=3))
    assert result.lost_units_mean > plan.lost_units and result.delay_days_mean > 0


def test_reproducible_and_strategies_share_the_same_draws() -> None:
    inp = noisy()
    plan = solve(inp, Strategy.WAIT, CostConfig())
    cfg = SimConfig(runs=50)
    first = simulate(inp, plan, {"SUP-1": [0, 4]}, cfg)
    assert simulate(inp, plan, {"SUP-1": [0, 4]}, cfg) == first
    relabelled = plan.model_copy(update={"strategy": Strategy.TRANSFER})
    other = simulate(inp, relabelled, {"SUP-1": [0, 4]}, cfg)
    assert other.model_dump(exclude={"strategy"}) == first.model_dump(exclude={"strategy"})


def test_product_with_zero_demand_has_full_service() -> None:
    inp = tiny_input(demand=[DemandSeries(product_id="P1", warehouse_id="WH-1", mean=[0.0] * 10,
                                          error_std=0)])
    plan = solve(inp, Strategy.WAIT, CostConfig())
    assert simulate(inp, plan, {}, SimConfig(runs=2)).service_by_product == {"P1": 1.0}


@pytest.mark.parametrize(
    "probability,band", [(0.049, "low"), (0.05, "medium"), (0.25, "medium"), (0.251, "high")]
)
def test_risk_bands(probability: float, band: str) -> None:
    assert risk_band(probability) == band
