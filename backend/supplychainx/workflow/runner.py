"""Starts and resumes runs. Anything a person must hear about is checked here, before resuming."""

import logging
import uuid
from collections.abc import Callable
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command
from pydantic import BaseModel, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from supplychainx.db import models as m
from supplychainx.db.repository import OrderNotOpen, UnknownReference, check_disruption
from supplychainx.domain import Disruption, Strategy
from supplychainx.execution.erp import NotApprovable, ReasonRequired, Stale, approve, execute
from supplychainx.workflow.graph import Deps, build_graph, build_input
from supplychainx.workflow.state import RunStore

log = logging.getLogger(__name__)

# The graph pauses only at these nodes, and a run shows the matching state only once it has.
WAITING = {"confirm": "awaiting_confirmation", "approval": "awaiting_approval",
           "attention": "needs_attention"}
ACTIVE = ("running", "executing")
DECIDABLE = ("awaiting_approval", "failed")
# Waiting on a person with nothing to approve. A plan awaiting approval is rejected by an approver.
CLOSABLE = ("awaiting_confirmation", "needs_attention", "failed")
FAILURE_FLAGS = ("error", "execution_failed")


class DisruptionRequest(BaseModel):
    notice: str | None = None
    disruption: Disruption | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> "DisruptionRequest":
        if (self.notice is None) == (self.disruption is None):
            raise ValueError("give either a notice or a disruption")
        return self


class Decision(BaseModel):
    approve: bool
    strategy: Strategy | None = None
    reason: str | None = None
    expected_hash: str | None = None


class Conflict(Exception):
    """The run is not in a state that allows this."""


def _inline(job: Callable[[], None]) -> None:
    job()


