from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import func, select

from supplychainx.agents.demo import DemoClient
from supplychainx.agents.fake import text_message
from supplychainx.agents.runtime import AgentError
from supplychainx.data.generate import DEMO
from supplychainx.db import models as m
from supplychainx.db.repository import UnknownReference
from supplychainx.domain import Strategy
from supplychainx.execution.erp import Stale
from supplychainx.workflow.graph import Deps
from supplychainx.workflow.runner import Conflict, Decision, DisruptionRequest, Runner

NOTICE = "Supplier SUP-01: orders PO-0001 and PO-0002 will arrive 10 days late."


def make(deps: Deps, saver: InMemorySaver | None = None) -> Runner:
    return Runner(deps, saver or InMemorySaver())


def view(deps: Deps, run_id: str) -> tuple[str, list[str], dict[str, Any]]:
    with deps.sessions() as s:
        run = s.get_one(m.AgentRun, run_id)
        return run.state, list(run.flags), dict(run.detail)


def steps(deps: Deps, run_id: str) -> list[str]:
    with deps.sessions() as s:
        return list(s.scalars(select(m.AgentStep.name).where(m.AgentStep.run_id == run_id)
                              .order_by(m.AgentStep.id)))


def count(deps: Deps, model: type[m.Base]) -> int:
    with deps.sessions() as s:
        return s.scalar(select(func.count()).select_from(model)) or 0


def approve_recommended(runner: Runner, deps: Deps, run_id: str) -> None:
    detail = view(deps, run_id)[2]
    name = detail["recommendation"]["strategy"]
    runner.decide(run_id, Decision(
        approve=True, strategy=Strategy(name), reason="reviewed",
        expected_hash=detail["strategies"][name]["snapshot_hash"]), "ana")


def fail(reason: str = "api"):
    def respond(_: dict[str, Any]) -> Any:
        raise AgentError(reason)  # type: ignore[arg-type]

    return respond


def test_happy_path_from_the_form(deps: Deps) -> None:
    runner = make(deps)
    run_id = runner.start(DisruptionRequest(disruption=DEMO), "pat")
    state, flags, detail = view(deps, run_id)
    assert (state, flags) == ("awaiting_approval", [])
    assert set(detail["strategies"]) == {s.value for s in Strategy}
    assert "## " in detail["report"] and "$" in detail["report"]
    assert count(deps, m.PurchaseOrderLine) and count(deps, m.TransferOrder) == 0
    approve_recommended(runner, deps, run_id)
    state, _, detail = view(deps, run_id)
    assert state == "completed" and detail["outcome"]["matches_approval"] is True
    assert count(deps, m.Approval) == 1 and count(deps, m.SimulationRun) >= 4
    assert {"intake"}.isdisjoint(steps(deps, run_id))


def test_a_notice_waits_for_confirmation_and_uses_corrections(deps: Deps) -> None:
    runner = make(deps)
    run_id = runner.start(DisruptionRequest(notice=NOTICE), "pat")
    state, _, detail = view(deps, run_id)
    assert state == "awaiting_confirmation" and detail["parsed_notice"]["delay_days"] == 10
    assert steps(deps, run_id) == ["intake"]
    with pytest.raises(UnknownReference):
        runner.confirm(run_id, DEMO.model_copy(update={"supplier_id": "SUP-99"}))
    runner.confirm(run_id, DEMO.model_copy(update={"delay_days": 12}))
    state, _, detail = view(deps, run_id)
    assert state == "awaiting_approval" and detail["disruption"]["delay_days"] == 12


def test_unparseable_notice_asks_for_the_form(deps: Deps) -> None:
    deps.client = DemoClient({"intake": lambda _: text_message("not json")})
    runner = make(deps)
    run_id = runner.start(DisruptionRequest(notice="???"), "pat")
    state, flags, detail = view(deps, run_id)
    assert state == "awaiting_confirmation" and "intake_failed" in flags
    assert detail["parsed_notice"]["missing"] == ["supplier_id", "po_ids", "delay_days"]
    assert steps(deps, run_id) == ["intake"]


def test_analyst_failure_uses_all_suppliers_and_flags(deps: Deps) -> None:
    deps.client = DemoClient({"supplier_analyst": fail()})
    run_id = make(deps).start(DisruptionRequest(disruption=DEMO), "pat")
    state, flags, detail = view(deps, run_id)
    assert state == "awaiting_approval" and "supplier_analyst_failed" in flags
    assert detail["excluded_suppliers"] == []


