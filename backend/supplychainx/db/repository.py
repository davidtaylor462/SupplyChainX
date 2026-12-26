import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from supplychainx.analysis.impact import safety_stock
from supplychainx.data.generate import AS_OF
from supplychainx.db import models as m
from supplychainx.domain import (
    BookedLine,
    CostConfig,
    Disruption,
    Lane,
    OpenPOLine,
    PlanningInput,
    Product,
    Stock,
    SupplierOffer,
    Warehouse,
)
from supplychainx.forecasting.model import ForecastModel

DAYS_AFTER_ARRIVAL = 14


class UnknownReference(ValueError):
    def __init__(self, field: str, value: str) -> None:
        super().__init__(f"unknown {field}: {value or 'none given'}")
        self.field, self.value = field, value


class OrderNotOpen(ValueError):
    def __init__(self, po_id: str) -> None:
        super().__init__(f"order {po_id} is not open")
        self.po_id = po_id


def load_history(session: Session, product_ids: list[str] | None = None) -> pd.DataFrame:
    query = select(
        m.DemandHistory.day.label("date"), m.DemandHistory.product_id, m.DemandHistory.warehouse_id,
        m.DemandHistory.qty, m.DemandHistory.price_cents, m.DemandHistory.promo,
    )
    if product_ids is not None:
        query = query.where(m.DemandHistory.product_id.in_(product_ids))
    return pd.DataFrame(session.execute(query).all(), columns=list(query.selected_columns.keys()))


def load_lead_slips(session: Session) -> dict[str, list[int]]:
    slips: dict[str, list[int]] = {}
    for row in session.scalars(select(m.SupplierPerformance).order_by(m.SupplierPerformance.id)):
        slips.setdefault(row.supplier_id, []).append(max((row.actual_date - row.promised_date).days, 0))
    return slips


def load_ordered_capacity(session: Session) -> dict[tuple[str, str], int]:
    """Units already on open recovery orders, per supplier and product. They use up its capacity."""
    rows = session.execute(
        select(m.PurchaseOrder.supplier_id, m.PurchaseOrderLine.product_id,
               func.sum(m.PurchaseOrderLine.qty))
        .join(m.PurchaseOrderLine, m.PurchaseOrderLine.po_id == m.PurchaseOrder.id)
        .where(m.PurchaseOrder.kind == "recovery", m.PurchaseOrder.status == "open")
        .group_by(m.PurchaseOrder.supplier_id, m.PurchaseOrderLine.product_id)
    )
    return {(supplier, product): int(qty) for supplier, product, qty in rows}


def check_disruption(session: Session, disruption: Disruption) -> None:
    if session.get(m.Supplier, disruption.supplier_id) is None:
        raise UnknownReference("supplier_id", disruption.supplier_id)
    if not disruption.po_ids:
        raise UnknownReference("po_ids", "")
    for po_id in disruption.po_ids:
        order = session.get(m.PurchaseOrder, po_id)
        if order is None or order.supplier_id != disruption.supplier_id:
            raise UnknownReference("po_id", po_id)
        if order.status != "open":
            raise OrderNotOpen(po_id)


