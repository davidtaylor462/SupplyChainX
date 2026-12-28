"""What a buyer would do by hand: cover each shortage from the cheapest supplier. The baseline."""

from supplychainx.analysis.impact import project
from supplychainx.domain import OpenPOLine, Plan, PlanningInput, Purchase, SolveStatus, Strategy


def greedy_reorder(inp: PlanningInput) -> Plan:
    lanes = {(lane.origin_id, lane.dest_warehouse_id): lane for lane in inp.lanes}
    remaining = {(o.supplier_id, o.product_id): o.capacity_units for o in inp.offers}
    purchases: list[Purchase] = []
    spend = 0
    trucks: set[tuple[str, str, int]] = set()
    for item in project(inp).items:
        if not item.short_units:
            continue
        usable = [
            o for o in inp.offers
            if o.product_id == item.product_id and o.supplier_id not in inp.excluded_supplier_ids
            and (o.supplier_id, item.warehouse_id) in lanes
        ]
        for offer in sorted(usable, key=lambda o: o.unit_price_cents):
            lane = lanes[offer.supplier_id, item.warehouse_id]
            qty = max(item.short_units, offer.min_order_qty)
            truck = (offer.supplier_id, item.warehouse_id, offer.lead_time_days + lane.transit_days)
            cost = qty * (offer.unit_price_cents + lane.cost_cents_per_unit)
            cost += 0 if truck in trucks else inp.shipment_cost_cents
            over_budget = inp.budget_cents is not None and spend + cost > inp.budget_cents
            if qty > remaining[offer.supplier_id, offer.product_id] or over_budget:
                continue
            remaining[offer.supplier_id, offer.product_id] -= qty
            spend += cost
            trucks.add(truck)
            purchases.append(Purchase(
                supplier_id=offer.supplier_id, product_id=item.product_id,
                warehouse_id=item.warehouse_id, qty=qty,
                arrival_day=offer.lead_time_days + lane.transit_days))
            break

    arrivals = [
        OpenPOLine(po_id="greedy", supplier_id=p.supplier_id, product_id=p.product_id,
                   warehouse_id=p.warehouse_id, qty=p.qty, due_day=p.arrival_day)
        for p in purchases
    ]
    after = project(inp.model_copy(update={"open_pos": [*inp.open_pos, *arrivals]}))
    return Plan(
        strategy=Strategy.ALTERNATIVE, status=SolveStatus.FEASIBLE, purchases=purchases,
        spend_cents=spend, lost_units=sum(i.short_units for i in after.items),
    )
