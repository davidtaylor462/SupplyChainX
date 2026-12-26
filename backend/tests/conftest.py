import os
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, make_url, text
from sqlalchemy.orm import Session

from supplychainx.agents.demo import DemoClient
from supplychainx.config import Settings, settings
from supplychainx.data.generate import generate, load
from supplychainx.db.repository import load_history
from supplychainx.forecasting.model import ForecastModel, train
from supplychainx.workflow.graph import Deps


def _test_url() -> str:
    url = make_url(settings().database_url)
    return url.set(database=f"{url.database}_test").render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def db_url() -> Iterator[str]:
    test_url = _test_url()
    url = make_url(test_url)
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{url.database}" WITH (FORCE)'))
        conn.execute(text(f'CREATE DATABASE "{url.database}"'))
    admin.dispose()
    os.environ["SCX_DATABASE_URL"] = test_url
    settings.cache_clear()
    command.upgrade(Config("alembic.ini"), "head")
    yield test_url


@pytest.fixture(scope="session")
def engine(db_url: str) -> Iterator[Engine]:
    eng = create_engine(db_url)
    yield eng
    eng.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    """A session whose writes are rolled back after the test, including commits."""
    with engine.connect() as conn:
        outer = conn.begin()
        with Session(conn, join_transaction_mode="create_savepoint") as s:
            yield s
        outer.rollback()


@pytest.fixture(scope="session")
def seeded_engine(engine: Engine) -> Engine:
    with Session(engine) as s, s.begin():
        load(generate(), s)
    return engine


@pytest.fixture
def seeded(seeded_engine: Engine) -> Iterator[Session]:
    with seeded_engine.connect() as conn:
        outer = conn.begin()
        with Session(conn, join_transaction_mode="create_savepoint") as s:
            yield s
        outer.rollback()


@pytest.fixture(scope="session")
def forecast_model(seeded_engine: Engine) -> ForecastModel:
    with Session(seeded_engine) as s:
        return train(load_history(s), seed=42)


@pytest.fixture
def clean_workflow(seeded_engine: Engine) -> Iterator[Engine]:
    """For tests that commit: remove runs and recovery orders afterwards."""
    yield seeded_engine
    with seeded_engine.begin() as conn:
        conn.execute(text(
            "DELETE FROM shipments; DELETE FROM transfer_orders;"
            "DELETE FROM purchase_order_lines WHERE po_id IN "
            "(SELECT id FROM purchase_orders WHERE kind = 'recovery');"
            "DELETE FROM purchase_orders WHERE kind = 'recovery'"
        ))
        # not TRUNCATE ... CASCADE on approvals: purchase orders reference it and would be emptied too
        conn.execute(text("DELETE FROM approvals; ALTER SEQUENCE approvals_id_seq RESTART"))
        conn.execute(text(
            "TRUNCATE agent_steps, agent_runs, evidence, risk_events, demand_forecasts, simulation_runs,"
            " decisions, audit_logs RESTART IDENTITY CASCADE"
        ))


@pytest.fixture
def deps(clean_workflow: Engine, forecast_model: ForecastModel) -> Deps:
    @contextmanager
    def sessions() -> Iterator[Session]:
        with Session(clean_workflow) as s, s.begin():
            yield s

    return Deps(
        sessions=sessions, client=DemoClient(), model=forecast_model,
        settings=Settings(sim_runs=20, solver_time_limit_s=2.0),
    )