def load_planning_input(
    session: Session,
    disruption: Disruption,
    model: ForecastModel,
    excluded: list[str] | None = None,
    target: float = 0.95,
    costs: CostConfig | None = None,
) -> PlanningInput:
    """Everything the engines need, for the products on the delayed orders only."""
    check_disruption(session, disruption)
    costs = costs or CostConfig()
    product_ids = sorted(set(session.scalars(
        select(m.PurchaseOrderLine.product_id).where(m.PurchaseOrderLine.po_id.in_(disruption.po_ids))
    )))

    open_lines = session.execute(
        select(m.PurchaseOrderLine, m.PurchaseOrder)
        .join(m.PurchaseOrder, m.PurchaseOrder.id == m.PurchaseOrderLine.po_id)
        .where(m.PurchaseOrder.status == "open", m.PurchaseOrderLine.product_id.in_(product_ids))
        .order_by(m.PurchaseOrderLine.id)
    ).all()
    open_pos, delayed_days = [], []
    for line, order in open_lines:
        due = max((order.due_date - AS_OF).days, 0)
        if order.id in disruption.po_ids:
            due += disruption.delay_days
            delayed_days.append(due)
        open_pos.append(OpenPOLine(
            po_id=order.id, supplier_id=order.supplier_id, product_id=line.product_id,
            warehouse_id=line.warehouse_id, qty=line.qty, due_day=due,
        ))
    horizon = max(delayed_days) + DAYS_AFTER_ARRIVAL

    stock = {
        (r.product_id, r.warehouse_id): r.qty
        for r in session.scalars(select(m.Inventory).where(m.Inventory.product_id.in_(product_ids)))
    }
    transfers = session.scalars(select(m.TransferOrder).where(
        m.TransferOrder.status == "open", m.TransferOrder.product_id.in_(product_ids)
    ).order_by(m.TransferOrder.id))
    for t in transfers:  # promised stock is no longer the donor's to give
        key = (t.product_id, t.from_warehouse_id)
        stock[key] = max(stock.get(key, 0) - t.qty, 0)
        open_pos.append(OpenPOLine(
            po_id=t.id, supplier_id=t.from_warehouse_id, product_id=t.product_id,
            warehouse_id=t.to_warehouse_id, qty=t.qty, due_day=max((t.arrival_date - AS_OF).days, 0),
        ))

    other_stock: dict[str, int] = dict(session.execute(
        select(m.Inventory.warehouse_id, func.sum(m.Inventory.qty))
        .where(m.Inventory.product_id.not_in(product_ids))
        .group_by(m.Inventory.warehouse_id)
    ).all())

    demand = model.forecast(load_history(session, product_ids), horizon)
    ordered = load_ordered_capacity(session)
    booked_rows = session.execute(
        select(m.CustomerOrderLine, m.CustomerOrder)
        .join(m.CustomerOrder, m.CustomerOrder.id == m.CustomerOrderLine.order_id)
        .where(m.CustomerOrder.status == "open", m.CustomerOrderLine.product_id.in_(product_ids))
        .order_by(m.CustomerOrderLine.id)
    ).all()

    return PlanningInput(
        as_of=AS_OF,
        horizon_days=horizon,
        products=[
            Product(id=p.id, category=p.category, unit_price_cents=p.unit_price_cents,
                    unit_margin_cents=p.unit_margin_cents)
            for p in session.scalars(
                select(m.Product).where(m.Product.id.in_(product_ids)).order_by(m.Product.id))
        ],
        warehouses=[
            Warehouse(id=w.id, name=w.name,
                      capacity_units=max(w.capacity_units - int(other_stock.get(w.id, 0)), 0))
            for w in session.scalars(select(m.Warehouse).order_by(m.Warehouse.id))
        ],
        offers=[
            SupplierOffer(
                supplier_id=o.supplier_id, product_id=o.product_id, unit_price_cents=o.unit_price_cents,
                capacity_units=max(o.capacity_units - ordered.get((o.supplier_id, o.product_id), 0), 0),
                min_order_qty=o.min_order_qty,
                lead_time_days=o.lead_time_days,
            )
            for o in session.scalars(
                select(m.SupplierProduct)
                .where(m.SupplierProduct.product_id.in_(product_ids),
                       m.SupplierProduct.supplier_id != disruption.supplier_id)
                .order_by(m.SupplierProduct.supplier_id, m.SupplierProduct.product_id))
        ],
        lanes=[
            Lane(origin_id=x.origin_id, dest_warehouse_id=x.dest_warehouse_id,
                 cost_cents_per_unit=x.cost_cents_per_unit, transit_days=x.transit_days)
            for x in session.scalars(select(m.TransportLane).order_by(
                m.TransportLane.origin_id, m.TransportLane.dest_warehouse_id))
        ],
        on_hand=[Stock(product_id=p, warehouse_id=w, qty=q) for (p, w), q in sorted(stock.items())],
        open_pos=open_pos,
        demand=demand,
        booked=[
            BookedLine(order_line_id=line.id, product_id=line.product_id, warehouse_id=order.warehouse_id,
                       day=(order.due_date - AS_OF).days, qty=line.qty)
            for line, order in booked_rows
            if 0 <= (order.due_date - AS_OF).days < horizon
        ],
        safety_stock=safety_stock(demand, costs.safety_z),
        service_target=target,
        excluded_supplier_ids=excluded or [],
    )
