from datetime import date
from typing import Any

from supplychainx.domain import (
    BookedLine,
    DemandSeries,
    Lane,
    OpenPOLine,
    PlanningInput,
    Product,
    Stock,
    SupplierOffer,
    Warehouse,
)

AS_OF = date(2026, 1, 5)


def make_input(
    horizon_days: int = 2,
    mean: list[float] | None = None,
    booked: list[tuple[str, int, int]] | None = None,
    **overrides: Any,
) -> PlanningInput:
    mean = [10.0, 10.0] if mean is None else mean
    fields: dict[str, Any] = dict(
        as_of=AS_OF,
        horizon_days=horizon_days,
        products=[],
        warehouses=[],
        offers=[],
        lanes=[],
        on_hand=[],
        open_pos=[],
        demand=[DemandSeries(product_id="P1", warehouse_id="WH-1", mean=mean, error_std=0)],
        booked=[
            BookedLine(order_line_id=f"L{i}", product_id="P1", warehouse_id=w, day=d, qty=q)
            for i, (w, d, q) in enumerate(booked or [])
        ],
        safety_stock=[],
    )
    fields.update(overrides)
    return PlanningInput(**fields)


def tiny_input(
    offers: list[SupplierOffer] | None = None,
    on_hand: dict[str, int] | None = None,
    **overrides: Any,
) -> PlanningInput:
    """One product; WH-1 runs short when the 100-unit order slips to day 8; WH-2 has surplus."""
    on_hand = on_hand or {"WH-1": 20, "WH-2": 100}
    if offers is None:
        offers = [SupplierOffer(supplier_id="SUP-2", product_id="P1", unit_price_cents=1200,
                                capacity_units=200, min_order_qty=10, lead_time_days=3)]
    fields: dict[str, Any] = dict(
        as_of=AS_OF,
        horizon_days=10,
        products=[Product(id="P1", category="c", unit_price_cents=1000, unit_margin_cents=500)],
        warehouses=[Warehouse(id=w, name=w, capacity_units=1000) for w in ("WH-1", "WH-2")],
        offers=offers,
        lanes=[
            Lane(origin_id="WH-2", dest_warehouse_id="WH-1", cost_cents_per_unit=50, transit_days=1),
            Lane(origin_id="SUP-2", dest_warehouse_id="WH-1", cost_cents_per_unit=100, transit_days=0),
            Lane(origin_id="SUP-2", dest_warehouse_id="WH-2", cost_cents_per_unit=100, transit_days=0),
        ],
        on_hand=[Stock(product_id="P1", warehouse_id=w, qty=q) for w, q in on_hand.items()],
        open_pos=[OpenPOLine(po_id="PO-1", supplier_id="SUP-1", product_id="P1", warehouse_id="WH-1",
                             qty=100, due_day=8)],
        demand=[
            DemandSeries(product_id="P1", warehouse_id=w, mean=[m] * 10, error_std=0)
            for w, m in (("WH-1", 10.0), ("WH-2", 2.0))
        ],
        booked=[],
        safety_stock=[],
    )
    fields.update(overrides)
    return PlanningInput(**fields)
