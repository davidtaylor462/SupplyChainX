from datetime import date, timedelta

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import Integer, func, select

from supplychainx.api.auth import Identity, require_role
from supplychainx.data.generate import AS_OF
from supplychainx.db import models as m

router = APIRouter()
AT_RISK_DAYS = 14


class InventoryRisk(BaseModel):
    product_id: str
    warehouse_id: str
    qty: int
    daily_demand: float
    days_of_cover: float


class SupplierOut(BaseModel):
    id: str
    name: str
    notes: str
    late_share: float


class OrderOut(BaseModel):
    id: str
    supplier_id: str
    due_date: date
    kind: str
    products: int


@router.get("/inventory")
def inventory(request: Request, _: Identity = Depends(require_role("viewer"))) -> list[InventoryRisk]:
    """Stock lines with less than two weeks of cover, judged on the last eight weeks of sales."""
    since = AS_OF - timedelta(days=56)
    sales = (
        select(m.DemandHistory.product_id, m.DemandHistory.warehouse_id,
               (func.sum(m.DemandHistory.qty) / 56.0).label("daily"))
        .where(m.DemandHistory.day >= since)
        .group_by(m.DemandHistory.product_id, m.DemandHistory.warehouse_id)
        .subquery()
    )
    cover = m.Inventory.qty / func.nullif(sales.c.daily, 0)
    query = (
        select(m.Inventory.product_id, m.Inventory.warehouse_id, m.Inventory.qty, sales.c.daily, cover)
        .join(sales, (sales.c.product_id == m.Inventory.product_id)
              & (sales.c.warehouse_id == m.Inventory.warehouse_id))
        .where(cover < AT_RISK_DAYS)
        .order_by(cover)
        .limit(100)
    )
    with request.app.state.deps.sessions() as session:
        return [
            InventoryRisk(product_id=p, warehouse_id=w, qty=q, daily_demand=round(float(d), 1),
                          days_of_cover=round(float(c), 1))
            for p, w, q, d, c in session.execute(query)
        ]


@router.get("/suppliers")
def suppliers(request: Request, _: Identity = Depends(require_role("viewer"))) -> list[SupplierOut]:
    late = func.avg((m.SupplierPerformance.actual_date > m.SupplierPerformance.promised_date)
                    .cast(Integer))
    query = (
        select(m.Supplier.id, m.Supplier.name, m.Supplier.notes, late)
        .outerjoin(m.SupplierPerformance, m.SupplierPerformance.supplier_id == m.Supplier.id)
        .group_by(m.Supplier.id)
        .order_by(m.Supplier.id)
    )
    with request.app.state.deps.sessions() as session:
        return [SupplierOut(id=i, name=n, notes=t, late_share=round(float(x or 0), 3))
                for i, n, t, x in session.execute(query)]


@router.get("/orders")
def orders(request: Request, _: Identity = Depends(require_role("viewer"))) -> list[OrderOut]:
    query = (
        select(m.PurchaseOrder.id, m.PurchaseOrder.supplier_id, m.PurchaseOrder.due_date,
               m.PurchaseOrder.kind, func.count(func.distinct(m.PurchaseOrderLine.product_id)))
        .join(m.PurchaseOrderLine, m.PurchaseOrderLine.po_id == m.PurchaseOrder.id)
        .where(m.PurchaseOrder.status == "open")
        .group_by(m.PurchaseOrder.id)
        .order_by(m.PurchaseOrder.id)
    )
    with request.app.state.deps.sessions() as session:
        return [OrderOut(id=i, supplier_id=s, due_date=d, kind=k, products=n)
                for i, s, d, k, n in session.execute(query)]