def test_critic_failure_needs_attention_until_rerun(deps: Deps) -> None:
    deps.client = DemoClient({"critic": fail()})
    runner = make(deps)
    run_id = runner.start(DisruptionRequest(disruption=DEMO), "pat")
    state, flags, detail = view(deps, run_id)
    assert state == "needs_attention" and "critic_failed" in flags
    with pytest.raises(Conflict):
        runner.decide(run_id, Decision(approve=True, strategy=Strategy.WAIT, reason="x",
                                       expected_hash="h"), "ana")
    deps.client = DemoClient()
    runner.rerun_critic(run_id)
    assert view(deps, run_id)[:2] == ("awaiting_approval", [])


def test_a_block_revises_only_once(deps: Deps) -> None:
    calls = []

    def always_block(_: dict[str, Any]) -> Any:
        calls.append(1)
        return text_message({
            "reviews": [{"strategy": s.value, "verdict": "block", "findings": []} for s in Strategy],
            "changes": [{"kind": "raise_service_target", "supplier_id": None, "value": 0.96}],
        })

    deps.client = DemoClient({"critic": always_block})
    run_id = make(deps).start(DisruptionRequest(disruption=DEMO), "pat")
    state, _, detail = view(deps, run_id)
    assert state == "needs_attention" and len(calls) == 2 and detail["service_target"] == 0.96


def test_reporter_failure_uses_the_template(deps: Deps) -> None:
    deps.client = DemoClient({"reporter": fail()})
    run_id = make(deps).start(DisruptionRequest(disruption=DEMO), "pat")
    state, flags, detail = view(deps, run_id)
    assert state == "awaiting_approval" and "report_template_used" in flags
    assert "## Options" in detail["report"]


def test_rejection(deps: Deps) -> None:
    runner = make(deps)
    run_id = runner.start(DisruptionRequest(disruption=DEMO), "pat")
    runner.decide(run_id, Decision(approve=False), "ana")
    assert view(deps, run_id)[0] == "rejected" and count(deps, m.Approval) == 0


def test_stale_approval_recalculates(deps: Deps) -> None:
    runner = make(deps)
    run_id = runner.start(DisruptionRequest(disruption=DEMO), "pat")
    before = view(deps, run_id)[2]["strategies"]["wait"]["snapshot_hash"]
    with deps.sessions() as s:
        row = s.scalars(select(m.Inventory).where(
            m.Inventory.product_id == "SKU-001", m.Inventory.warehouse_id == "WH-5")).one()
        row.qty -= 1
    try:
        with pytest.raises(Stale):
            approve_recommended(runner, deps, run_id)
        state, flags, detail = view(deps, run_id)
        assert state == "awaiting_approval" and "recalculated_after_change" in flags
        assert detail["strategies"]["wait"]["snapshot_hash"] != before
        assert count(deps, m.Approval) == 0
    finally:
        with deps.sessions() as s:
            s.scalars(select(m.Inventory).where(
                m.Inventory.product_id == "SKU-001", m.Inventory.warehouse_id == "WH-5")).one().qty += 1


def test_recover_resumes_after_a_crash(deps: Deps) -> None:
    saver = InMemorySaver()
    def crash(_: dict[str, Any]) -> Any:
        raise KeyboardInterrupt  # stands in for the process dying

    deps.client = DemoClient({"critic": crash})
    with pytest.raises(KeyboardInterrupt):
        make(deps, saver).start(DisruptionRequest(disruption=DEMO), "pat")
    with deps.sessions() as s:
        run = s.scalars(select(m.AgentRun)).one()
        run_id, state = run.id, run.state
    assert state == "running"
    deps.client = DemoClient()
    make(deps, saver).recover()
    assert view(deps, run_id)[0] == "awaiting_approval"


def test_the_report_compares_average_costs_like_the_recommendation(deps: Deps) -> None:
    run_id = make(deps).start(DisruptionRequest(disruption=DEMO), "pat")
    detail = view(deps, run_id)[2]
    sims = {name: data["sim"] for name, data in detail["strategies"].items() if data["sim"]}
    # the two statistics must differ here, or this test could not tell them apart
    assert any(s["cost_mean_cents"] - sims["wait"]["cost_mean_cents"]
               != s["cost_p50_cents"] - sims["wait"]["cost_p50_cents"] for s in sims.values())
    for row in detail["summary"]["strategies"]:
        assert row["cost_vs_wait_cents"] == (
            sims[row["strategy"]]["cost_mean_cents"] - sims["wait"]["cost_mean_cents"])


def test_the_report_writer_is_told_which_options_meet_the_target(deps: Deps) -> None:
    run_id = make(deps).start(DisruptionRequest(disruption=DEMO), "pat")
    detail = view(deps, run_id)[2]
    rows = detail["summary"]["strategies"]
    for row in rows:
        levels = detail["strategies"][row["strategy"]]["sim"]["service_by_product"].values()
        assert row["service_target"] == detail["service_target"]
        assert row["meets_target"] == all(x >= detail["service_target"] for x in levels)
    assert {row["meets_target"] for row in rows} == {True, False}
