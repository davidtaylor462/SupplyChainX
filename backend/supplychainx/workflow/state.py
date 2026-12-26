"""Graph state (JSON-safe values only) and the run record that the API reads."""

import operator
from typing import Annotated, Any, TypedDict

from sqlalchemy import func, select

from supplychainx.agents.runtime import StepRecord
from supplychainx.db import models as m
from supplychainx.evidence import Sessions


class RunState(TypedDict, total=False):
    run_id: str
    notice: str | None
    disruption: dict[str, Any] | None
    excluded: list[str]
    changes: list[dict[str, Any]]
    input: dict[str, Any]
    plans: list[dict[str, Any]]
    sims: list[dict[str, Any]]
    violations: dict[str, list[dict[str, Any]]]
    reviews: dict[str, str]
    recommendation: dict[str, Any]
    revisions: int
    route: str
    approval_id: int
    log: Annotated[list[str], operator.add]


class RunStore:
    """Writes to agent_runs and agent_steps. Row locks keep parallel nodes from losing updates."""

    def __init__(self, sessions: Sessions) -> None:
        self.sessions = sessions

    def update(
        self,
        run_id: str,
        state: str | None = None,
        flag: str | None = None,
        clear: tuple[str, ...] = (),
        **detail: Any,
    ) -> None:
        with self.sessions() as session:
            run = session.get_one(m.AgentRun, run_id, with_for_update=True)
            if state:
                run.state = state
            flags = [f for f in run.flags if f not in clear and f != flag]
            run.flags = [*flags, flag] if flag else flags
            if detail:
                run.detail = {**run.detail, **detail}

    def step(self, run_id: str, record: StepRecord) -> None:
        with self.sessions() as session:
            session.get_one(m.AgentRun, run_id, with_for_update=True)
            last = session.scalar(select(func.coalesce(func.max(m.AgentStep.seq), 0))
                                  .where(m.AgentStep.run_id == run_id)) or 0
            session.add(m.AgentStep(run_id=run_id, seq=last + 1, **record.model_dump()))
