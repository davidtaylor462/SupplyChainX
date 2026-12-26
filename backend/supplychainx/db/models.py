from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, CheckConstraint, ForeignKey, Identity, String, UniqueConstraint, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON}


def _fk(target: str, **kw: Any) -> Mapped[Any]:
    return mapped_column(ForeignKey(target), **kw)


def _now() -> Mapped[datetime]:
    return mapped_column(server_default=func.now())


RUN_STATES = (
    "awaiting_confirmation", "running", "awaiting_approval", "needs_attention",
    "executing", "completed", "rejected", "failed",
)


class Product(Base):
    __tablename__ = "products"
    id: Mapped[str] = mapped_column(primary_key=True)
    category: Mapped[str]
    unit_price_cents: Mapped[int]
    unit_margin_cents: Mapped[int]


class Supplier(Base):
    __tablename__ = "suppliers"
    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    notes: Mapped[str] = mapped_column(default="")


class Warehouse(Base):
    __tablename__ = "warehouses"
    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    capacity_units: Mapped[int]


class SupplierProduct(Base):
    __tablename__ = "supplier_products"
    supplier_id: Mapped[str] = _fk("suppliers.id", primary_key=True)
    product_id: Mapped[str] = _fk("products.id", primary_key=True)
    unit_price_cents: Mapped[int]
    capacity_units: Mapped[int]
    min_order_qty: Mapped[int]
    lead_time_days: Mapped[int]


class TransportLane(Base):
    __tablename__ = "transport_lanes"
    origin_id: Mapped[str] = mapped_column(primary_key=True)
    dest_warehouse_id: Mapped[str] = _fk("warehouses.id", primary_key=True)
    cost_cents_per_unit: Mapped[int]
    transit_days: Mapped[int]


