"""Seeded synthetic supply chain. It shapes a situation; it never states what the answer should be."""

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import numpy as np
from sqlalchemy import insert, text
from sqlalchemy.orm import Session

from supplychainx.db import models
from supplychainx.domain import Disruption

AS_OF = date(2026, 1, 5)
HISTORY_DAYS = 730
CATEGORIES = ["electronics", "appliances", "apparel", "grocery", "toys"]
DEMO_SUPPLIER = "SUP-01"
DEMO_DUE_DAY = 5
DEMO = Disruption(supplier_id=DEMO_SUPPLIER, po_ids=["PO-0001", "PO-0002"], delay_days=10)
DONOR = "WH-5"

Rows = list[dict[str, Any]]


@dataclass
class Dataset:
    products: Rows = field(default_factory=list)
    suppliers: Rows = field(default_factory=list)
    warehouses: Rows = field(default_factory=list)
    supplier_products: Rows = field(default_factory=list)
    transport_lanes: Rows = field(default_factory=list)
    inventory: Rows = field(default_factory=list)
    customer_orders: Rows = field(default_factory=list)
    customer_order_lines: Rows = field(default_factory=list)
    purchase_orders: Rows = field(default_factory=list)
    purchase_order_lines: Rows = field(default_factory=list)
    demand_history: Rows = field(default_factory=list)
    supplier_performance: Rows = field(default_factory=list)


