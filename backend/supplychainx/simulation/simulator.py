"""SimPy replay of a plan under uncertain demand and supplier slippage."""

import zlib
from collections import Counter
from collections.abc import Generator
from typing import Literal

import numpy as np
import simpy
from pydantic import BaseModel, Field

from supplychainx.domain import CostConfig, Plan, PlanningInput, Strategy, daily_demand

Risk = Literal["low", "medium", "high"]
Key = tuple[str, str]  # product, warehouse


class SimConfig(BaseModel):
    runs: int = 500
    seed: int = 42
    costs: CostConfig = Field(default_factory=CostConfig)


class SimResult(BaseModel):
    strategy: Strategy
    cost_mean_cents: int
    cost_p50_cents: int
    cost_p90_cents: int
    lost_units_mean: float
    service_by_product: dict[str, float]
    order_lines_affected_mean: float
    delay_days_mean: float
    peak_utilization: float
    stockout_probability: float
    risk: Risk


def risk_band(probability: float) -> Risk:
    if probability < 0.05:
        return "low"
    return "medium" if probability <= 0.25 else "high"


def _rng(seed: int, run: int, label: str) -> np.random.Generator:
    """Draws depend only on what is being drawn, so every strategy sees the same world."""
    return np.random.default_rng([seed, run, zlib.crc32(label.encode())])


class _Run:
    def __init__(
        self, inp: PlanningInput, plan: Plan, slips: dict[str, list[int]], cfg: SimConfig, run: int
    ) -> None:
        self.inp, self.plan, self.slips, self.seed, self.run = inp, plan, slips, cfg.seed, run
        self.holding_rate = cfg.costs.holding_cents_per_unit_day
        self.env = simpy.Environment()
        self.stock: Counter[Key] = Counter()
        for s in inp.on_hand:
            self.stock[s.product_id, s.warehouse_id] += s.qty
        self.demand = self._draw_demand()
        self.lost: Counter[str] = Counter()
        self.short: set[tuple[str, str, int]] = set()
        self.freight = 0
        self.trucks: set[tuple[str, str, int]] = set()
        self.holding = 0
        self.peak = 0.0
        self.delays: list[int] = []

    def _draw_demand(self) -> dict[Key, list[int]]:
        booked: Counter[tuple[str, str, int]] = Counter()
        for b in self.inp.booked:
            booked[b.product_id, b.warehouse_id, b.day] += b.qty
        out: dict[Key, list[int]] = {}
        for s in self.inp.demand:
            key = (s.product_id, s.warehouse_id)
            if s.error_std == 0:
                out[key] = daily_demand(self.inp, *key)
                continue
            noise = _rng(self.seed, self.run, f"demand|{key[0]}|{key[1]}").normal(0, s.error_std, len(s.mean))
            out[key] = [
                max(int(round(m + e)), booked[*key, d], 0)
                for d, (m, e) in enumerate(zip(s.mean, noise.tolist(), strict=True))
            ]
        return out

    def _slip(self, supplier_id: str, label: str) -> int:
        history = self.slips.get(supplier_id)
        if not history:
            return 0
        return int(history[int(_rng(self.seed, self.run, label).integers(len(history)))])

    def _deliver(self, key: Key, qty: int, day: float) -> Generator[simpy.Event, None, None]:
        yield self.env.timeout(day)
        self.stock[key] += qty

    def _clock(self, lanes: dict[Key, int]) -> Generator[simpy.Event, None, None]:
        yield self.env.timeout(0.5)  # arrivals at day d are already in when the day is served
        for day in range(self.inp.horizon_days):
            for key, series in self.demand.items():
                sold = min(self.stock[key], series[day])
                self.stock[key] -= sold
                if sold < series[day]:
                    self.lost[key[0]] += series[day] - sold
                    self.short.add((*key, day))
            for t in self.plan.transfers:
                if t.dispatch_day == day:
                    source = (t.product_id, t.from_warehouse_id)
                    shipped = min(t.qty, self.stock[source])
                    self.stock[source] -= shipped
                    self.freight += shipped * lanes[t.from_warehouse_id, t.to_warehouse_id]
                    if shipped:
                        self.trucks.add((t.from_warehouse_id, t.to_warehouse_id, day))
                    self.env.process(self._deliver(
                        (t.product_id, t.to_warehouse_id), shipped, t.arrival_day - day - 0.5))
            self.holding += self.holding_rate * sum(self.stock.values())
            for w in self.inp.warehouses:
                held = sum(q for (_, wh), q in self.stock.items() if wh == w.id)
                self.peak = max(self.peak, held / max(w.capacity_units, 1))
            yield self.env.timeout(1)

    def simulate(self) -> None:
        lanes = {(x.origin_id, x.dest_warehouse_id): x.cost_cents_per_unit for x in self.inp.lanes}
        offers = {(o.supplier_id, o.product_id): o.unit_price_cents for o in self.inp.offers}
        for po in self.inp.open_pos:
            slip = self._slip(po.supplier_id, f"po|{po.po_id}")
            self.delays.append(slip)
            self.env.process(self._deliver((po.product_id, po.warehouse_id), po.qty, po.due_day + slip))
        for p in self.plan.purchases:
            slip = self._slip(p.supplier_id, f"buy|{p.supplier_id}|{p.product_id}")
            self.delays.append(slip)
            price = offers[p.supplier_id, p.product_id]
            self.freight += p.qty * (price + lanes[p.supplier_id, p.warehouse_id])
            self.trucks.add((p.supplier_id, p.warehouse_id, p.arrival_day))
            self.env.process(self._deliver((p.product_id, p.warehouse_id), p.qty, p.arrival_day + slip))
        self.env.process(self._clock(lanes))
        self.env.run(until=self.inp.horizon_days)
        self.freight += self.inp.shipment_cost_cents * len(self.trucks)


