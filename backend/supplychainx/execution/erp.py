"""The only code that creates orders, and only from a recorded approval.

Call approve() and execute() in one transaction: the advisory lock they take is held until it ends,
so two approvals cannot spend the same stock.
"""

from collections.abc import Callable
from datetime import timedelta

from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from supplychainx.data.generate import AS_OF
from supplychainx.db import models as m
from supplychainx.domain import Plan, PlanningInput, Strategy
from supplychainx.evidence import digest

_LOCK_KEY = 7_220_001
APPROVABLE_VERDICTS = ("pass", "concerns")


class Stale(Exception):
    pass


class NotApprovable(Exception):
    pass


class ReasonRequired(Exception):
    pass


class ExecutionResult(BaseModel):
    purchase_order_ids: list[str]
    transfer_order_ids: list[str]


class Verification(BaseModel):
    matches: bool
    differences: list[str]


def snapshot_hash(inp: PlanningInput, plan: Plan) -> str:
    return digest({"input": inp.model_dump(mode="json"), "plan": plan.model_dump(mode="json")})


def _lock(session: Session) -> None:
    session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _LOCK_KEY})


def approve(
    session: Session,
    run_id: str,
    strategy: Strategy,
    user: str,
    reason: str | None,
    expected_hash: str,
    current_input: Callable[[], PlanningInput],
) -> m.Approval:
    _lock(session)
    key = f"{run_id}:{expected_hash}"
    existing = session.scalars(select(m.Approval).where(m.Approval.idempotency_key == key)).first()
    if existing:
        return existing

    run = session.get(m.AgentRun, run_id)
    data = (run.detail.get("strategies") or {}).get(strategy.value) if run else None
    if run is None or data is None:
        raise NotApprovable("there is no such strategy on this run")
    plan = Plan.model_validate(data["plan"])
    if not plan.solved:
        raise NotApprovable("this strategy has no solution")
    if data["verdict"] not in APPROVABLE_VERDICTS:
        raise NotApprovable(f"the critic's verdict is {data['verdict']}")

    reason = (reason or "").strip() or None
    recommended = run.detail["recommendation"]["strategy"]
    target = run.detail["service_target"]
    misses = any(v < target for v in data["sim"]["service_by_product"].values())
    if reason is None and (strategy.value != recommended or misses):
        raise ReasonRequired("give a reason for a strategy that is not recommended or misses the target")

    if expected_hash != data["snapshot_hash"] or snapshot_hash(current_input(), plan) != expected_hash:
        raise Stale("stock or orders changed since this plan was calculated")

    approval = m.Approval(
        run_id=run_id, strategy=strategy.value, username=user, reason=reason, plan_hash=expected_hash,
        idempotency_key=key, plan=data["plan"],
    )
    session.add(approval)
    session.add(m.AuditLog(actor=user, action="approve", detail={
        "run_id": run_id, "strategy": strategy.value, "plan_hash": expected_hash, "reason": reason,
    }))
    session.flush()
    return approval


def _existing_orders(session: Session, approval_id: int) -> ExecutionResult:
    return ExecutionResult(
        purchase_order_ids=list(session.scalars(select(m.PurchaseOrder.id)
                                .where(m.PurchaseOrder.approval_id == approval_id)
                                .order_by(m.PurchaseOrder.id))),
        transfer_order_ids=list(session.scalars(select(m.TransferOrder.id)
                                .where(m.TransferOrder.approval_id == approval_id)
                                .order_by(m.TransferOrder.id))),
    )


def _create_purchases(session: Session, approval: m.Approval, plan: Plan) -> None:
    groups = sorted({(p.supplier_id, p.arrival_day) for p in plan.purchases})
    for n, (supplier, day) in enumerate(groups, start=1):
        po_id = f"PO-{approval.id * 100 + n:06d}"
        due = AS_OF + timedelta(days=day)
        session.add(m.PurchaseOrder(id=po_id, supplier_id=supplier, order_date=AS_OF, due_date=due,
                                    status="open", kind="recovery", approval_id=approval.id))
        session.flush()
        for p in plan.purchases:
            if (p.supplier_id, p.arrival_day) == (supplier, day):
                offer = session.get_one(m.SupplierProduct, (supplier, p.product_id))
                session.add(m.PurchaseOrderLine(po_id=po_id, product_id=p.product_id,
                                                warehouse_id=p.warehouse_id, qty=p.qty,
                                                unit_price_cents=offer.unit_price_cents))
        session.add(m.Shipment(po_id=po_id, status="ordered", expected_date=due))