def generate(seed: int = 42) -> Dataset:
    rng = np.random.default_rng(seed)
    ds = Dataset()
    wh_ids = [f"WH-{i}" for i in range(1, 6)]
    sup_ids = [f"SUP-{i:02d}" for i in range(1, 11)]

    notes = {
        "SUP-01": "Primary electronics partner. Long relationship.",
        "SUP-07": "Lowest quotes. Two quality holds and repeated late deliveries last quarter.",
    }
    ds.suppliers = [
        {"id": s, "name": f"Supplier {s[-2:]}", "notes": notes.get(s, "No open issues.")} for s in sup_ids
    ]

    # Products: 20 per category. SUP-01 is primary for 8 of the 20 electronics products (40%).
    primary: dict[str, str] = {}
    for i in range(100):
        pid = f"SKU-{i + 1:03d}"
        category = CATEGORIES[i // 20]
        price = int(rng.integers(500, 5000))
        ds.products.append({
            "id": pid, "category": category, "unit_price_cents": price,
            "unit_margin_cents": int(price * rng.uniform(0.4, 0.8)),
        })
        primary[pid] = DEMO_SUPPLIER if i < 8 else sup_ids[1 + int(rng.integers(0, 9))]

    # Demand history per product and warehouse.
    n = len(ds.products) * len(wh_ids)
    days = [AS_OF - timedelta(days=HISTORY_DAYS - d) for d in range(HISTORY_DAYS)]
    t = np.arange(HISTORY_DAYS)
    weekly = np.array([1.0, 0.95, 0.95, 1.0, 1.15, 1.25, 0.7])[[d.weekday() for d in days]]
    yearly = 1 + 0.2 * np.sin(2 * np.pi * t / 365.25)
    base = rng.uniform(3, 18, size=n)
    promo = np.repeat(rng.random((n, HISTORY_DAYS // 7 + 1)) < 0.05, 7, axis=1)[:, :HISTORY_DAYS]
    qty = rng.poisson(base[:, None] * weekly * yearly * np.where(promo, 1.6, 1.0))
    recent = qty[:, -56:].mean(axis=1)

    k = 0
    mean: dict[tuple[str, str], float] = {}
    for p in ds.products:
        for w in wh_ids:
            mean[p["id"], w] = float(recent[k])
            price = p["unit_price_cents"] + p["unit_margin_cents"]
            sales = zip(days, qty[k].tolist(), promo[k].tolist(), strict=True)
            ds.demand_history.extend(
                {"product_id": p["id"], "warehouse_id": w, "day": d, "qty": q,
                 "price_cents": int(price * 0.85) if pr else price, "promo": pr}
                for d, q, pr in sales
            )
            k += 1

    # Offers: the primary supplier plus zero to two dearer alternatives.
    for i, p in enumerate(ds.products):
        pid = p["id"]
        total = sum(mean[pid, w] for w in wh_ids)
        count = 2 if i < 8 else int(rng.integers(0, 3))
        others = [s for s in sup_ids if s not in (primary[pid], DEMO_SUPPLIER)]
        chosen = [primary[pid], *(str(s) for s in rng.choice(others, size=count, replace=False))]
        for rank, sid in enumerate(chosen):
            ds.supplier_products.append({
                "supplier_id": sid, "product_id": pid,
                "unit_price_cents": p["unit_price_cents"] if rank == 0
                else int(p["unit_price_cents"] * rng.uniform(1.08, 1.3)),
                "capacity_units": int(total * (30 if rank == 0 else rng.uniform(5, 14))) + 50,
                "min_order_qty": int(rng.integers(2, 6)) * 10,
                "lead_time_days": int(rng.integers(5, 10)),
            })

    for a in wh_ids:
        for b in wh_ids:
            if a != b:
                ds.transport_lanes.append({
                    "origin_id": a, "dest_warehouse_id": b,
                    "cost_cents_per_unit": int(rng.integers(30, 90)), "transit_days": int(rng.integers(1, 4)),
                })
    for s in sup_ids:
        for w in wh_ids:
            ds.transport_lanes.append({
                "origin_id": s, "dest_warehouse_id": w,
                "cost_cents_per_unit": int(rng.integers(40, 150)), "transit_days": 0,
            })

    # Stock. Demo products last past the original due day but not past the delayed one; one warehouse
    # holds more than it needs.
    demo_products = [p["id"] for p in ds.products[:8]]
    for p in ds.products:
        for w in wh_ids:
            if p["id"] in demo_products:
                cover = 45.0 if w == DONOR else float(rng.uniform(8, 11))
            else:
                cover = float(rng.uniform(20, 45))
            ds.inventory.append({"product_id": p["id"], "warehouse_id": w,
                                 "qty": int(round(mean[p["id"], w] * cover))})

    total_stock = {w: sum(r["qty"] for r in ds.inventory if r["warehouse_id"] == w) for w in wh_ids}
    ds.warehouses = [
        {"id": w, "name": f"Warehouse {w[-1]}", "capacity_units": total_stock[w] * 2} for w in wh_ids
    ]

    def add_po(supplier: str, due_day: int, products: list[str], status: str = "open") -> None:
        po_id = f"PO-{len(ds.purchase_orders) + 1:04d}"
        due = AS_OF + timedelta(days=due_day)
        ds.purchase_orders.append({
            "id": po_id, "supplier_id": supplier, "order_date": due - timedelta(days=14),
            "due_date": due, "status": status, "kind": "regular", "approval_id": None,
        })
        price = {(r["supplier_id"], r["product_id"]): r["unit_price_cents"] for r in ds.supplier_products}
        for pid in products:
            for w in wh_ids:
                ds.purchase_order_lines.append({
                    "po_id": po_id, "product_id": pid, "warehouse_id": w,
                    "qty": int(round(mean[pid, w] * 25)) + 1, "unit_price_cents": price[supplier, pid],
                })

    add_po(DEMO_SUPPLIER, DEMO_DUE_DAY, demo_products[:4])  # PO-0001
    add_po(DEMO_SUPPLIER, DEMO_DUE_DAY, demo_products[4:])  # PO-0002
    for s in sup_ids[1:]:
        mine = [pid for pid, sup in primary.items() if sup == s]
        if mine:
            add_po(s, int(rng.integers(3, 20)), mine)
    add_po(DEMO_SUPPLIER, -10, demo_products[:4], status="received")

    # Booked customer orders for the next ten days, about a third of expected demand.
    for d in range(10):
        for w in wh_ids:
            order_id = f"CO-{d:02d}-{w}"
            ds.customer_orders.append(
                {"id": order_id, "warehouse_id": w, "due_date": AS_OF + timedelta(days=d), "status": "open"}
            )
            for p in ds.products:
                booked = int(rng.poisson(mean[p["id"], w] * 0.3))
                if booked:
                    ds.customer_order_lines.append(
                        {"id": f"{order_id}-{p['id']}", "order_id": order_id,
                         "product_id": p["id"], "qty": booked}
                    )

    # Delivery history. SUP-07 slips often and far.
    for s in sup_ids:
        for i in range(40):
            promised = AS_OF - timedelta(days=365 - i * 9)
            if s == "SUP-07":
                slip = int(rng.integers(3, 15)) if rng.random() < 0.6 else 0
            else:
                slip = int(rng.integers(1, 5)) if rng.random() < 0.25 else 0
            ordered = int(rng.integers(200, 1000))
            ds.supplier_performance.append({
                "supplier_id": s, "promised_date": promised, "actual_date": promised + timedelta(days=slip),
                "qty_ordered": ordered,
                "qty_received": int(ordered * rng.uniform(0.85 if s == "SUP-07" else 0.98, 1.0)),
            })
    return ds


_LOAD_ORDER: list[tuple[str, type[models.Base]]] = [
    ("products", models.Product),
    ("suppliers", models.Supplier),
    ("warehouses", models.Warehouse),
    ("supplier_products", models.SupplierProduct),
    ("transport_lanes", models.TransportLane),
    ("inventory", models.Inventory),
    ("customer_orders", models.CustomerOrder),
    ("customer_order_lines", models.CustomerOrderLine),
    ("purchase_orders", models.PurchaseOrder),
    ("purchase_order_lines", models.PurchaseOrderLine),
    ("demand_history", models.DemandHistory),
    ("supplier_performance", models.SupplierPerformance),
]


def load(dataset: Dataset, session: Session) -> None:
    """Replace all operational and workflow data. Users are kept."""
    tables = ", ".join(t.name for t in models.Base.metadata.sorted_tables if t.name != "users")
    session.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    for name, model in _LOAD_ORDER:
        rows: Rows = getattr(dataset, name)
        for i in range(0, len(rows), 10_000):
            session.execute(insert(model), rows[i : i + 10_000])
