from supplychainx.domain import CostConfig, Purchase, Strategy
from supplychainx.optimization.check import check_plan
from supplychainx.optimization.model import solve

from ..factories import tiny_input


def codes(inp, plan) -> set[str]:
    return {v.code for v in check_plan(inp, plan)}


def test_solver_plans_pass() -> None:
    inp = tiny_input()
    for strategy in Strategy:
        assert check_plan(inp, solve(inp, strategy, CostConfig())) == []


def test_overdrawn_donor_is_caught() -> None:
    inp = tiny_input()
    plan = solve(inp, Strategy.TRANSFER, CostConfig())
    bad = plan.model_copy(update={"transfers": [plan.transfers[0].model_copy(update={"qty": 500})]})
    assert "donor_stock" in codes(inp, bad)


def test_bad_purchases_are_caught() -> None:
    inp = tiny_input(budget_cents=1000, excluded_supplier_ids=["SUP-2"])
    plan = solve(inp, Strategy.WAIT, CostConfig())
    early = Purchase(supplier_id="SUP-2", product_id="P1", warehouse_id="WH-1", qty=500, arrival_day=1)
    found = codes(inp, plan.model_copy(update={"purchases": [early]}))
    assert {"excluded_supplier", "supplier_capacity", "lead_time", "budget"} <= found


def test_false_claims_are_caught() -> None:
    inp = tiny_input()
    plan = solve(inp, Strategy.WAIT, CostConfig())
    claimed = plan.model_copy(update={"lost_units": 0, "meets_target": True})
    assert {"figures", "target"} <= codes(inp, claimed)


def test_a_delivery_below_the_minimum_order_is_caught() -> None:
    inp = tiny_input()  # the minimum order is 10
    plan = solve(inp, Strategy.WAIT, CostConfig())
    split = [Purchase(supplier_id="SUP-2", product_id="P1", warehouse_id=w, qty=6, arrival_day=3)
             for w in ("WH-1", "WH-2")]  # twelve in total, six in each delivery
    assert "min_order" in codes(inp, plan.model_copy(update={"purchases": split}))
