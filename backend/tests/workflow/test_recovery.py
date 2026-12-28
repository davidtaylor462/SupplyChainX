"""Failures, restarts and late decisions: what a run can be made to do when things go wrong."""

from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from sqlalchemy import make_url, select, update
from sqlalchemy.exc import IntegrityError

from supplychainx.agents.demo import DemoClient
from supplychainx.data.generate import DEMO
from supplychainx.db import models as m
from supplychainx.domain import Strategy
from supplychainx.workflow import graph
from supplychainx.workflow.graph import Deps
from supplychainx.workflow.runner import Conflict, Decision, DisruptionRequest, Runner

from .test_graph import NOTICE, approve_recommended, count, view


def boom(*_: Any, **__: Any) -> Any:
    raise RuntimeError("boom")


def decision(deps: Deps, run_id: str, name: str) -> Decision:
    detail = view(deps, run_id)[2]
    return Decision(approve=True, strategy=Strategy(name), reason="checked",
                    expected_hash=detail["strategies"][name]["snapshot_hash"])


@pytest.mark.parametrize("broken", ["render", "verdicts"])
def test_a_run_that_failed_before_approval_cannot_be_approved(
    deps: Deps, monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    runner = Runner(deps, InMemorySaver())
    with monkeypatch.context() as patch:
        patch.setattr(graph, broken, boom)
        run_id = runner.start(DisruptionRequest(disruption=DEMO), "pat")
    assert view(deps, run_id)[0] == "failed"
    assert runner.waiting_at(run_id) != "approval"
    with pytest.raises(Conflict):
        runner.decide(run_id, Decision(approve=True, strategy=Strategy.WAIT, expected_hash="x"), "ana")
    assert count(deps, m.Approval) == 0
    runner.retry(run_id)
    state, flags, _ = view(deps, run_id)
    assert (state, flags) == ("awaiting_approval", [])


def test_a_run_that_failed_before_approval_can_be_rejected_for_good(
    deps: Deps, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = Runner(deps, InMemorySaver())
    with monkeypatch.context() as patch:
        patch.setattr(graph, "verdicts", boom)
        run_id = runner.start(DisruptionRequest(disruption=DEMO), "pat")
    runner.decide(run_id, Decision(approve=False, reason="not needed"), "ana")
    assert view(deps, run_id)[0] == "rejected"
    with pytest.raises(Conflict):
        runner.retry(run_id)


def test_once_orders_exist_a_failed_run_can_only_be_finished(
    deps: Deps, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = Runner(deps, InMemorySaver())
    run_id = runner.start(DisruptionRequest(disruption=DEMO), "pat")
    with monkeypatch.context() as patch:
        patch.setattr(graph, "verify", boom)
        approve_recommended(runner, deps, run_id)
    assert view(deps, run_id)[0] == "failed" and count(deps, m.Approval) == 1
    for again in (Decision(approve=False), decision(deps, run_id, "wait")):
        with pytest.raises(Conflict):
            runner.decide(run_id, again, "ana")
    with pytest.raises(IntegrityError), deps.sessions() as session:
        session.add(m.Approval(run_id=run_id, strategy="wait", username="x", plan_hash="h",
                               idempotency_key="second", plan={}))
    runner.retry(run_id)
    state, flags, detail = view(deps, run_id)
    assert state == "completed" and detail["outcome"]["matches_approval"]
    assert "error" not in flags and "execution_failed" not in flags
    with pytest.raises(Conflict):
        runner.rerun_critic(run_id)


def test_a_rejection_keeps_its_reason(deps: Deps) -> None:
    runner = Runner(deps, InMemorySaver())
    run_id = runner.start(DisruptionRequest(disruption=DEMO), "pat")
    runner.decide(run_id, Decision(approve=False, reason="too expensive"), "ana")
    assert view(deps, run_id)[2]["rejection"] == {"by": "ana", "reason": "too expensive"}
    with deps.sessions() as session:
        entry = session.scalars(select(m.AuditLog).where(m.AuditLog.action == "reject")).one()
        assert entry.detail["reason"] == "too expensive"


def test_answers_survive_a_restart_before_their_job_runs(deps: Deps) -> None:
    saver = InMemorySaver()
    lost = Runner(deps, saver, submit=lambda job: None)  # the process dies with the job still queued
    working = Runner(deps, saver)
    confirmed = working.start(DisruptionRequest(notice=NOTICE), "pat")
    lost.confirm(confirmed, DEMO.model_copy(update={"delay_days": 12}))
    rejected = working.start(DisruptionRequest(disruption=DEMO), "pat")
    lost.decide(rejected, Decision(approve=False), "ana")
    Runner(deps, saver).recover()
    state, _, detail = view(deps, confirmed)
    assert state == "awaiting_approval" and detail["disruption"]["delay_days"] == 12
    assert view(deps, rejected)[0] == "rejected"


def test_a_shutdown_leaves_active_runs_to_be_resumed(deps: Deps, db_url: str) -> None:
    url = make_url(db_url).set(drivername="postgresql").render_as_string(hide_password=False)
    options = {"autocommit": True, "row_factory": dict_row, "prepare_threshold": 0}
    pool = ConnectionPool(url, kwargs=options)
    saver = PostgresSaver(pool)  # type: ignore[arg-type]
    saver.setup()
    normal = DemoClient()

    def shut_down(request: dict[str, Any]) -> Any:
        runner.stop()
        pool.close()
        return normal.create(**request)

    deps.client = DemoClient({"critic": shut_down})
    runner = Runner(deps, saver)
    run_id = runner.start(DisruptionRequest(disruption=DEMO), "pat")
    assert view(deps, run_id)[0] == "running"
    deps.client = normal
    with ConnectionPool(url, kwargs=options) as fresh:
        Runner(deps, PostgresSaver(fresh)).recover()  # type: ignore[arg-type]
    assert view(deps, run_id)[0] == "awaiting_approval"


def test_an_order_received_before_approval_closes_the_run(deps: Deps) -> None:
    runner = Runner(deps, InMemorySaver())
    run_id = runner.start(DisruptionRequest(disruption=DEMO), "pat")
    choice = decision(deps, run_id, view(deps, run_id)[2]["recommendation"]["strategy"])
    order = update(m.PurchaseOrder).where(m.PurchaseOrder.id == "PO-0001")
    try:
        with deps.sessions() as session:
            session.execute(order.values(status="received"))
        with pytest.raises(Conflict, match="received"):
            runner.decide(run_id, choice, "ana")
        state, flags, _ = view(deps, run_id)
        assert state == "rejected" and "disruption_closed" in flags and count(deps, m.Approval) == 0
    finally:
        with deps.sessions() as session:
            session.execute(order.values(status="open"))


def stuck_run(deps: Deps, kind: str) -> tuple[Runner, str]:
    """A run that waits on a person but has no plan to approve or reject."""
    if kind == "awaiting_confirmation":
        runner = Runner(deps, InMemorySaver())
        return runner, runner.start(DisruptionRequest(notice=NOTICE), "pat")
    deps.client = DemoClient({"critic": boom})
    runner = Runner(deps, InMemorySaver())
    return runner, runner.start(DisruptionRequest(disruption=DEMO), "pat")


@pytest.mark.parametrize("kind", ["awaiting_confirmation", "needs_attention"])
def test_a_stuck_run_can_be_closed_for_good(deps: Deps, kind: str) -> None:
    runner, run_id = stuck_run(deps, kind)
    assert view(deps, run_id)[0] == kind and runner.closable(run_id)
    runner.close(run_id, "pat")
    state, _, detail = view(deps, run_id)
    assert state == "rejected" and detail["rejection"] == {"by": "pat", "reason": None}
    assert not runner.closable(run_id) and count(deps, m.Approval) == 0
    for again in (lambda: runner.confirm(run_id, DEMO), lambda: runner.rerun_critic(run_id),
                  lambda: runner.retry(run_id), lambda: runner.close(run_id, "pat")):
        with pytest.raises(Conflict):
            again()
    with deps.sessions() as session:
        assert session.scalars(select(m.AuditLog).where(m.AuditLog.action == "close")).one().actor == "pat"


def test_a_run_that_failed_before_approval_can_be_closed(
    deps: Deps, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = Runner(deps, InMemorySaver())
    with monkeypatch.context() as patch:
        patch.setattr(graph, "verdicts", boom)
        run_id = runner.start(DisruptionRequest(disruption=DEMO), "pat")
    assert runner.closable(run_id)
    runner.close(run_id, "pat")
    assert view(deps, run_id)[0] == "rejected"


def test_a_plan_to_decide_or_a_run_with_orders_cannot_be_closed(
    deps: Deps, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = Runner(deps, InMemorySaver())
    run_id = runner.start(DisruptionRequest(disruption=DEMO), "pat")

    def refused() -> None:
        assert not runner.closable(run_id)
        with pytest.raises(Conflict):
            runner.close(run_id, "pat")

    refused()  # waiting for the approver: closing it would take their decision away
    with monkeypatch.context() as patch:
        patch.setattr(graph, "verify", boom)
        approve_recommended(runner, deps, run_id)
    assert view(deps, run_id)[0] == "failed"
    refused()  # orders exist
