"""One time-indexed integer model. Each strategy is the same model with some decisions switched off."""

from ortools.sat.python import cp_model

from supplychainx.domain import (
    CostConfig,
    Lane,
    Plan,
    PlanningInput,
    Purchase,
    SolveStatus,
    Strategy,
    SupplierOffer,
    Transfer,
    daily_demand,
)

RELATIVE_GAP = 0.001
SOLVED = (SolveStatus.OPTIMAL, SolveStatus.FEASIBLE)


class _Model:
    def __init__(self, inp: PlanningInput, strategy: Strategy, cfg: CostConfig) -> None:
        self.inp, self.cfg = inp, cfg
        m = self.m = cp_model.CpModel()
        days = range(inp.horizon_days)
        products = {p.id: p for p in inp.products}
        warehouses = [w.id for w in inp.warehouses]
        lanes = {(lane.origin_id, lane.dest_warehouse_id): lane for lane in inp.lanes}
        on_hand = {(s.product_id, s.warehouse_id): s.qty for s in inp.on_hand}
        safety = {(s.product_id, s.warehouse_id): s.qty for s in inp.safety_stock}
        arrivals: dict[tuple[str, str, int], int] = {}
        for po in inp.open_pos:
            if po.due_day < inp.horizon_days:
                key = (po.product_id, po.warehouse_id, po.due_day)
                arrivals[key] = arrivals.get(key, 0) + po.qty
        demand = {(p, w): daily_demand(inp, p, w) for p in products for w in warehouses}
        self.demand = demand

        # Purchases, placed today and arriving after the supplier's lead time.
        self.buy: list[tuple[SupplierOffer, Lane, int, cp_model.IntVar]] = []
        if strategy in (Strategy.ALTERNATIVE, Strategy.COMBINED):
            for offer in inp.offers:
                if offer.supplier_id in inp.excluded_supplier_ids or offer.product_id not in products:
                    continue
                mine = []
                for w in warehouses:
                    lane = lanes.get((offer.supplier_id, w))
                    if lane is None:
                        continue
                    arrival = offer.lead_time_days + lane.transit_days
                    if arrival >= inp.horizon_days:
                        continue
                    qty = m.new_int_var(0, offer.capacity_units,
                                        f"buy_{offer.supplier_id}_{offer.product_id}_{w}")
                    # Each delivery is either nothing or at least the minimum order.
                    sent = m.new_bool_var(f"order_{offer.supplier_id}_{offer.product_id}_{w}")
                    m.add(qty >= offer.min_order_qty).only_enforce_if(sent)
                    m.add(qty == 0).only_enforce_if(~sent)
                    self.buy.append((offer, lane, arrival, qty))
                    mine.append(qty)
                if mine:
                    m.add(sum(mine) <= offer.capacity_units)

        # Transfers between warehouses.
        self.move: list[tuple[str, Lane, int, cp_model.IntVar]] = []
        supply = {
            p: sum(on_hand.get((p, w), 0) for w in warehouses)
            + sum(q for (ap, _, _), q in arrivals.items() if ap == p)
            for p in products
        }
        if strategy in (Strategy.TRANSFER, Strategy.COMBINED):
            for p in products:
                for (origin, dest), lane in lanes.items():
                    if origin not in warehouses:
                        continue
                    for d in range(inp.horizon_days - lane.transit_days):
                        qty = m.new_int_var(0, supply[p], f"move_{p}_{origin}_{dest}_{d}")
                        self.move.append((p, lane, d, qty))

        bought: dict[tuple[str, str, int], list[cp_model.IntVar]] = {}
        for offer, lane, arrival, qty in self.buy:
            bought.setdefault((offer.product_id, lane.dest_warehouse_id, arrival), []).append(qty)
        moved_in: dict[tuple[str, str, int], list[cp_model.IntVar]] = {}
        moved_out: dict[tuple[str, str, int], list[cp_model.IntVar]] = {}
        for p, lane, d, qty in self.move:
            moved_out.setdefault((p, lane.origin_id, d), []).append(qty)
            moved_in.setdefault((p, lane.dest_warehouse_id, d + lane.transit_days), []).append(qty)

        self.inv: dict[tuple[str, str, int], cp_model.IntVar] = {}
        self.short: dict[tuple[str, str, int], cp_model.IntVar] = {}
        self.below: list[cp_model.IntVar] = []
        for p in products:
            purchasable = sum(o.capacity_units for o in inp.offers if o.product_id == p)
            top = supply[p] + purchasable
            for w in warehouses:
                previous: cp_model.IntVar | int = on_hand.get((p, w), 0)
                for d in days:
                    key = (p, w, d)
                    inv = self.inv[key] = m.new_int_var(0, top, f"inv_{p}_{w}_{d}")
                    want = demand[p, w][d]
                    short = self.short[key] = m.new_int_var(0, want, f"short_{p}_{w}_{d}")
                    out = moved_out.get(key, [])
                    m.add(inv == previous + arrivals.get(key, 0) + sum(bought.get(key, []))
                          + sum(moved_in.get(key, [])) - sum(out) - want + short)
                    if want:  # stock is never withheld from demand
                        empty = m.new_bool_var(f"empty_{p}_{w}_{d}")
                        m.add(short == 0).only_enforce_if(~empty)
                        m.add(inv == 0).only_enforce_if(empty)
                    keep = safety.get((p, w), 0)
                    if out:
                        sends = m.new_bool_var(f"sends_{p}_{w}_{d}")
                        m.add(sum(out) == 0).only_enforce_if(~sends)
                        m.add(inv >= keep).only_enforce_if(sends)
                        m.add(short == 0).only_enforce_if(sends)
                    if keep:
                        below = m.new_int_var(0, keep, f"below_{p}_{w}_{d}")
                        m.add(below >= keep - inv)
                        self.below.append(below)
                    previous = inv

        # Warehouse capacity limits what recovery adds; stock already on its way is not rejected.
        for warehouse in inp.warehouses:
            w = warehouse.id
            committed = sum(on_hand.get((p, w), 0) for p in products)
            for d in days:
                committed += sum(arrivals.get((p, w, d), 0) for p in products)
                m.add(sum(self.inv[p, w, d] for p in products) <= max(warehouse.capacity_units, committed))

        # What travels together: same origin, destination and day. Purchases are keyed by arrival day.
        loads: dict[tuple[str, str, int], list[cp_model.IntVar]] = {}
        for offer, lane, arrival, qty in self.buy:
            loads.setdefault((offer.supplier_id, lane.dest_warehouse_id, arrival), []).append(qty)
        for _, lane, d, qty in self.move:
            loads.setdefault((lane.origin_id, lane.dest_warehouse_id, d), []).append(qty)
        trucks = []
        if inp.shipment_cost_cents:
            for (origin, dest, d), load in loads.items():
                used = m.new_bool_var(f"truck_{origin}_{dest}_{d}")
                m.add(sum(load) == 0).only_enforce_if(~used)
                m.add(sum(load) >= 1).only_enforce_if(used)
                trucks.append(used)

        self.spend = sum(
            (offer.unit_price_cents + lane.cost_cents_per_unit) * qty for offer, lane, _, qty in self.buy
        ) + sum(lane.cost_cents_per_unit * qty for _, lane, _, qty in self.move) + sum(
            inp.shipment_cost_cents * used for used in trucks)
        if inp.budget_cents is not None:
            m.add(self.spend <= inp.budget_cents)

        cheapest = {
            p.id: min([p.unit_price_cents]
                      + [o.unit_price_cents for o in inp.offers if o.product_id == p.id])
            for p in inp.products
        }
        last = inp.horizon_days - 1
        self.holding = cfg.holding_cents_per_unit_day * sum(self.inv.values())
        self.lost_sales = sum(
            (products[p].unit_price_cents + products[p].unit_margin_cents) * v
            for (p, _, _), v in self.short.items()
        )
        self.lost_margin = sum(products[p].unit_margin_cents * v for (p, _, _), v in self.short.items())
        self.credit = sum(cheapest[p] * self.inv[p, w, last] for p in products for w in warehouses)
        self.total_cost = self.spend + self.holding + self.lost_sales - self.credit
        self.objective = self.total_cost + cfg.safety_penalty_cents_per_unit_day * sum(self.below)
        self.lost_units = sum(self.short.values())

    @property
    def decisions(self) -> list[cp_model.IntVar]:
        return [q for *_, q in self.buy] + [q for *_, q in self.move]

    def hint(self, values: list[int]) -> None:
        """A starting point. Moving nothing is always valid, so the search never starts empty-handed."""
        for variable, value in zip(self.decisions, values, strict=True):
            self.m.add_hint(variable, value)

    def meets(self, solver: cp_model.CpSolver) -> bool:
        for product in self.inp.products:
            wanted = sum(sum(v) for (p, _), v in self.demand.items() if p == product.id)
            lost = sum(solver.value(v) for (p, _, _), v in self.short.items() if p == product.id)
            if lost > int((1 - self.inp.service_target) * wanted + 1e-9):
                return False
        return True

    def require_service(self) -> None:
        for product in self.inp.products:
            wanted = sum(sum(v) for (p, _), v in self.demand.items() if p == product.id)
            allowed = int((1 - self.inp.service_target) * wanted + 1e-9)
            self.m.add(sum(v for (p, _, _), v in self.short.items() if p == product.id) <= allowed)

    def run(self) -> tuple[SolveStatus, cp_model.CpSolver]:
        solver = cp_model.CpSolver()
        # Interleaved search uses several strategies and still returns the same answer every time.
        solver.parameters.num_workers = 8
        solver.parameters.interleave_search = True
        solver.parameters.random_seed = 0
        # Deterministic time keeps results repeatable; wall time is only a backstop.
        solver.parameters.max_deterministic_time = self.cfg.time_limit_s
        solver.parameters.max_time_in_seconds = self.cfg.time_limit_s * 4
        solver.parameters.relative_gap_limit = RELATIVE_GAP
        code = solver.solve(self.m)
        status = {
            cp_model.OPTIMAL: SolveStatus.OPTIMAL,
            cp_model.FEASIBLE: SolveStatus.FEASIBLE,
            cp_model.UNKNOWN: SolveStatus.TIMEOUT,
        }.get(code, SolveStatus.ERROR)
        self.infeasible = code == cp_model.INFEASIBLE
        return status, solver


