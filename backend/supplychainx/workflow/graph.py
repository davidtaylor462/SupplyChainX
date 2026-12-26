"""The supervisor: a fixed graph with code routing. Agents judge, engines calculate, people approve."""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from sqlalchemy import select

from supplychainx.agents.critic import Change, CriticBundle, apply_changes, run_critic, verdicts
from supplychainx.agents.intake import SupplierDirectory, run_intake
from supplychainx.agents.reporter import (
    BadReference,
    RunSummary,
    StrategySummary,
    render,
    run_reporter,
    template_report,
)
from supplychainx.agents.runtime import AgentError, LLMClient, StepRecord
from supplychainx.agents.supplier_analyst import run_supplier_analyst
from supplychainx.agents.tools import ReadTools
from supplychainx.analysis.impact import project
from supplychainx.analysis.transfers import transfer_candidates
from supplychainx.config import Settings
from supplychainx.db import models as m
from supplychainx.db.repository import load_lead_slips, load_planning_input
from supplychainx.domain import CostConfig, Disruption, Plan, PlanningInput, Strategy
from supplychainx.evidence import DbEvidenceStore, Sessions
from supplychainx.execution.erp import APPROVABLE_VERDICTS, snapshot_hash, verify
from supplychainx.forecasting.model import ForecastModel
from supplychainx.optimization.check import Violation, check_plan
from supplychainx.optimization.model import solve
from supplychainx.simulation.recommend import meets, recommend
from supplychainx.simulation.simulator import SimConfig, SimResult, simulate
from supplychainx.workflow.state import RunState, RunStore

log = logging.getLogger(__name__)


@dataclass
class Deps:
    sessions: Sessions
    client: LLMClient
    model: ForecastModel
    settings: Settings

    @property
    def costs(self) -> CostConfig:
        return CostConfig(time_limit_s=self.settings.solver_time_limit_s)


def build_input(
    deps: Deps, disruption: Disruption, excluded: list[str], changes: list[dict[str, Any]]
) -> PlanningInput:
    """The single way an input is assembled, so that approval can rebuild it exactly."""
    with deps.sessions() as session:
        inp = load_planning_input(session, disruption, deps.model, excluded=excluded, costs=deps.costs)
    return apply_changes(inp, [Change.model_validate(c) for c in changes])


