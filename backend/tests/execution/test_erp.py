from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from supplychainx.data.generate import DEMO
from supplychainx.db import models as m
from supplychainx.db.repository import load_planning_input
from supplychainx.domain import Plan, PlanningInput, Purchase, SolveStatus, Strategy, Transfer
from supplychainx.execution.erp import (
    NotApprovable,
    ReasonRequired,
    Stale,
    approve,
    execute,
    snapshot_hash,
    verify,
)
from supplychainx.forecasting.model import ForecastModel


@pytest.fixture
def current(seeded: Session, forecast_model: ForecastModel):
    return lambda: load_planning_input(seeded, DEMO, forecast_model)


def plan_for(inp: PlanningInput, strategy: Strategy) -> Plan:
    offer = next(o for o in inp.offers if o.product_id == "SKU-001")
    purchases = [Purchase(supplier_id=offer.supplier_id, product_id="SKU-001", warehouse_id="WH-1",
                          qty=40, arrival_day=7)]
    transfers = [Transfer(product_id="SKU-001", from_warehouse_id="WH-5", to_warehouse_id="WH-1", qty=20,
                          dispatch_day=0, arrival_day=2)]
    if strategy is Strategy.WAIT:
        purchases, transfers = [], []
    return Plan(strategy=strategy, status=SolveStatus.OPTIMAL, purchases=purchases, transfers=transfers,
                meets_target=True)


def make_run(
    session: Session, inp: PlanningInput, run_id: str = "run-1", verdict: str = "pass",
    status: str = "optimal", recommended: Strategy = Strategy.COMBINED, service: float = 0.99,
) -> dict[Strategy, str]:
    strategies: dict[str, Any] = {}
    hashes = {}
    for strategy in (Strategy.COMBINED, Strategy.WAIT):
        plan = plan_for(inp, strategy).model_copy(update={"status": SolveStatus(status)})
        hashes[strategy] = snapshot_hash(inp, plan)
        strategies[strategy.value] = {
            "plan": plan.model_dump(mode="json"), "verdict": verdict, "snapshot_hash": hashes[strategy],
            "sim": {"service_by_product": {"SKU-001": service}},
        }
    session.add(m.AgentRun(id=run_id, state="awaiting_approval", created_by="planner", detail={
        "strategies": strategies, "service_target": 0.95,
        "recommendation": {"strategy": recommended.value, "meets_target": True},
    }))
    session.flush()
    return hashes


def count(session: Session, model: type[m.Base], *where: Any) -> int:
    return session.scalar(select(func.count()).select_from(model).where(*where)) or 0


def created(session: Session) -> tuple[int, int]:
    return (count(session, m.PurchaseOrder, m.PurchaseOrder.kind == "recovery"),
            count(session, m.TransferOrder))


def approve_it(session: Session, current, hashes, strategy=Strategy.COMBINED, run_id="run-1", reason=None):
    return approve(session, run_id, strategy, "ana", reason, hashes[strategy], current)


def test_approval_then_execution_creates_orders_and_audits(seeded: Session, current) -> None:
    hashes = make_run(seeded, current())
    approval = approve_it(seeded, current, hashes)
    assert created(seeded) == (0, 0)
    result = execute(seeded, approval.id)
    assert (len(result.purchase_order_ids), len(result.transfer_order_ids)) == (1, 1)
    assert created(seeded) == (1, 1) and count(seeded, m.Shipment) == 2
    assert verify(seeded, approval.id).matches
    assert {a.action for a in seeded.scalars(select(m.AuditLog))} == {"approve", "execute"}


def test_double_execute_creates_one_set_of_orders(seeded: Session, current) -> None:
    hashes = make_run(seeded, current())
    approval = approve_it(seeded, current, hashes)
    first = execute(seeded, approval.id)
    assert approve_it(seeded, current, hashes).id == approval.id
    assert execute(seeded, approval.id) == first and created(seeded) == (1, 1)


def test_execute_needs_an_approval(seeded: Session) -> None:
    with pytest.raises(NotApprovable):
        execute(seeded, 999)


def test_stock_change_makes_the_approval_stale(seeded: Session, current) -> None:
    hashes = make_run(seeded, current())
    row = seeded.scalars(select(m.Inventory).where(
        m.Inventory.product_id == "SKU-001", m.Inventory.warehouse_id == "WH-5")).one()
    row.qty -= 1
    seeded.flush()
    with pytest.raises(Stale):
        approve_it(seeded, current, hashes)


def test_second_run_using_the_same_surplus_is_stale(seeded: Session, current) -> None:
    first = make_run(seeded, current(), "run-1")
    second = make_run(seeded, current(), "run-2")
    execute(seeded, approve_it(seeded, current, first).id)
    with pytest.raises(Stale):
        approve_it(seeded, current, second, run_id="run-2")


def test_a_hash_the_user_did_not_see_is_stale(seeded: Session, current) -> None:
    make_run(seeded, current())
    with pytest.raises(Stale):
        approve(seeded, "run-1", Strategy.COMBINED, "ana", None, "other", current)


@pytest.mark.parametrize("verdict,status", [("block", "optimal"), ("unreviewed", "optimal"),
                                            ("pass", "timeout")])
def test_blocked_unreviewed_or_unsolved_is_not_approvable(
    seeded: Session, current, verdict: str, status: str
) -> None:
    hashes = make_run(seeded, current(), verdict=verdict, status=status)
    with pytest.raises(NotApprovable):
        approve_it(seeded, current, hashes)


@pytest.mark.parametrize("strategy,service", [(Strategy.WAIT, 0.99), (Strategy.COMBINED, 0.5)])
def test_non_recommended_or_missing_target_needs_a_reason(
    seeded: Session, current, strategy: Strategy, service: float
) -> None:
    hashes = make_run(seeded, current(), service=service)
    with pytest.raises(ReasonRequired):
        approve_it(seeded, current, hashes, strategy, reason="  ")
    assert approve_it(seeded, current, hashes, strategy, reason="budget freeze").reason == "budget freeze"


def test_approving_wait_creates_no_orders(seeded: Session, current) -> None:
    hashes = make_run(seeded, current(), recommended=Strategy.WAIT)
    execute(seeded, approve_it(seeded, current, hashes, Strategy.WAIT).id)
    assert created(seeded) == (0, 0)


def test_failure_midway_creates_nothing(seeded: Session, current, monkeypatch) -> None:
    from supplychainx.execution import erp

    hashes = make_run(seeded, current())
    approval = approve_it(seeded, current, hashes)
    monkeypatch.setattr(erp, "_create_transfers", lambda *a: (_ for _ in ()).throw(RuntimeError("x")))
    with pytest.raises(RuntimeError), seeded.begin_nested():
        execute(seeded, approval.id)
    assert created(seeded) == (0, 0)


def test_verify_reports_a_tampered_order(seeded: Session, current) -> None:
    hashes = make_run(seeded, current())
    approval = approve_it(seeded, current, hashes)
    execute(seeded, approval.id)
    seeded.scalars(select(m.TransferOrder)).one().qty = 1
    seeded.flush()
    result = verify(seeded, approval.id)
    assert not result.matches and result.differences
