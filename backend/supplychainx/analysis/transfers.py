"""Surplus that could move between warehouses without hurting the donor."""

from pydantic import BaseModel

from supplychainx.analysis.impact import project
from supplychainx.domain import PlanningInput, daily_demand


class Candidate(BaseModel):
    product_id: str
    from_warehouse_id: str
    to_warehouse_id: str
    max_qty: int
    cost_cents_per_unit: int
    transit_days: int


def transfer_candidates(inp: PlanningInput, product_ids: list[str]) -> list[Candidate]:
    on_hand = {(s.product_id, s.warehouse_id): s.qty for s in inp.on_hand}
    safety = {(s.product_id, s.warehouse_id): s.qty for s in inp.safety_stock}
    short = {(i.product_id, i.warehouse_id) for i in project(inp).items if i.short_units}
    out = []
    for product in product_ids:
        for lane in inp.lanes:
            donor, receiver = lane.origin_id, lane.dest_warehouse_id
            if (product, receiver) not in short or (product, donor) in short:
                continue
            if (product, donor) not in on_hand:
                continue
            surplus = (
                on_hand[product, donor]
                - sum(daily_demand(inp, product, donor))
                - safety.get((product, donor), 0)
            )
            if surplus > 0:
                out.append(Candidate(
                    product_id=product, from_warehouse_id=donor, to_warehouse_id=receiver, max_qty=surplus,
                    cost_cents_per_unit=lane.cost_cents_per_unit, transit_days=lane.transit_days,
                ))
    return out