class Runner:
    def __init__(
        self,
        deps: Deps,
        checkpointer: BaseCheckpointSaver[Any],
        submit: Callable[[Callable[[], None]], Any] = _inline,
    ) -> None:
        self.deps, self.submit = deps, submit
        self.store = RunStore(deps.sessions)
        self.graph = build_graph(deps, checkpointer)
        self.stopping = False

    def stop(self) -> None:
        """Errors from here on come from shutting down: leave runs as they are, to be resumed."""
        self.stopping = True

    def _config(self, run_id: str) -> dict[str, Any]:
        return {"configurable": {"thread_id": run_id}}

    def waiting_at(self, run_id: str) -> str | None:
        """The pause the graph is actually at, whatever the run record says."""
        pending = self.graph.get_state(self._config(run_id)).next
        return pending[0] if len(pending) == 1 and pending[0] in WAITING else None

    def has_approval(self, session: Session, run_id: str) -> bool:
        return session.scalar(select(m.Approval.id).where(m.Approval.run_id == run_id)) is not None

    def _drive(self, run_id: str, value: Any) -> None:
        def job() -> None:
            try:
                self.graph.invoke(value, self._config(run_id))
                at = self.waiting_at(run_id)
                self.store.update(run_id, state=WAITING[at] if at else None, resume=None)
            except Exception as error:
                if self.stopping:
                    log.warning("run %s interrupted by shutdown", run_id)
                    return
                log.exception("run %s failed", run_id)
                self.store.update(run_id, state="failed", flag="error", error=str(error))

        self.submit(job)

    def _move(self, run: m.AgentRun, state: str, **detail: Any) -> None:
        run.state = state
        run.flags = [f for f in run.flags if f not in FAILURE_FLAGS]
        run.detail = {**run.detail, "error": None, **detail}

    def _locked(self, session: Session, run_id: str, allowed: tuple[str, ...]) -> m.AgentRun:
        run = session.get(m.AgentRun, run_id, with_for_update=True)
        if run is None:
            raise KeyError(run_id)
        if run.state not in allowed:
            raise Conflict(f"the run is {run.state}")
        return run

    def _claim(self, run_id: str, allowed: tuple[str, ...], state: str, **detail: Any) -> None:
        """Move the run on under a row lock, so a second click cannot resume it twice."""
        with self.deps.sessions() as session:
            self._move(self._locked(session, run_id, allowed), state, **detail)

    def _next_input(self, run_id: str, detail: dict[str, Any]) -> Any:
        """What to feed the graph to carry on: the start, a person's stored answer, or nothing."""
        snapshot = self.graph.get_state(self._config(run_id))
        if not snapshot.values:
            return self._initial(run_id, DisruptionRequest.model_validate(detail["request"]))
        pending = detail.get("resume")
        if pending and snapshot.next == (pending["at"],):
            return Command(resume=pending["value"])
        return None

    def start(self, request: DisruptionRequest, user: str) -> str:
        if request.disruption:
            with self.deps.sessions() as session:
                check_disruption(session, request.disruption)
        run_id = f"run-{uuid.uuid4().hex[:10]}"
        with self.deps.sessions() as session:
            session.add(m.AgentRun(id=run_id, state="running", created_by=user,
                                   detail={"request": request.model_dump(mode="json")}))
        self._drive(run_id, self._initial(run_id, request))
        return run_id

    def _initial(self, run_id: str, request: DisruptionRequest) -> dict[str, Any]:
        disruption = request.disruption.model_dump() if request.disruption else None
        return {"run_id": run_id, "notice": request.notice, "disruption": disruption}

    def _resume(self, run_id: str, allowed: tuple[str, ...], at: str, value: Any) -> None:
        self._claim(run_id, allowed, "running", resume={"at": at, "value": value})
        self._drive(run_id, Command(resume=value))

    def confirm(self, run_id: str, disruption: Disruption) -> None:
        with self.deps.sessions() as session:
            check_disruption(session, disruption)
        self._resume(run_id, ("awaiting_confirmation",), "confirm", disruption.model_dump())

    def rerun_critic(self, run_id: str) -> None:
        with self.deps.sessions() as session:
            self._locked(session, run_id, ("needs_attention",))
        if self.waiting_at(run_id) != "attention":
            raise Conflict("the critic has nothing to redo")
        self._resume(run_id, ("needs_attention",), "attention", True)

    def retry(self, run_id: str) -> None:
        """Carry a failed run on from the step that failed."""
        at = self.waiting_at(run_id)
        with self.deps.sessions() as session:
            run = self._locked(session, run_id, ("failed",))
            approved = self.has_approval(session, run_id)
            if at == "approval" and not approved:
                raise Conflict("approve or reject this run instead")
            detail = dict(run.detail)
            self._move(run, "executing" if approved else "running")
        self._drive(run_id, self._next_input(run_id, detail))

    def _may_close(self, session: Session, run: m.AgentRun, at: str | None) -> bool:
        decidable = run.state == "failed" and at == "approval"
        return run.state in CLOSABLE and not decidable and not self.has_approval(session, run.id)

    def closable(self, run_id: str) -> bool:
        at = self.waiting_at(run_id)
        with self.deps.sessions() as session:
            run = session.get(m.AgentRun, run_id)
            return run is not None and self._may_close(session, run, at)

    def close(self, run_id: str, user: str) -> None:
        """Give up on a run that cannot go forward. Nothing has been ordered, and nothing will be."""
        at = self.waiting_at(run_id)
        with self.deps.sessions() as session:
            run = self._locked(session, run_id, CLOSABLE)
            if not self._may_close(session, run, at):
                raise Conflict("this run has a plan to decide or orders already, so it cannot be closed")
            session.add(m.AuditLog(actor=user, action="close", detail={"run_id": run_id}))
            self._move(run, "rejected", rejection={"by": user, "reason": None}, resume=None)
            # these two ask the reader to do something that is no longer possible
            run.flags = [f for f in run.flags if f not in ("intake_failed", "critic_failed")]

    def _reject(self, run_id: str, reason: str | None, user: str) -> None:
        at = self.waiting_at(run_id)
        value = {"approve": False}
        with self.deps.sessions() as session:
            run = self._locked(session, run_id, DECIDABLE)
            if self.has_approval(session, run_id):
                raise Conflict("orders were already created for this run, so it cannot be rejected")
            session.add(m.AuditLog(
                actor=user, action="reject", detail={"run_id": run_id, "reason": reason}))
            rejection = {"by": user, "reason": reason}
            if at == "approval":
                self._move(run, "running", rejection=rejection, resume={"at": at, "value": value})
            else:  # it failed earlier, so there is no pause to answer: just close it
                self._move(run, "rejected", rejection=rejection)
        if at == "approval":
            self._drive(run_id, Command(resume=value))

    def decide(self, run_id: str, decision: Decision, user: str) -> None:
        if not decision.approve:
            self._reject(run_id, decision.reason, user)
            return
        if decision.strategy is None or decision.expected_hash is None:
            raise Conflict("an approval names the strategy and the plan the approver saw")

        at = self.waiting_at(run_id)
        with self.deps.sessions() as session:
            detail = dict(self._locked(session, run_id, DECIDABLE).detail)
        if at != "approval":
            raise Conflict("this run is not waiting for approval")

        def current() -> Any:
            return build_input(
                self.deps, Disruption.model_validate(detail["disruption"]),
                detail.get("excluded_suppliers", []), detail.get("changes", []))

        try:
            with self.deps.sessions() as session:
                run = self._locked(session, run_id, DECIDABLE)
                if self.has_approval(session, run_id):
                    raise Conflict("orders were already created for this run")
                record = approve(session, run_id, decision.strategy, user, decision.reason,
                                 decision.expected_hash, current)
                execute(session, record.id)
                value = {"approve": True, "approval_id": record.id}
                self._move(run, "executing", resume={"at": "approval", "value": value})
        except Stale:
            self._resume(run_id, DECIDABLE, "approval", {"stale": True})
            raise
        except (OrderNotOpen, UnknownReference) as error:
            self._claim(run_id, DECIDABLE, "rejected")
            self.store.update(run_id, flag="disruption_closed")
            raise Conflict(f"an order in this delay has been received or removed ({error}). "
                           "Nothing was ordered and the run is closed.") from error
        except (Conflict, KeyError, NotApprovable, ReasonRequired):
            raise
        except Exception:
            self.store.update(run_id, state="failed", flag="execution_failed")
            raise
        self._drive(run_id, Command(resume=value))

    def recover(self) -> None:
        """Continue runs that were in flight when the process stopped."""
        with self.deps.sessions() as session:
            pending = [(r.id, dict(r.detail)) for r in session.scalars(
                select(m.AgentRun).where(m.AgentRun.state.in_(ACTIVE)))]
        for run_id, detail in pending:
            try:
                self._drive(run_id, self._next_input(run_id, detail))
            except Exception:
                log.exception("run %s could not be resumed", run_id)
