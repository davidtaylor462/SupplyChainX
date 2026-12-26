from collections.abc import AsyncIterator, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel
from sqlalchemy import make_url

from supplychainx.agents.demo import DemoClient
from supplychainx.agents.runtime import AnthropicClient
from supplychainx.api.auth import Identity, issue_token, verify_password
from supplychainx.api.routes import data, disruptions, runs
from supplychainx.config import settings
from supplychainx.db import models as m
from supplychainx.db.repository import OrderNotOpen, UnknownReference
from supplychainx.db.session import session_scope
from supplychainx.execution.erp import NotApprovable, ReasonRequired, Stale
from supplychainx.forecasting.model import MODEL_PATH, ForecastModel
from supplychainx.workflow.graph import Deps
from supplychainx.workflow.runner import Conflict, Runner

MIN_SECRET_LENGTH = 32

ERRORS: list[tuple[type[Exception], int, str]] = [
    (UnknownReference, 422, "unknown_reference"),
    (OrderNotOpen, 422, "order_not_open"),
    (ReasonRequired, 422, "reason_required"),
    (Stale, 409, "stale"),
    (NotApprovable, 409, "not_approvable"),
    (Conflict, 409, "conflict"),
    (KeyError, 404, "not_found"),
]


class Login(BaseModel):
    username: str
    password: str


class Token(BaseModel):
    token: str
    role: str


class Meta(BaseModel):
    llm_mode: str


def create_app(
    deps: Deps | None = None,
    checkpointer: BaseCheckpointSaver[Any] | None = None,
    submit: Callable[[Callable[[], None]], Any] | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        pool: ConnectionPool[Any] | None = None
        executor: ThreadPoolExecutor | None = None
        if deps is not None and checkpointer is not None:
            app.state.deps = deps
            app.state.runner = Runner(deps, checkpointer, **({"submit": submit} if submit else {}))
        else:
            config = settings()
            if len(config.jwt_secret) < MIN_SECRET_LENGTH:
                raise RuntimeError("set SCX_JWT_SECRET to at least 32 characters (make env)")
            if not MODEL_PATH.exists():
                raise RuntimeError("no forecast model: run `scx train` first")
            client = DemoClient() if config.llm_mode == "fake" else AnthropicClient()
            app.state.deps = Deps(session_scope, client, ForecastModel.load(MODEL_PATH), config)
            url = make_url(config.database_url).set(drivername="postgresql")
            pool = ConnectionPool(
                url.render_as_string(hide_password=False),
                kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": 0},
            )
            saver = PostgresSaver(pool)
            saver.setup()
            executor = ThreadPoolExecutor(max_workers=2)
            app.state.runner = Runner(app.state.deps, saver, submit=executor.submit)
            app.state.runner.recover()
        try:
            yield
        finally:
            app.state.runner.stop()
            if executor:
                executor.shutdown(wait=False, cancel_futures=True)
            if pool:
                pool.close()

    app = FastAPI(title="SupplyChainX", lifespan=lifespan)

    def handler(status: int, code: str) -> Callable[[Request, Exception], JSONResponse]:
        def respond(_: Request, error: Exception) -> JSONResponse:
            return JSONResponse({"code": code, "detail": str(error)}, status_code=status)

        return respond

    for error_type, status, code in ERRORS:
        app.add_exception_handler(error_type, handler(status, code))

    @app.post("/auth/login")
    def login(body: Login, request: Request) -> Token:
        state = request.app.state
        with state.deps.sessions() as session:
            user = session.get(m.User, body.username)
            if user is None or not verify_password(body.password, user.password_hash):
                raise HTTPException(401, "wrong username or password")
            identity = Identity(username=user.username, role=user.role)
        return Token(token=issue_token(identity, state.deps.settings.jwt_secret), role=identity.role)

    @app.get("/meta")
    def meta(request: Request) -> Meta:
        return Meta(llm_mode=request.app.state.deps.settings.llm_mode)

    app.include_router(disruptions.router)
    app.include_router(runs.router)
    app.include_router(data.router)
    return app