def simulate(
    inp: PlanningInput, plan: Plan, lead_slips: dict[str, list[int]], cfg: SimConfig
) -> SimResult:
    price = {p.id: p.unit_price_cents + p.unit_margin_cents for p in inp.products}
    cheapest = {
        p.id: min([p.unit_price_cents] + [o.unit_price_cents for o in inp.offers if o.product_id == p.id])
        for p in inp.products
    }
    costs, lost, lines, delays, peaks = [], [], [], [], []
    lost_by_product: Counter[str] = Counter()
    wanted: Counter[str] = Counter()
    stockouts = 0
    for i in range(cfg.runs):
        run = _Run(inp, plan, lead_slips, cfg, i)
        run.simulate()
        for (product, _), series in run.demand.items():
            wanted[product] += sum(series)
        lost_by_product.update(run.lost)
        total = sum(run.lost.values())
        stockouts += total > 0
        credit = sum(q * cheapest[p] for (p, _), q in run.stock.items())
        costs.append(run.freight + run.holding + sum(price[p] * q for p, q in run.lost.items()) - credit)
        lost.append(total)
        lines.append(sum((b.product_id, b.warehouse_id, b.day) in run.short for b in inp.booked))
        delays.append(float(np.mean(run.delays)) if run.delays else 0.0)
        peaks.append(run.peak)
    probability = stockouts / cfg.runs
    return SimResult(
        strategy=plan.strategy,
        cost_mean_cents=int(round(float(np.mean(costs)))),
        cost_p50_cents=int(round(float(np.percentile(costs, 50)))),
        cost_p90_cents=int(round(float(np.percentile(costs, 90)))),
        lost_units_mean=float(np.mean(lost)),
        service_by_product={
            p.id: 1.0 - lost_by_product[p.id] / wanted[p.id] if wanted[p.id] else 1.0 for p in inp.products
        },
        order_lines_affected_mean=float(np.mean(lines)),
        delay_days_mean=float(np.mean(delays)),
        peak_utilization=float(np.mean(peaks)),
        stockout_probability=probability,
        risk=risk_band(probability),
    )
