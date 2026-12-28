import pytest

from supplychainx.domain import CostConfig, PlanningInput, SolveStatus, Stock, Strategy, SupplierOffer
from supplychainx.optimization.model import solve

from ..factories import tiny_input

CFG = CostConfig()


def offer(**changes: int) -> SupplierOffer:
    fields = dict(unit_price_cents=1200, capacity_units=200, min_order_qty=10, lead_time_days=3)
    fields.update(changes)
    return SupplierOffer(supplier_id="SUP-2", product_id="P1", **fields)


def test_wait_loses_sixty_units() -> None:
    plan = solve(tiny_input(), Strategy.WAIT, CFG)
    assert (plan.lost_units, plan.meets_target, plan.spend_cents) == (60, False, 0)
    assert (plan.lost_sales_cents, plan.lost_margin_cents) == (90_000, 30_000)


def test_transfer_covers_shortage() -> None:
    plan = solve(tiny_input(), Strategy.TRANSFER, CFG)
    assert plan.meets_target and plan.lost_units == 0 and sum(t.qty for t in plan.transfers) == 60


def test_alternative_cannot_cover_the_day_before_its_lead_time() -> None:
    plan = solve(tiny_input(), Strategy.ALTERNATIVE, CFG)
    assert (plan.lost_units, plan.meets_target, sum(p.qty for p in plan.purchases)) == (10, False, 50)
    assert {p.arrival_day for p in plan.purchases} == {3}


def test_combined_prefers_the_cheaper_transfer() -> None:
    plan = solve(tiny_input(), Strategy.COMBINED, CFG)
    assert plan.purchases == [] and sum(t.qty for t in plan.transfers) == 60


@pytest.mark.parametrize(
    "inp,bought",
    [
        (tiny_input(offers=[offer(min_order_qty=80)]), 80),
        (tiny_input(offers=[offer(capacity_units=20)]), 20),
        (tiny_input(budget_cents=0), 0),
        (tiny_input(excluded_supplier_ids=["SUP-2"]), 0),
    ],
    ids=["minimum order", "capacity", "budget", "excluded"],
)
def test_purchase_limits(inp: PlanningInput, bought: int) -> None:
    plan = solve(inp, Strategy.ALTERNATIVE, CFG)
    assert sum(p.qty for p in plan.purchases) == bought


def test_donor_never_drops_below_safety_stock() -> None:
    inp = tiny_input(safety_stock=[Stock(product_id="P1", warehouse_id="WH-2", qty=60)])
    assert sum(t.qty for t in solve(inp, Strategy.TRANSFER, CFG).transfers) <= 40


def test_no_options_still_returns_figures() -> None:
    inp = tiny_input(offers=[], on_hand={"WH-1": 20, "WH-2": 20})
    for strategy in Strategy:
        plan = solve(inp, strategy, CFG)
        assert plan.status is SolveStatus.OPTIMAL and not plan.meets_target and plan.lost_units > 0


def test_same_input_same_plan() -> None:
    assert solve(tiny_input(), Strategy.COMBINED, CFG) == solve(tiny_input(), Strategy.COMBINED, CFG)


def test_the_minimum_order_applies_to_each_delivery() -> None:
    # Both warehouses run short; WH-2 needs far less than the minimum.
    inp = tiny_input(on_hand={"WH-1": 0, "WH-2": 0}, offers=[offer(min_order_qty=50)])
    plan = solve(inp, Strategy.ALTERNATIVE, CFG)
    assert {p.warehouse_id for p in plan.purchases} == {"WH-1", "WH-2"}
    assert all(p.qty >= 50 for p in plan.purchases)
