"""Independent replay of a plan. Deliberately shares no logic with the solver."""

from collections import Counter

from pydantic import BaseModel

from supplychainx.domain import Plan, PlanningInput, daily_demand


class Violation(BaseModel):
    code: str
    message: str


def check_plan(inp: PlanningInput, plan: Plan) -> list[Violation]:
    if not plan.solved:
        return []
    found: list[Violation] = []

    def fail(code: str, message: str) -> None:
        found.append(Violation(code=code, message=message))

    offers = {(o.supplier_id, o.product_id): o for o in inp.offers}
    lanes = {(lane.origin_id, lane.dest_warehouse_id): lane for lane in inp.lanes}
    ordered: Counter[tuple[str, str]] = Counter()
    delivered: Counter[tuple[str, str, str, int]] = Counter()
    spend = 0
    trucks: set[tuple[str, str, int]] = set()
    for p in plan.purchases:
        offer = offers.get((p.supplier_id, p.product_id))
        lane = lanes.get((p.supplier_id, p.warehouse_id))
        if p.supplier_id in inp.excluded_supplier_ids:
            fail("excluded_supplier", f"{p.supplier_id} is excluded")
        if offer is None or lane is None:
            fail("no_lane", f"{p.supplier_id} cannot supply {p.product_id} to {p.warehouse_id}")
            continue
        if p.qty <= 0:
            fail("quantity", "purchase quantity must be positive")
        if p.arrival_day < offer.lead_time_days + lane.transit_days:
            fail("lead_time", f"{p.supplier_id} cannot deliver by day {p.arrival_day}")
        ordered[p.supplier_id, p.product_id] += p.qty
        delivered[p.supplier_id, p.product_id, p.warehouse_id, p.arrival_day] += p.qty
        spend += p.qty * (offer.unit_price_cents + lane.cost_cents_per_unit)
        trucks.add((p.supplier_id, p.warehouse_id, p.arrival_day))
    for key, qty in ordered.items():
        if qty > offers[key].capacity_units:
            fail("supplier_capacity", f"{key[0]} cannot supply {qty} of {key[1]}")
    for (supplier, sku, warehouse, _), qty in delivered.items():
        if qty < offers[supplier, sku].min_order_qty:
            fail("min_order", f"{qty} of {sku} to {warehouse} is below the minimum order of {supplier}")
    for t in plan.transfers:
        lane = lanes.get((t.from_warehouse_id, t.to_warehouse_id))
        if lane is None or t.arrival_day < t.dispatch_day + lane.transit_days:
            fail("no_lane", f"no transfer {t.from_warehouse_id} to {t.to_warehouse_id} by {t.arrival_day}")
            continue
        if t.qty <= 0:
            fail("quantity", "transfer quantity must be positive")
        spend += t.qty * lane.cost_cents_per_unit
        trucks.add((t.from_warehouse_id, t.to_warehouse_id, t.dispatch_day))
    spend += inp.shipment_cost_cents * len(trucks)
    if inp.budget_cents is not None and spend > inp.budget_cents:
        fail("budget", f"spend {spend} exceeds {inp.budget_cents}")

    stock: Counter[tuple[str, str]] = Counter()
    for s in inp.on_hand:
        stock[s.product_id, s.warehouse_id] += s.qty
    safety = {(s.product_id, s.warehouse_id): s.qty for s in inp.safety_stock}
    committed = Counter({w.id: sum(q for (_, wh), q in stock.items() if wh == w.id) for w in inp.warehouses})
    demand = {
        (p.id, w.id): daily_demand(inp, p.id, w.id) for p in inp.products for w in inp.warehouses
    }
    lost: Counter[str] = Counter()
    for day in range(inp.horizon_days):
        for po in inp.open_pos:
            if po.due_day == day:
                stock[po.product_id, po.warehouse_id] += po.qty
                committed[po.warehouse_id] += po.qty
        for p in plan.purchases:
            if p.arrival_day == day:
                stock[p.product_id, p.warehouse_id] += p.qty
        for t in plan.transfers:
            if t.arrival_day == day:
                stock[t.product_id, t.to_warehouse_id] += t.qty
        short_today = set()
        for key, series in demand.items():
            sold = min(max(stock[key], 0), series[day])
            stock[key] -= sold
            if sold < series[day]:
                lost[key[0]] += series[day] - sold
                short_today.add(key)
        dispatched: set[tuple[str, str]] = set()
        for t in plan.transfers:
            if t.dispatch_day == day:
                key = (t.product_id, t.from_warehouse_id)
                stock[key] -= t.qty
                dispatched.add(key)
        for key in dispatched:
            if stock[key] < safety.get(key, 0) or key in short_today:
                fail("donor_stock", f"{key[1]} cannot spare {key[0]} on day {day}")
        for w in inp.warehouses:
            held = sum(stock[p.id, w.id] for p in inp.products)
            if held > max(w.capacity_units, committed[w.id]):
                fail("warehouse_capacity", f"{w.id} holds {held} on day {day}")

    if sum(lost.values()) != plan.lost_units:
        fail("figures", f"plan states {plan.lost_units} lost units, replay gives {sum(lost.values())}")
    if plan.meets_target:
        for product in inp.products:
            wanted = sum(sum(v) for (p, _), v in demand.items() if p == product.id)
            if lost[product.id] > int((1 - inp.service_target) * wanted + 1e-9):
                fail("target", f"{product.id} misses the service target")
    return found
