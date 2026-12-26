"""What the delay does if nobody acts: day-by-day stock with unmet demand lost."""

import math

from pydantic import BaseModel

from supplychainx.domain import DemandSeries, PlanningInput, Stock, daily_demand


class ImpactItem(BaseModel):
    product_id: str
    warehouse_id: str
    stockout_day: int | None
    short_units: int


class ImpactResult(BaseModel):
    items: list[ImpactItem]
    affected_product_ids: list[str]
    affected_order_line_ids: list[str]


def project(inp: PlanningInput) -> ImpactResult:
    on_hand = {(s.product_id, s.warehouse_id): s.qty for s in inp.on_hand}
    arrivals: dict[tuple[str, str, int], int] = {}
    for po in inp.open_pos:
        key = (po.product_id, po.warehouse_id, po.due_day)
        arrivals[key] = arrivals.get(key, 0) + po.qty

    items: list[ImpactItem] = []
    short_days: set[tuple[str, str, int]] = set()
    for series in inp.demand:
        p, w = series.product_id, series.warehouse_id
        stock = on_hand.get((p, w), 0)
        first: int | None = None
        short = 0
        for day, wanted in enumerate(daily_demand(inp, p, w)):
            stock += arrivals.get((p, w, day), 0)
            sold = min(stock, wanted)
            stock -= sold
            if sold < wanted:
                first = day if first is None else first
                short += wanted - sold
                short_days.add((p, w, day))
        items.append(ImpactItem(product_id=p, warehouse_id=w, stockout_day=first, short_units=short))

    return ImpactResult(
        items=items,
        affected_product_ids=sorted({i.product_id for i in items if i.short_units}),
        affected_order_line_ids=[
            b.order_line_id for b in inp.booked if (b.product_id, b.warehouse_id, b.day) in short_days
        ],
    )


def safety_stock(demand: list[DemandSeries], z: float) -> list[Stock]:
    return [
        Stock(product_id=s.product_id, warehouse_id=s.warehouse_id, qty=math.ceil(z * s.error_std))
        for s in demand
    ]