def _create_transfers(session: Session, approval: m.Approval, plan: Plan) -> None:
    for n, t in enumerate(plan.transfers, start=1):
        stock = session.scalars(select(m.Inventory.qty).where(
            m.Inventory.product_id == t.product_id,
            m.Inventory.warehouse_id == t.from_warehouse_id)).first() or 0
        reserved = session.scalar(select(func.coalesce(func.sum(m.TransferOrder.qty), 0)).where(
            m.TransferOrder.status == "open", m.TransferOrder.product_id == t.product_id,
            m.TransferOrder.from_warehouse_id == t.from_warehouse_id,
            m.TransferOrder.approval_id != approval.id))
        planned = sum(x.qty for x in plan.transfers
                      if (x.product_id, x.from_warehouse_id) == (t.product_id, t.from_warehouse_id))
        arriving = session.scalar(select(func.coalesce(func.sum(m.PurchaseOrderLine.qty), 0))
                                  .join(m.PurchaseOrder, m.PurchaseOrder.id == m.PurchaseOrderLine.po_id)
                                  .where(m.PurchaseOrder.status == "open",
                                         m.PurchaseOrderLine.product_id == t.product_id,
                                         m.PurchaseOrderLine.warehouse_id == t.from_warehouse_id))
        if planned > stock + int(arriving or 0) - int(reserved or 0):
            raise Stale(f"{t.from_warehouse_id} no longer has enough {t.product_id}")
        to_id = f"TO-{approval.id * 1000 + n:07d}"
        arrival = AS_OF + timedelta(days=t.arrival_day)
        session.add(m.TransferOrder(
            id=to_id, product_id=t.product_id, from_warehouse_id=t.from_warehouse_id,
            to_warehouse_id=t.to_warehouse_id, qty=t.qty,
            dispatch_date=AS_OF + timedelta(days=t.dispatch_day), arrival_date=arrival,
            status="open", approval_id=approval.id,
        ))
        session.flush()
        session.add(m.Shipment(transfer_id=to_id, status="ordered", expected_date=arrival))


def execute(session: Session, approval_id: int) -> ExecutionResult:
    _lock(session)
    approval = session.get(m.Approval, approval_id)
    if approval is None:
        raise NotApprovable("no such approval")
    if approval.executed_at is None:
        plan = Plan.model_validate(approval.plan)
        _create_purchases(session, approval, plan)
        _create_transfers(session, approval, plan)
        approval.executed_at = session.scalar(select(func.localtimestamp()))
        session.flush()
        result = _existing_orders(session, approval_id)
        session.add(m.AuditLog(actor=approval.username, action="execute", detail={
            "run_id": approval.run_id, "approval_id": approval_id, **result.model_dump(),
        }))
        session.flush()
    return _existing_orders(session, approval_id)


def verify(session: Session, approval_id: int) -> Verification:
    """Read the orders back and compare them with what was approved."""
    approval = session.get_one(m.Approval, approval_id)
    plan = Plan.model_validate(approval.plan)
    wanted = sorted(
        [("buy", p.supplier_id, p.product_id, p.warehouse_id, p.qty) for p in plan.purchases]
        + [("move", t.from_warehouse_id, t.product_id, t.to_warehouse_id, t.qty) for t in plan.transfers]
    )
    orders = _existing_orders(session, approval_id)
    lines = session.execute(
        select(m.PurchaseOrder.supplier_id, m.PurchaseOrderLine)
        .join(m.PurchaseOrderLine, m.PurchaseOrderLine.po_id == m.PurchaseOrder.id)
        .where(m.PurchaseOrder.id.in_(orders.purchase_order_ids))
    ).all()
    moves = session.scalars(
        select(m.TransferOrder).where(m.TransferOrder.approval_id == approval_id))
    found = sorted(
        [("buy", supplier, x.product_id, x.warehouse_id, x.qty) for supplier, x in lines]
        + [("move", t.from_warehouse_id, t.product_id, t.to_warehouse_id, t.qty) for t in moves]
    )
    differences = [f"missing: {x}" for x in wanted if x not in found]
    differences += [f"unexpected: {x}" for x in found if x not in wanted]
    return Verification(matches=not differences, differences=differences)
