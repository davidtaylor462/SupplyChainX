"""Small situations, each with a sound plan and the same plan broken in one way."""

from dataclasses import dataclass
from datetime import date

from supplychainx.domain import (
    DemandSeries,
    Lane,
    Plan,
    PlanningInput,
    Product,
    Purchase,
    SolveStatus,
    Stock,
    Strategy,
    SupplierOffer,
    Transfer,
    Warehouse,
)


@dataclass(frozen=True)
class Case:
    name: str
    inp: PlanningInput
    good: Plan
    broken: Plan


def _situation() -> PlanningInput:
    """WH-1 sells 10 a day with 20 on hand for 10 days; WH-2 can spare stock."""
    return PlanningInput(
        as_of=date(2026, 1, 5), horizon_days=10,
        products=[Product(id="P1", category="c", unit_price_cents=1000, unit_margin_cents=500)],
        warehouses=[Warehouse(id=w, name=w, capacity_units=300) for w in ("WH-1", "WH-2")],
        offers=[
            SupplierOffer(supplier_id=s, product_id="P1", unit_price_cents=price, capacity_units=200,
                          min_order_qty=20, lead_time_days=3)
            for s, price in (("SUP-2", 1200), ("SUP-7", 900))
        ],
        lanes=[
            Lane(origin_id="WH-2", dest_warehouse_id="WH-1", cost_cents_per_unit=50, transit_days=1),
            Lane(origin_id="SUP-2", dest_warehouse_id="WH-1", cost_cents_per_unit=100, transit_days=0),
            Lane(origin_id="SUP-7", dest_warehouse_id="WH-1", cost_cents_per_unit=100, transit_days=0),
        ],
        on_hand=[Stock(product_id="P1", warehouse_id="WH-1", qty=20),
                 Stock(product_id="P1", warehouse_id="WH-2", qty=100)],
        open_pos=[],
        demand=[DemandSeries(product_id="P1", warehouse_id=w, mean=[m] * 10, error_std=0)
                for w, m in (("WH-1", 10.0), ("WH-2", 2.0))],
        booked=[], safety_stock=[Stock(product_id="P1", warehouse_id="WH-2", qty=30)],
        budget_cents=200_000, excluded_supplier_ids=["SUP-7"],
    )


def _plan(purchase: Purchase | None, moved: int = 0, lost: int = 0) -> Plan:
    transfers = [Transfer(product_id="P1", from_warehouse_id="WH-2", to_warehouse_id="WH-1", qty=moved,
                          dispatch_day=0, arrival_day=1)] if moved else []
    return Plan(strategy=Strategy.COMBINED, status=SolveStatus.OPTIMAL,
                purchases=[purchase] if purchase else [], transfers=transfers, lost_units=lost)


def _buy(qty: int, supplier: str = "SUP-2", day: int = 3) -> Purchase:
    return Purchase(supplier_id=supplier, product_id="P1", warehouse_id="WH-1", qty=qty, arrival_day=day)


def broken_plans() -> list[Case]:
    inp = _situation()
    good = _plan(_buy(80), lost=10)  # day 2 is short before the order lands
    return [
        Case("excluded supplier", inp, good, _plan(_buy(80, "SUP-7"), lost=10)),
        Case("arrives before the lead time", inp, good, _plan(_buy(80, day=1))),
        Case("over supplier capacity", inp, good, _plan(_buy(260), lost=10)),
        Case("donor left below safety stock", inp, good, _plan(None, moved=80)),
        Case("over budget", inp, good, _plan(_buy(160), lost=10)),
    ]
