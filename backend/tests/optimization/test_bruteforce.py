"""The solver must match exhaustive search on an instance small enough to enumerate."""

from itertools import product

from supplychainx.domain import CostConfig, DemandSeries, OpenPOLine, Strategy, SupplierOffer
from supplychainx.optimization.model import solve

from ..factories import tiny_input

DEMAND = {"WH-1": [3, 3, 3, 3], "WH-2": [1, 1, 1, 1]}


def cost(buy: int, moves: tuple[int, int, int]) -> tuple[int, int] | None:
    """(units lost, cost) or None if the actions are impossible."""
    stock = {"WH-1": 2, "WH-2": 8}
    lost = holding = 0
    for day in range(4):
        if day == 2:
            stock["WH-1"] += buy
        if day >= 1:
            stock["WH-1"] += moves[day - 1]
        short_here = {}
        for w in stock:
            sold = min(stock[w], DEMAND[w][day])
            stock[w] -= sold
            short_here[w] = DEMAND[w][day] - sold
        lost += sum(short_here.values())
        sent = moves[day] if day < 3 else 0
        if sent and (sent > stock["WH-2"] or short_here["WH-2"]):
            return None
        stock["WH-2"] -= sent
        holding += sum(stock.values())
    trucks = (buy > 0) + sum(q > 0 for q in moves)
    spend = buy * (1200 + 100) + sum(moves) * 50 + trucks * 5000
    return lost, spend + holding + lost * 1500 - sum(stock.values()) * 1000


def test_matches_exhaustive_search() -> None:
    inp = tiny_input(
        horizon_days=4,
        offers=[SupplierOffer(supplier_id="SUP-2", product_id="P1", unit_price_cents=1200,
                              capacity_units=6, min_order_qty=2, lead_time_days=2)],
        on_hand={"WH-1": 2, "WH-2": 8},
        open_pos=[OpenPOLine(po_id="PO-1", supplier_id="SUP-1", product_id="P1", warehouse_id="WH-1",
                             qty=100, due_day=9)],
        demand=[DemandSeries(product_id="P1", warehouse_id=w, mean=[float(x) for x in d], error_std=0)
                for w, d in DEMAND.items()],
    )
    options = [
        result
        for buy in [0, *range(2, 7)]
        for moves in product(range(9), repeat=3)
        if (result := cost(buy, moves)) is not None
    ]
    allowed = int(0.05 * 16)
    meeting = [c for lost, c in options if lost <= allowed]
    fewest = min(lost for lost, _ in options)
    best = min(meeting) if meeting else min(c for lost, c in options if lost == fewest)
    plan = solve(inp, Strategy.COMBINED, CostConfig())
    assert plan.objective_cents == best