class Inventory(Base):
    __tablename__ = "inventory"
    __table_args__ = (
        UniqueConstraint("product_id", "warehouse_id"),
        CheckConstraint("qty >= 0", name="inventory_qty_non_negative"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[str] = _fk("products.id")
    warehouse_id: Mapped[str] = _fk("warehouses.id")
    qty: Mapped[int]


class InventoryMovement(Base):
    __tablename__ = "inventory_movements"
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[str] = _fk("products.id")
    warehouse_id: Mapped[str] = _fk("warehouses.id")
    day: Mapped[date]
    qty: Mapped[int]
    kind: Mapped[str]


class CustomerOrder(Base):
    __tablename__ = "customer_orders"
    id: Mapped[str] = mapped_column(primary_key=True)
    warehouse_id: Mapped[str] = _fk("warehouses.id")
    due_date: Mapped[date]
    status: Mapped[str] = mapped_column(default="open")


class CustomerOrderLine(Base):
    __tablename__ = "customer_order_lines"
    id: Mapped[str] = mapped_column(primary_key=True)
    order_id: Mapped[str] = _fk("customer_orders.id")
    product_id: Mapped[str] = _fk("products.id")
    qty: Mapped[int]


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"
    id: Mapped[str] = mapped_column(primary_key=True)
    supplier_id: Mapped[str] = _fk("suppliers.id")
    order_date: Mapped[date]
    due_date: Mapped[date]
    status: Mapped[str] = mapped_column(default="open")  # open | received
    kind: Mapped[str] = mapped_column(default="regular")  # regular | recovery
    approval_id: Mapped[int | None] = _fk("approvals.id", default=None)


class PurchaseOrderLine(Base):
    __tablename__ = "purchase_order_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    po_id: Mapped[str] = _fk("purchase_orders.id")
    product_id: Mapped[str] = _fk("products.id")
    warehouse_id: Mapped[str] = _fk("warehouses.id")
    qty: Mapped[int]
    unit_price_cents: Mapped[int]


class TransferOrder(Base):
    __tablename__ = "transfer_orders"
    id: Mapped[str] = mapped_column(primary_key=True)
    product_id: Mapped[str] = _fk("products.id")
    from_warehouse_id: Mapped[str] = _fk("warehouses.id")
    to_warehouse_id: Mapped[str] = _fk("warehouses.id")
    qty: Mapped[int]
    dispatch_date: Mapped[date]
    arrival_date: Mapped[date]
    status: Mapped[str] = mapped_column(default="open")
    approval_id: Mapped[int | None] = _fk("approvals.id", default=None)


class Shipment(Base):
    __tablename__ = "shipments"
    id: Mapped[int] = mapped_column(primary_key=True)
    po_id: Mapped[str | None] = _fk("purchase_orders.id", default=None)
    transfer_id: Mapped[str | None] = _fk("transfer_orders.id", default=None)
    status: Mapped[str]
    expected_date: Mapped[date]


class ShipmentEvent(Base):
    __tablename__ = "shipment_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    shipment_id: Mapped[int] = _fk("shipments.id")
    day: Mapped[date]
    kind: Mapped[str]


class DemandHistory(Base):
    __tablename__ = "demand_history"
    product_id: Mapped[str] = _fk("products.id", primary_key=True)
    warehouse_id: Mapped[str] = _fk("warehouses.id", primary_key=True)
    day: Mapped[date] = mapped_column(primary_key=True)
    qty: Mapped[int]
    price_cents: Mapped[int]
    promo: Mapped[bool]


class SupplierPerformance(Base):
    __tablename__ = "supplier_performance"
    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[str] = _fk("suppliers.id")
    promised_date: Mapped[date]
    actual_date: Mapped[date]
    qty_ordered: Mapped[int]
    qty_received: Mapped[int]


class RiskEvent(Base):
    __tablename__ = "risk_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[str | None] = mapped_column(default=None)
    po_ids: Mapped[list[Any]] = mapped_column(default=list)
    delay_days: Mapped[int | None] = mapped_column(default=None)
    notice: Mapped[str | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = _now()


class AgentRun(Base):
    __tablename__ = "agent_runs"
    __table_args__ = (CheckConstraint(f"state in {RUN_STATES}", name="agent_runs_state"),)
    id: Mapped[str] = mapped_column(primary_key=True)
    state: Mapped[str]
    created_by: Mapped[str]
    flags: Mapped[list[Any]] = mapped_column(default=list)
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = _now()


class AgentStep(Base):
    __tablename__ = "agent_steps"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = _fk("agent_runs.id", index=True)
    seq: Mapped[int]
    name: Mapped[str]
    status: Mapped[str]
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)
    input_tokens: Mapped[int] = mapped_column(default=0)
    output_tokens: Mapped[int] = mapped_column(default=0)
    latency_ms: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = _now()


class EvidenceRow(Base):
    __tablename__ = "evidence"
    id: Mapped[str] = mapped_column(primary_key=True)
    seq: Mapped[int] = mapped_column(Identity(), unique=True)  # now() repeats within a transaction
    run_id: Mapped[str] = mapped_column(String, index=True)
    kind: Mapped[str]
    source: Mapped[str]
    inputs_hash: Mapped[str]
    payload: Mapped[dict[str, Any]]
    created_at: Mapped[datetime] = _now()


class DemandForecast(Base):
    __tablename__ = "demand_forecasts"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(index=True)
    product_id: Mapped[str]
    warehouse_id: Mapped[str]
    mean: Mapped[list[Any]]
    error_std: Mapped[float]


class SimulationRun(Base):
    __tablename__ = "simulation_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(index=True)
    strategy: Mapped[str]
    result: Mapped[dict[str, Any]]


class Decision(Base):
    __tablename__ = "decisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(index=True)
    strategy: Mapped[str | None]
    meets_target: Mapped[bool]
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)


class Approval(Base):
    __tablename__ = "approvals"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(index=True, unique=True)  # one approval per run, ever
    strategy: Mapped[str]
    username: Mapped[str]
    reason: Mapped[str | None]
    plan_hash: Mapped[str]
    idempotency_key: Mapped[str] = mapped_column(unique=True)
    plan: Mapped[dict[str, Any]]
    created_at: Mapped[datetime] = _now()
    executed_at: Mapped[datetime | None] = mapped_column(default=None)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    actor: Mapped[str]
    action: Mapped[str]
    detail: Mapped[dict[str, Any]]
    at: Mapped[datetime] = _now()


class User(Base):
    __tablename__ = "users"
    username: Mapped[str] = mapped_column(primary_key=True)
    role: Mapped[str]
    password_hash: Mapped[str]
