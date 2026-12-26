import pytest
from sqlalchemy import Engine, delete, inspect, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from supplychainx.db.models import AuditLog, Inventory, Product, Warehouse

SPEC_TABLES = {
    "products", "suppliers", "warehouses", "supplier_products", "transport_lanes", "inventory",
    "inventory_movements", "customer_orders", "customer_order_lines", "purchase_orders",
    "purchase_order_lines", "transfer_orders", "shipments", "shipment_events", "demand_history",
    "supplier_performance", "risk_events", "agent_runs", "agent_steps", "evidence", "demand_forecasts",
    "simulation_runs", "decisions", "approvals", "audit_logs", "users",
}


def test_migration_creates_all_spec_tables(engine: Engine) -> None:
    assert set(inspect(engine).get_table_names()) >= SPEC_TABLES


@pytest.mark.parametrize("statement", [delete(AuditLog), update(AuditLog).values(actor="someone")])
def test_audit_log_is_append_only(session: Session, statement) -> None:
    session.add(AuditLog(actor="a", action="x", detail={}))
    session.flush()
    with pytest.raises(DBAPIError):
        session.execute(statement)


def test_inventory_cannot_go_negative(session: Session) -> None:
    session.add(Product(id="P", category="c", unit_price_cents=1, unit_margin_cents=1))
    session.add(Warehouse(id="W", name="w", capacity_units=1))
    session.flush()
    session.add(Inventory(product_id="P", warehouse_id="W", qty=-1))
    with pytest.raises(IntegrityError):
        session.flush()
