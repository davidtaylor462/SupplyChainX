"""Read-only tools. Each result is stored as evidence so that claims can be traced."""

import json
from collections.abc import Callable
from typing import Any

from anthropic import beta_tool
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from supplychainx.db import models as m
from supplychainx.db.repository import load_ordered_capacity
from supplychainx.evidence import EvidenceStore, Sessions


class ReadTools:
    def __init__(self, sessions: Sessions, evidence: EvidenceStore, run_id: str) -> None:
        self.sessions, self.evidence, self.run_id = sessions, evidence, run_id

    def read[R](self, query: Callable[[Session], R]) -> R:
        """Run a query in a read-only transaction scope."""
        with self.sessions() as session:
            scope = session.begin_nested()
            try:
                session.execute(text("SET LOCAL transaction_read_only = on"))
                return query(session)
            finally:
                scope.rollback()

    def _result(self, kind: str, inputs: dict[str, Any], payload: dict[str, Any]) -> str:
        evidence_id = self.evidence.add(self.run_id, kind, "database query", inputs, payload)
        return json.dumps({"evidence_id": evidence_id, **payload}, default=str)

    def all(self) -> list[Any]:
        @beta_tool
        def supplier_profile(supplier_id: str) -> str:
            """Name and account notes of a supplier.

            Args:
                supplier_id: for example SUP-07.
            """
            def query(s: Session) -> dict[str, Any]:
                supplier = s.get_one(m.Supplier, supplier_id)
                return {"supplier_id": supplier_id, "name": supplier.name, "notes": supplier.notes}

            return self._result("supplier_profile", {"supplier_id": supplier_id}, self.read(query))

        @beta_tool
        def delivery_history(supplier_id: str) -> str:
            """How reliably a supplier has delivered over the past year.

            Args:
                supplier_id: for example SUP-07.
            """
            def query(s: Session) -> dict[str, Any]:
                rows = s.scalars(select(m.SupplierPerformance).where(
                    m.SupplierPerformance.supplier_id == supplier_id)).all()
                slips = [max((r.actual_date - r.promised_date).days, 0) for r in rows]
                ordered = sum(r.qty_ordered for r in rows)
                return {
                    "supplier_id": supplier_id,
                    "deliveries": len(rows),
                    "late_share": round(sum(x > 0 for x in slips) / len(slips), 3) if slips else None,
                    "average_days_late": round(sum(slips) / len(slips), 2) if slips else None,
                    "worst_days_late": max(slips, default=None),
                    "fill_rate": round(sum(r.qty_received for r in rows) / ordered, 3) if ordered else None,
                }

            return self._result("delivery_history", {"supplier_id": supplier_id}, self.read(query))

        @beta_tool
        def price_and_capacity(supplier_id: str) -> str:
            """Prices, remaining capacity, minimum orders and lead times a supplier offers.

            Args:
                supplier_id: for example SUP-07.
            """
            def query(s: Session) -> dict[str, Any]:
                rows = s.execute(
                    select(m.SupplierProduct, m.Product.unit_price_cents)
                    .join(m.Product, m.Product.id == m.SupplierProduct.product_id)
                    .where(m.SupplierProduct.supplier_id == supplier_id)
                    .order_by(m.SupplierProduct.product_id)
                ).all()
                ordered = load_ordered_capacity(s)
                return {"supplier_id": supplier_id, "offers": [
                    {"product_id": o.product_id, "unit_price_cents": o.unit_price_cents,
                     "usual_price_cents": usual,
                     "capacity_units": max(o.capacity_units - ordered.get((supplier_id, o.product_id), 0), 0),
                     "min_order_qty": o.min_order_qty, "lead_time_days": o.lead_time_days}
                    for o, usual in rows
                ]}

            return self._result("price_and_capacity", {"supplier_id": supplier_id}, self.read(query))

        @beta_tool
        def query_inventory(product_id: str) -> str:
            """Current stock of a product in every warehouse.

            Args:
                product_id: for example SKU-001.
            """
            def query(s: Session) -> dict[str, Any]:
                rows = s.scalars(select(m.Inventory).where(m.Inventory.product_id == product_id)
                                 .order_by(m.Inventory.warehouse_id))
                return {"product_id": product_id, "stock": {r.warehouse_id: r.qty for r in rows}}

            return self._result("inventory", {"product_id": product_id}, self.read(query))

        @beta_tool
        def evidence_lookup(evidence_id: str) -> str:
            """Fetch a stored evidence record.

            Args:
                evidence_id: for example ev-1a2b3c4d5e.
            """
            record = self.evidence.get(evidence_id)
            if record.run_id != self.run_id:
                raise KeyError(evidence_id)
            return record.model_dump_json()

        return [supplier_profile, delivery_history, price_and_capacity, query_inventory, evidence_lookup]