def solve(inp: PlanningInput, strategy: Strategy, cfg: CostConfig) -> Plan:
    model = _Model(inp, strategy, cfg)
    model.require_service()
    model.m.minimize(model.objective)
    status, solver = model.run()
    meets, fallback = True, False

    if model.infeasible or status is SolveStatus.TIMEOUT:
        # Cannot, or could not, meet the target: fewest lost units first, then lowest cost.
        model = _Model(inp, strategy, cfg)
        model.hint([0] * len(model.decisions))
        model.m.minimize(model.lost_units)
        status, solver = model.run()
        if status in SOLVED:
            meets = model.meets(solver)
            cheaper = _Model(inp, strategy, cfg)
            cheaper.m.add(cheaper.lost_units <= int(solver.value(cheaper.lost_units)))
            cheaper.hint([solver.value(q) for q in model.decisions])
            cheaper.m.minimize(cheaper.objective)
            cheaper_status, cheaper_solver = cheaper.run()
            if cheaper_status in SOLVED:  # otherwise keep the plan with the fewest lost units
                model, status, solver = cheaper, cheaper_status, cheaper_solver
        elif status is SolveStatus.TIMEOUT:
            # Nothing found in time: show the do-nothing plan rather than no figures at all.
            patient = cfg.model_copy(update={"time_limit_s": max(cfg.time_limit_s, 10.0)})
            model = _Model(inp, Strategy.WAIT, patient)
            model.m.minimize(model.objective)
            status, solver = model.run()
            if status in SOLVED:
                status, meets, fallback = SolveStatus.FEASIBLE, model.meets(solver), True

    constraints = [
        f"service level >= {inp.service_target:.0%} per product",
        "supplier capacity, minimum order per delivery and lead time",
        "donor keeps its safety stock",
        "warehouse capacity",
    ]
    if inp.budget_cents is not None:
        constraints.append(f"spend <= {inp.budget_cents} cents")
    assumptions = [
        "Demand is the larger of forecast and booked orders; unmet demand is lost.",
        f"Holding costs {cfg.holding_cents_per_unit_day} cents per unit per day.",
        "Stock left at the end is credited at the cheapest unit price.",
        "The delayed order is not cancelled.",
        f"Each shipment (one origin, destination and day) costs ${inp.shipment_cost_cents / 100:,.2f}, "
        "on top of the per-unit freight.",
    ]
    if status is SolveStatus.OPTIMAL and not fallback:
        assumptions.append(f"The solution is within {RELATIVE_GAP:.1%} of the best bound.")
    elif status in SOLVED and not fallback:
        assumptions.append("The solver stopped at its time limit, so a better plan may exist.")
    if fallback:
        assumptions.append("No better plan was found in the time limit, so this one orders nothing.")
    if status not in SOLVED:
        return Plan(strategy=strategy, status=status, constraints=constraints, assumptions=assumptions)

    value = solver.value
    purchases = [
        Purchase(supplier_id=o.supplier_id, product_id=o.product_id, warehouse_id=lane.dest_warehouse_id,
                 qty=value(q), arrival_day=arrival)
        for o, lane, arrival, q in model.buy
        if value(q)
    ]
    transfers = [
        Transfer(product_id=p, from_warehouse_id=lane.origin_id, to_warehouse_id=lane.dest_warehouse_id,
                 qty=value(q), dispatch_day=d, arrival_day=d + lane.transit_days)
        for p, lane, d, q in model.move
        if value(q)
    ]
    return Plan(
        strategy=strategy, status=status, purchases=purchases, transfers=transfers, meets_target=meets,
        objective_cents=value(model.objective), spend_cents=value(model.spend),
        holding_cents=value(model.holding), lost_sales_cents=value(model.lost_sales),
        lost_margin_cents=value(model.lost_margin), leftover_credit_cents=value(model.credit),
        total_cost_cents=value(model.total_cost), lost_units=value(model.lost_units),
        constraints=constraints, assumptions=assumptions,
    )
