from collections import defaultdict
from datetime import timedelta

import pytest

from supplychainx.data.generate import AS_OF, DEMO, Dataset, generate


@pytest.fixture(scope="module")
def ds() -> Dataset:
    return generate()


def _mean_daily(ds: Dataset) -> dict[tuple[str, str], float]:
    since = AS_OF - timedelta(days=56)
    totals: dict[tuple[str, str], int] = defaultdict(int)
    for r in ds.demand_history:
        if r["day"] >= since:
            totals[r["product_id"], r["warehouse_id"]] += r["qty"]
    return {k: v / 56 for k, v in totals.items()}


def _on_hand(ds: Dataset) -> dict[tuple[str, str], int]:
    return {(r["product_id"], r["warehouse_id"]): r["qty"] for r in ds.inventory}


def _demo_days(ds: Dataset) -> int:
    due = max(po["due_date"] for po in ds.purchase_orders if po["id"] in DEMO.po_ids)
    return (due - AS_OF).days + DEMO.delay_days


def _demo_products(ds: Dataset) -> set[str]:
    return {line["product_id"] for line in ds.purchase_order_lines if line["po_id"] in DEMO.po_ids}


def test_shape(ds: Dataset) -> None:
    assert (len(ds.warehouses), len(ds.suppliers), len(ds.products)) == (5, 10, 100)
    days = {r["day"] for r in ds.demand_history}
    assert len(days) == 730 and max(days) == AS_OF - timedelta(days=1)


def test_same_seed_same_data() -> None:
    assert generate(7) == generate(7)


def test_demo_supplier_supplies_about_40_percent_of_one_category(ds: Dataset) -> None:
    supplied = {
        line["product_id"]
        for po in ds.purchase_orders if po["supplier_id"] == DEMO.supplier_id
        for line in ds.purchase_order_lines if line["po_id"] == po["id"]
    }
    shares = []
    for category in {p["category"] for p in ds.products}:
        ids = {p["id"] for p in ds.products if p["category"] == category}
        shares.append(len(ids & supplied) / len(ids))
    assert any(0.35 <= s <= 0.45 for s in shares)


def test_demo_orders_belong_to_the_demo_supplier_and_are_open(ds: Dataset) -> None:
    orders = {po["id"]: po for po in ds.purchase_orders}
    assert DEMO.po_ids
    for po_id in DEMO.po_ids:
        assert (orders[po_id]["supplier_id"], orders[po_id]["status"]) == (DEMO.supplier_id, "open")


def test_demo_delay_causes_shortage_and_leaves_options(ds: Dataset) -> None:
    mean, stock, days = _mean_daily(ds), _on_hand(ds), _demo_days(ds)
    affected = {p for (p, w), m in mean.items() if p in _demo_products(ds) and stock[p, w] < m * days}
    assert affected
    alternatives = {r["product_id"] for r in ds.supplier_products if r["supplier_id"] != DEMO.supplier_id}
    assert affected & alternatives
    assert any(stock[p, w] > mean[p, w] * days for p, w in mean if p in affected)


def test_without_the_delay_the_demo_products_do_not_run_out(ds: Dataset) -> None:
    mean, stock = _mean_daily(ds), _on_hand(ds)
    due = _demo_days(ds) - DEMO.delay_days
    short = [(p, w) for (p, w), m in mean.items() if p in _demo_products(ds) and stock[p, w] < m * due * 0.8]
    assert short == []
