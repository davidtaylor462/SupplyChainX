"""A shipment is one truck: an origin, a destination and a day. Each costs a fixed fee."""

import pytest
from evaluation.greedy import greedy_reorder

from supplychainx.domain import CostConfig, Plan, Purchase, SolveStatus, Strategy, Transfer
from supplychainx.optimization.check import check_plan
from supplychainx.optimization.model import solve
from supplychainx.simulation.simulator import SimConfig, simulate

from ..factories import tiny_input

FEE = 5000


def transfer(qty: int, day: int = 0) -> Transfer:
    return Transfer(product_id="P1", from_warehouse_id="WH-2", to_warehouse_id="WH-1", qty=qty,
                    dispatch_day=day, arrival_day=day + 1)


def purchase(qty: int, day: int = 3) -> Purchase:
    return Purchase(supplier_id="SUP-2", product_id="P1", warehouse_id="WH-1", qty=qty, arrival_day=day)


def extra_cost(**orders: list) -> int:
    """What the simulator charges for the fee alone."""
    plan = Plan(strategy=Strategy.COMBINED, status=SolveStatus.OPTIMAL, **orders)
    costs = [
        simulate(tiny_input(shipment_cost_cents=fee), plan, {}, SimConfig(runs=1)).cost_mean_cents
        for fee in (0, FEE)
    ]
    return costs[1] - costs[0]


@pytest.mark.parametrize(
    "orders,trucks",
    [
        ({"transfers": [transfer(10), transfer(10)]}, 1),
        ({"transfers": [transfer(10), transfer(10, day=1)]}, 2),
        ({"purchases": [purchase(10), purchase(10)]}, 1),
        ({"purchases": [purchase(10), purchase(10, day=4)]}, 2),
    ],
    ids=["same truck", "two days", "same delivery", "two deliveries"],
)
def test_the_fee_is_charged_once_per_truck(orders: dict[str, list], trucks: int) -> None:
    assert extra_cost(**orders) == FEE * trucks


@pytest.mark.parametrize("strategy,freight", [(Strategy.TRANSFER, 50), (Strategy.ALTERNATIVE, 1300)])
def test_the_optimizer_fills_one_truck_and_counts_its_fee(strategy: Strategy, freight: int) -> None:
    inp = tiny_input(shipment_cost_cents=FEE)
    plan = solve(inp, strategy, CostConfig())
    orders = [*plan.transfers, *plan.purchases]
    assert len(orders) == 1
    assert plan.spend_cents == orders[0].qty * freight + FEE


def test_the_budget_has_to_cover_the_fee() -> None:
    inp = tiny_input(shipment_cost_cents=FEE, budget_cents=3000)
    plan = Plan(strategy=Strategy.TRANSFER, status=SolveStatus.OPTIMAL, transfers=[transfer(60)])
    assert "budget" in {v.code for v in check_plan(inp, plan)}
    assert solve(inp, Strategy.TRANSFER, CostConfig()).transfers == []


def test_the_greedy_baseline_pays_the_fee_too() -> None:
    free = greedy_reorder(tiny_input(shipment_cost_cents=0))
    paid = greedy_reorder(tiny_input(shipment_cost_cents=FEE))
    assert paid.spend_cents == free.spend_cents + FEE


def test_a_plan_cut_off_by_the_time_limit_does_not_claim_to_be_near_best() -> None:
    inp = tiny_input(on_hand={"WH-1": 0, "WH-2": 0}, offers=[])
    cut_off = solve(inp, Strategy.COMBINED, CostConfig(time_limit_s=1e-9))
    assert cut_off.status is SolveStatus.FEASIBLE
    assert not any("best bound" in a for a in cut_off.assumptions)
    finished = solve(tiny_input(), Strategy.WAIT, CostConfig())
    assert any("best bound" in a for a in finished.assumptions)
    assert any("$50.00" in a for a in finished.assumptions)
