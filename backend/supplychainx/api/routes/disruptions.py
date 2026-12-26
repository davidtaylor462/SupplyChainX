from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, model_validator

from supplychainx.api.auth import Identity, require_role
from supplychainx.domain import Disruption
from supplychainx.workflow.runner import DisruptionRequest

router = APIRouter()


class DisruptionIn(BaseModel):
    supplier_id: str
    po_ids: list[str] = Field(min_length=1)
    delay_days: int = Field(ge=1, le=180)

    def to_domain(self) -> Disruption:
        return Disruption(**self.model_dump())


class StartIn(BaseModel):
    notice: str | None = Field(default=None, min_length=1, max_length=5000)
    disruption: DisruptionIn | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> "StartIn":
        if (self.notice is None) == (self.disruption is None):
            raise ValueError("give either a notice or a disruption")
        return self


class Started(BaseModel):
    run_id: str


@router.post("/disruptions", status_code=201)
def start(body: StartIn, request: Request, who: Identity = Depends(require_role("planner"))) -> Started:
    disruption = body.disruption.to_domain() if body.disruption else None
    run_id = request.app.state.runner.start(
        DisruptionRequest(notice=body.notice, disruption=disruption), who.username)
    return Started(run_id=run_id)


@router.post("/runs/{run_id}/confirm")
def confirm(
    run_id: str, body: DisruptionIn, request: Request, _: Identity = Depends(require_role("planner"))
) -> Started:
    request.app.state.runner.confirm(run_id, body.to_domain())
    return Started(run_id=run_id)
