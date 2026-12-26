import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from supplychainx.data.generate import AS_OF, DEMO
from supplychainx.db import models as m
from supplychainx.db.repository import OrderNotOpen, UnknownReference, load_lead_slips, load_planning_input
from supplychainx.domain import Disruption, SupplierOffer
from supplychainx.evidence import DbEvidenceStore, MemoryEvidenceStore
from supplychainx.forecasting.model import ForecastModel


def due_days(session: Session) -> dict[str, int]:
    return {o.id: (o.due_date - AS_OF).days for o in session.scalars(select(m.PurchaseOrder))}


def test_delay_moves_only_the_named_orders(seeded: Session, forecast_model: ForecastModel) -> None:
    before = due_days(seeded)
    inp = load_planning_input(seeded, DEMO, forecast_model)
    for line in inp.open_pos:
        assert line.due_day == before[line.po_id] + (10 if line.po_id in DEMO.po_ids else 0)
    assert inp.horizon_days == max(before[p] for p in DEMO.po_ids) + 10 + 14
    assert len(inp.products) == 8
    assert all(o.supplier_id != DEMO.supplier_id for o in inp.offers)
    assert inp.safety_stock and inp.booked


def test_open_transfers_reserve_donor_stock(seeded: Session, forecast_model: ForecastModel) -> None:
    before = load_planning_input(seeded, DEMO, forecast_model)
    seeded.add(m.TransferOrder(id="TO-1", product_id="SKU-001", from_warehouse_id="WH-5",
                               to_warehouse_id="WH-1", qty=7, dispatch_date=AS_OF, arrival_date=AS_OF))
    seeded.flush()
    after = load_planning_input(seeded, DEMO, forecast_model)

    def stock(inp, warehouse):
        return next(s.qty for s in inp.on_hand
                    if (s.product_id, s.warehouse_id) == ("SKU-001", warehouse))

    assert stock(after, "WH-5") == stock(before, "WH-5") - 7
    assert any(line.po_id == "TO-1" and line.qty == 7 for line in after.open_pos)


@pytest.mark.parametrize(
    "supplier,po_ids,error",
    [
        ("SUP-99", ["PO-0001"], UnknownReference),
        ("SUP-01", ["PO-9999"], UnknownReference),
        ("SUP-02", ["PO-0001"], UnknownReference),
        ("SUP-01", [], UnknownReference),
    ],
)
def test_bad_references_are_rejected(
    seeded: Session, forecast_model: ForecastModel, supplier: str, po_ids: list[str], error: type[Exception]
) -> None:
    with pytest.raises(error):
        load_planning_input(
            seeded, Disruption(supplier_id=supplier, po_ids=po_ids, delay_days=5), forecast_model
        )


def test_received_order_is_rejected(seeded: Session, forecast_model: ForecastModel) -> None:
    seeded.execute(update(m.PurchaseOrder).where(m.PurchaseOrder.id == "PO-0001").values(status="received"))
    with pytest.raises(OrderNotOpen):
        load_planning_input(seeded, DEMO, forecast_model)


def test_lead_slips_come_from_delivery_history(seeded: Session) -> None:
    slips = load_lead_slips(seeded)
    assert len(slips["SUP-07"]) == 40 and sum(slips["SUP-07"]) > sum(slips["SUP-02"])


def test_evidence_round_trip(seeded: Session) -> None:
    from contextlib import nullcontext

    for store in (MemoryEvidenceStore(), DbEvidenceStore(lambda: nullcontext(seeded))):
        first = store.add("run-1", "plan", "optimizer v1", {"a": 1}, {"cost": 5})
        second = store.add("run-1", "plan", "optimizer v1", {"a": 1}, {"cost": 6})
        assert store.get(first).payload == {"cost": 5}
        assert store.get(first).inputs_hash == store.get(second).inputs_hash
        assert [e.id for e in store.list("run-1")] == [first, second]
        with pytest.raises(KeyError):
            store.get("ev-nope")


def add_order(session: Session, po_id: str, offer: SupplierOffer, qty: int, **fields: str) -> None:
    session.add(m.PurchaseOrder(id=po_id, supplier_id=offer.supplier_id, order_date=AS_OF,
                                due_date=AS_OF, **fields))
    session.flush()
    session.add(m.PurchaseOrderLine(po_id=po_id, product_id=offer.product_id, warehouse_id="WH-1",
                                    qty=qty, unit_price_cents=offer.unit_price_cents))
    session.flush()


def test_open_recovery_orders_use_up_supplier_capacity(
    seeded: Session, forecast_model: ForecastModel
) -> None:
    def capacity(offer: SupplierOffer) -> int:
        inp = load_planning_input(seeded, DEMO, forecast_model)
        return next(o.capacity_units for o in inp.offers
                    if (o.supplier_id, o.product_id) == (offer.supplier_id, offer.product_id))

    offer = load_planning_input(seeded, DEMO, forecast_model).offers[0]
    full = offer.capacity_units
    add_order(seeded, "PO-900001", offer, 7, kind="recovery", status="open")
    assert capacity(offer) == full - 7
    add_order(seeded, "PO-900002", offer, 5, kind="regular", status="open")
    add_order(seeded, "PO-900003", offer, 5, kind="recovery", status="received")
    assert capacity(offer) == full - 7
    add_order(seeded, "PO-900004", offer, full, kind="recovery", status="open")
    assert capacity(offer) == 0
