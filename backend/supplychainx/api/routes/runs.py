import json
import time
from collections.abc import Iterator
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select

from supplychainx.agents.critic import StrategyReview
from supplychainx.agents.intake import ParsedNotice
from supplychainx.agents.supplier_analyst import AnalystResult
from supplychainx.analysis.impact import ImpactResult
from supplychainx.api.auth import Identity, require_role
from supplychainx.db import models as m
from supplychainx.domain import Disruption, Plan, Strategy
from supplychainx.evidence import DbEvidenceStore, Evidence
from supplychainx.simulation.recommend import Recommendation
from supplychainx.simulation.simulator import SimResult
from supplychainx.workflow.graph import Deps
from supplychainx.workflow.runner import Decision

router = APIRouter(prefix="/runs")
ACTIVE = ("running", "executing")
STREAM_SECONDS = 900


class RunSummaryOut(BaseModel):
    id: str
    state: str
    flags: list[str]
    created_by: str
    created_at: datetime
    disruption: Disruption | None


class Outcome(BaseModel):
    matches_approval: bool
    approved_strategy: Strategy
    simulated_lost_units: float
    simulated_worst_service: float
    simulated_cost_cents: int
    evidence_id: str
    differences: list[str]


class Rejection(BaseModel):
    by: str
    reason: str | None


class StrategyOut(BaseModel):
    plan: Plan
    sim: SimResult | None
    review: StrategyReview | None
    verdict: str
    approvable: bool
    snapshot_hash: str


class StepOut(BaseModel):
    seq: int
    name: str
    status: str
    input_tokens: int
    output_tokens: int
    latency_ms: int


class RunDetail(RunSummaryOut):
    notice: str | None
    parsed_notice: ParsedNotice | None
    supplier_assessment: AnalystResult | None
    impact: ImpactResult | None
    strategies: list[StrategyOut]
    recommendation: Recommendation | None
    service_target: float | None
    report: str | None
    outcome: Outcome | None
    rejection: Rejection | None
    decidable: bool  # waiting at the approval step with nothing ordered yet
    retryable: bool  # failed somewhere it can be carried on from
    closable: bool  # stuck with nothing to approve and nothing ordered
    steps: list[StepOut]
    evidence: list[Evidence]


class Report(BaseModel):
    report: str


def _deps(request: Request) -> Deps:
    deps: Deps = request.app.state.deps
    return deps


def _summary(run: m.AgentRun) -> dict[str, Any]:
    return {
        "id": run.id, "state": run.state, "flags": run.flags, "created_by": run.created_by,
        "created_at": run.created_at,
        "disruption": run.detail.get("disruption") or run.detail.get("request", {}).get("disruption"),
    }


def _steps(deps: Deps, run_id: str, after: int = 0) -> list[StepOut]:
    with deps.sessions() as session:
        rows = session.scalars(select(m.AgentStep).where(
            m.AgentStep.run_id == run_id, m.AgentStep.seq > after).order_by(m.AgentStep.seq))
        return [StepOut.model_validate(r, from_attributes=True) for r in rows]


def _run(deps: Deps, run_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    with deps.sessions() as session:
        run = session.get(m.AgentRun, run_id)
        if run is None:
            raise HTTPException(404, "no such run")
        return _summary(run), dict(run.detail)


@router.get("")
def list_runs(request: Request, _: Identity = Depends(require_role("viewer"))) -> list[RunSummaryOut]:
    query = select(m.AgentRun).order_by(m.AgentRun.created_at.desc()).limit(50)
    with _deps(request).sessions() as session:
        return [RunSummaryOut(**_summary(r)) for r in session.scalars(query)]


@router.get("/{run_id}")
def get_run(run_id: str, request: Request, _: Identity = Depends(require_role("viewer"))) -> RunDetail:
    deps = _deps(request)
    summary, detail = _run(deps, run_id)
    strategies = detail.get("strategies") or {}
    runner = request.app.state.runner
    at_approval = runner.waiting_at(run_id) == "approval"
    with deps.sessions() as session:
        approved = runner.has_approval(session, run_id)
    return RunDetail(
        **summary,
        notice=detail.get("request", {}).get("notice"),
        parsed_notice=detail.get("parsed_notice"),
        supplier_assessment=detail.get("supplier_assessment") or None,
        impact=detail.get("impact"),
        strategies=[StrategyOut(**strategies[s.value]) for s in Strategy if s.value in strategies],
        recommendation=detail.get("recommendation"),
        service_target=detail.get("service_target"),
        report=detail.get("report"),
        outcome=detail.get("outcome"),
        rejection=detail.get("rejection"),
        decidable=summary["state"] in ("awaiting_approval", "failed") and at_approval and not approved,
        retryable=summary["state"] == "failed" and (approved or not at_approval),
        closable=runner.closable(run_id),
        steps=_steps(deps, run_id),
        evidence=DbEvidenceStore(deps.sessions).list(run_id),
    )


@router.get("/{run_id}/events")
def events(
    run_id: str, request: Request, _: Identity = Depends(require_role("viewer"))
) -> StreamingResponse:
    deps = _deps(request)
    _run(deps, run_id)

    def stream() -> Iterator[str]:
        last, deadline = 0, time.monotonic() + STREAM_SECONDS
        while time.monotonic() < deadline:
            state = _run(deps, run_id)[0]["state"]  # read before the steps so none are missed
            for step in _steps(deps, run_id, last):
                last = step.seq
                yield f"event: step\ndata: {step.model_dump_json()}\n\n"
            if state not in ACTIVE:
                yield f"event: state\ndata: {json.dumps({'state': state})}\n\n"
                return
            time.sleep(0.5)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/{run_id}/approval")
def decide(
    run_id: str, body: Decision, request: Request, who: Identity = Depends(require_role("approver"))
) -> dict[str, str]:
    request.app.state.runner.decide(run_id, body, who.username)
    return {"run_id": run_id}


@router.post("/{run_id}/review")
def review(
    run_id: str, request: Request, _: Identity = Depends(require_role("planner"))
) -> dict[str, str]:
    request.app.state.runner.rerun_critic(run_id)
    return {"run_id": run_id}


@router.post("/{run_id}/retry")
def retry(
    run_id: str, request: Request, _: Identity = Depends(require_role("planner"))
) -> dict[str, str]:
    request.app.state.runner.retry(run_id)
    return {"run_id": run_id}


@router.post("/{run_id}/close")
def close(
    run_id: str, request: Request, who: Identity = Depends(require_role("planner"))
) -> dict[str, str]:
    request.app.state.runner.close(run_id, who.username)
    return {"run_id": run_id}


@router.get("/{run_id}/report")
def report(run_id: str, request: Request, _: Identity = Depends(require_role("viewer"))) -> Report:
    detail = _run(_deps(request), run_id)[1]
    if not detail.get("report"):
        raise HTTPException(404, "the report is not ready")
    return Report(report=detail["report"])
