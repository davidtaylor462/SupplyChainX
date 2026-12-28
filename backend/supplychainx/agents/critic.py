"""Challenges the plans independently. Code rules override the model where they disagree."""

import json
import math
from collections.abc import Callable
from typing import Any, Literal

from anthropic import beta_tool
from pydantic import BaseModel

from supplychainx.agents.runtime import AgentSpec, LLMClient, StepRecord, run_agent
from supplychainx.agents.tools import ReadTools
from supplychainx.domain import Plan, PlanningInput, Stock, Strategy, daily_demand
from supplychainx.optimization.check import Violation, check_plan
from supplychainx.simulation.simulator import SimResult

Verdict = Literal["pass", "concerns", "block"]


class Finding(BaseModel):
    text: str
    evidence_ids: list[str]


class StrategyReview(BaseModel):
    strategy: Strategy
    verdict: Verdict
    findings: list[Finding]


class Change(BaseModel):
    kind: Literal["exclude_supplier", "raise_service_target", "raise_safety_stock"]
    supplier_id: str | None
    value: float | None  # new target as a fraction, or a multiplier for safety stock


class CriticReport(BaseModel):
    reviews: list[StrategyReview]
    changes: list[Change]


class CriticBundle(BaseModel):
    """Plans, limits and figures only: no other agent's reasoning."""

    situation: dict[str, Any]
    plans: list[dict[str, Any]]
    simulations: list[dict[str, Any]]
    violations: dict[str, list[str]]

    @classmethod
    def build(
        cls,
        inp: PlanningInput,
        plans: list[Plan],
        sims: list[SimResult],
        violations: dict[Strategy, list[Violation]],
    ) -> "CriticBundle":
        stock = {(s.product_id, s.warehouse_id): s.qty for s in inp.on_hand}
        return cls(
            situation={
                "service_target": inp.service_target,
                "horizon_days": inp.horizon_days,
                "budget_cents": inp.budget_cents,
                "shipment_cost_cents": inp.shipment_cost_cents,
                "excluded_suppliers": inp.excluded_supplier_ids,
                "demand_over_horizon": {
                    f"{p.id}|{w.id}": sum(daily_demand(inp, p.id, w.id))
                    for p in inp.products for w in inp.warehouses
                },
                "on_hand": {f"{p}|{w}": q for (p, w), q in stock.items()},
                "offers": [o.model_dump() for o in inp.offers],
                "safety_stock": {f"{s.product_id}|{s.warehouse_id}": s.qty for s in inp.safety_stock},
            },
            plans=[p.model_dump(mode="json") | {"units_transferred": sum(t.qty for t in p.transfers)}
                   for p in plans],
            simulations=[s.model_dump(mode="json") for s in sims],
            violations={s.value: [v.message for v in found] for s, found in violations.items() if found},
        )


SYSTEM = """You are the independent critic of supply chain recovery plans. You did not make them and
should not assume they are right. For every solved strategy, check assumptions, feasibility and risk,
using the tools to verify stock, supplier reliability and constraints.
Verdicts: pass, concerns (worth a person's attention), or block (should not be executed).
Block only for a concrete defect, and say what it is, citing evidence ids where you have them.
A strategy that misses the service target is not by itself a reason to block: waiting always does.
If tightening an input would repair a defect, list it in changes: exclude a supplier, raise the service
target (a fraction), or raise safety stock (a multiplier above one). Otherwise leave changes empty."""


def run_critic(
    client: LLMClient,
    tools: ReadTools | None,
    inp: PlanningInput,
    bundle: CriticBundle,
    plans: list[Plan],
    record: Callable[[StepRecord], None],
    model: str,
) -> CriticReport:
    by_strategy = {p.strategy.value: p for p in plans}

    @beta_tool
    def check_plan_tool(strategy: str) -> str:
        """Replay a plan independently and list every constraint it breaks.

        Args:
            strategy: wait, alternative_supplier, transfer or combined.
        """
        found = check_plan(inp, by_strategy[strategy])
        return json.dumps({"violations": [v.model_dump() for v in found]})

    spec = AgentSpec(
        name="critic", system=SYSTEM, output_model=CriticReport, effort="high",
        tools=(check_plan_tool, *(tools.all() if tools else [])), max_steps=14, timeout_s=300,
    )
    return run_agent(client, spec, bundle.model_dump_json(), record, model)


def verdicts(
    report: CriticReport, violations: dict[Strategy, list[Violation]], plans: list[Plan]
) -> dict[Strategy, str]:
    reviewed = {r.strategy: r.verdict for r in report.reviews}
    return {
        p.strategy: "block" if violations.get(p.strategy) else reviewed.get(p.strategy, "unreviewed")
        for p in plans
        if p.solved
    }


def apply_changes(inp: PlanningInput, changes: list[Change]) -> PlanningInput:
    """Only ever tightens the input."""
    excluded = list(inp.excluded_supplier_ids)
    target, factor = inp.service_target, 1.0
    for change in changes:
        if change.kind == "exclude_supplier" and change.supplier_id and change.supplier_id not in excluded:
            excluded.append(change.supplier_id)
        elif change.kind == "raise_service_target" and change.value:
            target = max(target, min(change.value, 1.0))
        elif change.kind == "raise_safety_stock" and change.value:
            factor = max(factor, min(change.value, 5.0))
    return inp.model_copy(update={
        "excluded_supplier_ids": excluded,
        "service_target": target,
        "safety_stock": [
            Stock(product_id=s.product_id, warehouse_id=s.warehouse_id, qty=math.ceil(s.qty * factor))
            for s in inp.safety_stock
        ],
    })