def build_graph(deps: Deps, checkpointer: BaseCheckpointSaver[Any]) -> Any:
    store = RunStore(deps.sessions)
    evidence = DbEvidenceStore(deps.sessions)
    model = deps.settings.model

    def recorder(run_id: str) -> Callable[[StepRecord], None]:
        return lambda record: store.step(run_id, record)

    def done(run_id: str, name: str, **detail: Any) -> None:
        store.step(run_id, StepRecord(name=name, status="done", detail=detail))

    def tools(run_id: str) -> ReadTools:
        return ReadTools(deps.sessions, evidence, run_id)

    def intake(state: RunState) -> RunState:
        run_id = state["run_id"]
        with deps.sessions() as session:
            directory = SupplierDirectory(
                suppliers={s.id: s.name for s in session.scalars(select(m.Supplier))},
                open_orders={o.id: o.supplier_id for o in session.scalars(
                    select(m.PurchaseOrder).where(m.PurchaseOrder.status == "open"))},
            )
        flag = None
        try:
            parsed = run_intake(
                deps.client, state["notice"] or "", directory, recorder(run_id), model
            ).model_dump()
        except AgentError as error:
            log.warning("intake failed for %s: %s", run_id, error)
            flag = "intake_failed"
            parsed = {"supplier_id": None, "po_ids": [], "delay_days": None,
                      "missing": ["supplier_id", "po_ids", "delay_days"],
                      "rejected": []}
        store.update(run_id, flag=flag, parsed_notice=parsed)
        return {}

    def confirm(state: RunState) -> RunState:
        disruption = interrupt("confirm")
        store.update(state["run_id"], state="running", clear=("intake_failed",))
        return {"disruption": disruption}

    def load(state: RunState) -> RunState:
        run_id = state["run_id"]
        disruption = Disruption.model_validate(state["disruption"])
        inp = build_input(deps, disruption, [], state.get("changes", []))
        impact = project(inp)
        evidence.add(run_id, "forecast", "lightgbm", disruption,
                     {"series": [s.model_dump() for s in inp.demand]})
        evidence.add(run_id, "impact", "impact projection", inp, impact)
        with deps.sessions() as session:
            session.add(m.RiskEvent(supplier_id=disruption.supplier_id, po_ids=disruption.po_ids,
                                    delay_days=disruption.delay_days, notice=state.get("notice")))
            session.add_all(m.DemandForecast(run_id=run_id, **s.model_dump()) for s in inp.demand)
        store.update(run_id, state="running", disruption=disruption.model_dump(), impact=impact.model_dump())
        done(run_id, "forecast_and_impact", affected=impact.affected_product_ids)
        return {"input": inp.model_dump(mode="json")}

    def analyst(state: RunState) -> RunState:
        run_id = state["run_id"]
        suppliers = sorted({o["supplier_id"] for o in state["input"]["offers"]})
        assessment: dict[str, Any] = {"verdicts": [], "unassessed": []}
        excluded: list[str] = []
        flag = None
        try:
            if suppliers:
                result = run_supplier_analyst(
                    deps.client, tools(run_id), suppliers, recorder(run_id), model)
                assessment, excluded = result.model_dump(), result.excluded
                flag = "suppliers_not_assessed" if result.unassessed else None
        except AgentError as error:
            log.warning("supplier analyst failed for %s: %s", run_id, error)
            flag = "supplier_analyst_failed"
        store.update(run_id, flag=flag, supplier_assessment=assessment, excluded_suppliers=excluded)
        return {"excluded": excluded}

    def transfers(state: RunState) -> RunState:
        inp = PlanningInput.model_validate(state["input"])
        found = transfer_candidates(inp, [p.id for p in inp.products])
        evidence.add(state["run_id"], "transfer_candidates", "surplus analysis", inp,
                     {"candidates": [c.model_dump() for c in found]})
        done(state["run_id"], "transfer_candidates", count=len(found))
        return {}

    def optimize(state: RunState) -> RunState:
        run_id = state["run_id"]
        inp = PlanningInput.model_validate(state["input"]).model_copy(
            update={"excluded_supplier_ids": state.get("excluded", [])})
        inp = apply_changes(inp, [Change.model_validate(c) for c in state.get("changes", [])])
        plans = [solve(inp, strategy, deps.costs) for strategy in Strategy]
        for plan in plans:
            evidence.add(run_id, "plan", "cp-sat optimizer", inp, plan)
        done(run_id, "optimize", statuses={p.strategy.value: p.status.value for p in plans})
        return {"input": inp.model_dump(mode="json"), "plans": [p.model_dump(mode="json") for p in plans]}

    def run_simulation(state: RunState) -> RunState:
        run_id = state["run_id"]
        inp = PlanningInput.model_validate(state["input"])
        plans = [Plan.model_validate(p) for p in state["plans"]]
        with deps.sessions() as session:
            slips = load_lead_slips(session)
        cfg = SimConfig(runs=deps.settings.sim_runs, seed=deps.settings.seed, costs=deps.costs)
        sims = [simulate(inp, p, slips, cfg) for p in plans if p.solved]
        with deps.sessions() as session:
            session.add_all(m.SimulationRun(run_id=run_id, strategy=s.strategy.value,
                                            result=s.model_dump(mode="json")) for s in sims)
        done(run_id, "simulate", runs=cfg.runs)
        return {
            "sims": [s.model_dump(mode="json") for s in sims],
            "violations": {p.strategy.value: [v.model_dump() for v in check_plan(inp, p)] for p in plans},
        }

    def critic(state: RunState) -> RunState:
        run_id = state["run_id"]
        inp = PlanningInput.model_validate(state["input"])
        plans = [Plan.model_validate(p) for p in state["plans"]]
        sims = [SimResult.model_validate(s) for s in state["sims"]]
        violations = {Strategy(k): [Violation.model_validate(v) for v in found]
                      for k, found in state["violations"].items()}
        bundle = CriticBundle.build(inp, plans, sims, violations)
        try:
            report = run_critic(
                deps.client, tools(run_id), inp, bundle, plans, recorder(run_id), model)
        except AgentError as error:
            log.warning("critic failed for %s: %s", run_id, error)
            save_strategies(state, {p.strategy: "unreviewed" for p in plans}, {})
            store.update(run_id, flag="critic_failed")
            return {"route": "attention"}

        found = verdicts(report, violations, plans)
        if report.changes and "block" in found.values() and not state.get("revisions"):
            done(run_id, "revise", changes=[c.kind for c in report.changes])
            changes = [c.model_dump() for c in report.changes]
            return {"route": "revise", "revisions": 1, "changes": changes}

        blocked = {p.strategy for p in plans if found.get(p.strategy) not in APPROVABLE_VERDICTS}
        pick = recommend(plans, sims, inp.service_target, blocked)
        save_strategies(state, found, {r.strategy: r.model_dump(mode="json") for r in report.reviews},
                        pick.model_dump(mode="json"))
        if pick.strategy is None:
            store.update(run_id, flag="all_strategies_blocked")
            return {"route": "attention"}
        store.update(run_id, clear=("critic_failed", "all_strategies_blocked"))
        return {"route": "report", "reviews": {s.value: v for s, v in found.items()},
                "recommendation": pick.model_dump(mode="json")}

    def save_strategies(
        state: RunState,
        found: dict[Strategy, str],
        reviews: dict[Strategy, Any],
        recommendation: dict[str, Any] | None = None,
    ) -> None:
        inp = PlanningInput.model_validate(state["input"])
        sims = {s["strategy"]: s for s in state["sims"]}
        strategies = {}
        for raw in state["plans"]:
            plan = Plan.model_validate(raw)
            verdict = found.get(plan.strategy, "unreviewed")
            strategies[plan.strategy.value] = {
                "plan": raw, "sim": sims.get(plan.strategy.value), "verdict": verdict,
                "review": reviews.get(plan.strategy), "snapshot_hash": snapshot_hash(inp, plan),
                "approvable": plan.solved and verdict in APPROVABLE_VERDICTS,
            }
        recommendation = recommendation or {"strategy": None, "meets_target": False}
        with deps.sessions() as session:
            session.add(m.Decision(
                run_id=state["run_id"], strategy=recommendation["strategy"],
                meets_target=recommendation["meets_target"], payload={"verdicts": {
                    s.value: v for s, v in found.items()}}))
        store.update(state["run_id"], strategies=strategies, recommendation=recommendation,
                     service_target=inp.service_target, changes=state.get("changes", []))

    def attention(state: RunState) -> RunState:
        interrupt("attention")
        store.update(state["run_id"], state="running")
        return {}

    def summarize(state: RunState) -> RunSummary:
        run_id = state["run_id"]
        disruption = Disruption.model_validate(state["disruption"])
        plans = {p["strategy"]: Plan.model_validate(p) for p in state["plans"]}
        sims = [SimResult.model_validate(s) for s in state["sims"]]
        target = PlanningInput.model_validate(state["input"]).service_target
        wait = next((s.cost_mean_cents for s in sims if s.strategy is Strategy.WAIT), 0)
        rows = []
        for sim in sims:
            row = {
                "strategy": sim.strategy.value,
                "cost_vs_wait_cents": sim.cost_mean_cents - wait,
                "spend_cents": plans[sim.strategy.value].spend_cents,
                "lost_units": round(sim.lost_units_mean, 1),
                "worst_service": min(sim.service_by_product.values(), default=1.0),
                "service_target": target,
                "meets_target": meets(sim, target),
                "risk": sim.risk,
                "verdict": state["reviews"].get(sim.strategy.value, "unreviewed"),
            }
            evidence_id = evidence.add(run_id, "strategy", "simulator", sim, row)
            rows.append(StrategySummary(evidence_id=evidence_id, **row))
        return RunSummary(
            supplier_id=disruption.supplier_id, po_ids=disruption.po_ids,
            delay_days=disruption.delay_days, recommended=state["recommendation"]["strategy"],
            meets_target=state["recommendation"]["meets_target"], strategies=rows,
        )

    def write_report(run_id: str, summary: RunSummary) -> str:
        try:
            draft = run_reporter(deps.client, tools(run_id), summary, recorder(run_id), model)
            text = render(draft, evidence)
            store.update(run_id, clear=("report_template_used",))
            return text
        except (AgentError, BadReference) as error:
            log.warning("reporter failed for %s: %s", run_id, error)
            store.update(run_id, flag="report_template_used")
            return template_report(summary)

    def draft_report(state: RunState) -> RunState:
        summary = summarize(state)
        report = write_report(state["run_id"], summary)
        store.update(state["run_id"], report=report, summary=summary.model_dump(mode="json"))
        return {}

    def approval(state: RunState) -> RunState:
        decision = interrupt("approval")
        run_id = state["run_id"]
        if decision.get("stale"):
            store.update(run_id, state="running", flag="recalculated_after_change")
            return {"route": "stale", "revisions": 0, "changes": []}
        if not decision["approve"]:
            store.update(run_id, state="rejected")
            return {"route": "rejected"}
        return {"route": "approved", "approval_id": decision["approval_id"]}

    def finish(state: RunState) -> RunState:
        run_id = state["run_id"]
        inp = PlanningInput.model_validate(state["input"])
        with deps.sessions() as session:
            checked = verify(session, state["approval_id"])
            record = session.get_one(m.Approval, state["approval_id"])
            plan = Plan.model_validate(record.plan)
            slips = load_lead_slips(session)
        cfg = SimConfig(runs=1, seed=deps.settings.seed + 1, costs=deps.costs)
        result = simulate(inp, plan, slips, cfg)
        outcome: dict[str, Any] = {
            "matches_approval": checked.matches,
            "approved_strategy": plan.strategy.value,
            "simulated_lost_units": result.lost_units_mean,
            "simulated_worst_service": min(result.service_by_product.values(), default=1.0),
            "simulated_cost_cents": result.cost_mean_cents,
        }
        outcome["evidence_id"] = evidence.add(run_id, "outcome", "simulator", result, dict(outcome))
        summary = summarize(state).model_copy(update={"outcome": outcome})
        report = write_report(run_id, summary)
        flag = None if checked.matches else "verification_failed"
        store.update(run_id, state="completed" if checked.matches else "needs_attention", flag=flag,
                     outcome={**outcome, "differences": checked.differences}, report=report)
        done(run_id, "verify", matches=checked.matches)
        return {}

    graph = StateGraph(RunState)
    for name, node in (
        ("intake", intake), ("confirm", confirm), ("load", load), ("analyst", analyst),
        ("transfers", transfers), ("optimize", optimize), ("simulate", run_simulation),
        ("critic", critic), ("attention", attention), ("report", draft_report),
        ("approval", approval), ("finish", finish),
    ):
        graph.add_node(name, node)
    graph.add_conditional_edges(
        START, lambda s: "load" if s.get("disruption") else "intake", ["load", "intake"])
    graph.add_edge("intake", "confirm")
    graph.add_edge("confirm", "load")
    graph.add_edge("load", "analyst")
    graph.add_edge("load", "transfers")
    graph.add_edge(["analyst", "transfers"], "optimize")
    graph.add_edge("optimize", "simulate")
    graph.add_edge("simulate", "critic")
    graph.add_conditional_edges(
        "critic", lambda s: s["route"],
        {"revise": "optimize", "attention": "attention", "report": "report"})
    graph.add_edge("attention", "critic")
    graph.add_edge("report", "approval")
    graph.add_conditional_edges(
        "approval", lambda s: s["route"], {"stale": "load", "rejected": END, "approved": "finish"})
    graph.add_edge("finish", END)
    return graph.compile(checkpointer=checkpointer)
