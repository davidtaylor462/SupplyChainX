from typing import Any

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import delete

from supplychainx.api.auth import create_user
from supplychainx.api.main import create_app
from supplychainx.data.generate import DEMO
from supplychainx.db import models as m
from supplychainx.workflow.graph import Deps

PASSWORD = "test-only-password"
FORM = {"disruption": DEMO.model_dump()}


@pytest.fixture
def client(deps: Deps):
    deps.settings.jwt_secret = "test-only-secret-of-sufficient-length"
    with deps.sessions() as s:
        s.execute(delete(m.User))
        for role in ("viewer", "planner", "approver"):
            create_user(s, role, PASSWORD, role)
    with TestClient(create_app(deps, InMemorySaver())) as test_client:
        yield test_client


def auth(client: TestClient, role: str) -> dict[str, str]:
    response = client.post("/auth/login", json={"username": role, "password": PASSWORD})
    return {"Authorization": f"Bearer {response.json()['token']}"}


ROLE_MATRIX = [
    ("get", "/runs", None, "viewer"),
    ("get", "/inventory", None, "viewer"),
    ("get", "/suppliers", None, "viewer"),
    ("get", "/orders", None, "viewer"),
    ("post", "/disruptions", FORM, "planner"),
    ("post", "/runs/x/confirm", DEMO.model_dump(), "planner"),
    ("post", "/runs/x/review", None, "planner"),
    ("post", "/runs/x/retry", None, "planner"),
    ("post", "/runs/x/close", None, "planner"),
    ("post", "/runs/x/approval", {"approve": False}, "approver"),
]
RANK = ["viewer", "planner", "approver"]


@pytest.mark.parametrize("method,path,body,needed", ROLE_MATRIX)
def test_roles(client: TestClient, method: str, path: str, body: Any, needed: str) -> None:
    kwargs = {"json": body} if body else {}
    assert client.request(method, path, **kwargs).status_code == 401
    for role in RANK[: RANK.index(needed)]:
        assert client.request(method, path, headers=auth(client, role), **kwargs).status_code == 403


def test_wrong_password_and_forged_token(client: TestClient) -> None:
    bad = client.post("/auth/login", json={"username": "viewer", "password": "nope"})
    assert bad.status_code == 401
    assert client.get("/runs", headers={"Authorization": "Bearer abc.def.ghi"}).status_code == 401


@pytest.mark.parametrize("days", [0, -1, 181])
def test_bad_delay_is_rejected(client: TestClient, days: int) -> None:
    body = {"disruption": {**DEMO.model_dump(), "delay_days": days}}
    response = client.post("/disruptions", json=body, headers=auth(client, "planner"))
    assert response.status_code == 422 and "delay_days" in response.text


@pytest.mark.parametrize("change", [{"supplier_id": "SUP-99"}, {"po_ids": ["PO-9999"]}, {"po_ids": []}])
def test_unknown_references_are_rejected(client: TestClient, change: dict[str, Any]) -> None:
    body = {"disruption": {**DEMO.model_dump(), **change}}
    assert client.post("/disruptions", json=body, headers=auth(client, "planner")).status_code == 422


def test_end_to_end(client: TestClient) -> None:
    planner, approver = auth(client, "planner"), auth(client, "approver")
    run_id = client.post("/disruptions", json=FORM, headers=planner).json()["run_id"]
    run = client.get(f"/runs/{run_id}", headers=planner).json()
    assert run["state"] == "awaiting_approval" and len(run["strategies"]) == 4
    assert run["steps"] and run["evidence"] and run["report"]
    assert run["decidable"] is True and run["retryable"] is False
    assert client.post(f"/runs/{run_id}/retry", headers=planner).status_code == 409

    events = client.get(f"/runs/{run_id}/events", headers=planner).text
    assert "event: step" in events and '"state": "awaiting_approval"' in events

    chosen = next(s for s in run["strategies"]
                  if s["plan"]["strategy"] == run["recommendation"]["strategy"])
    body = {"approve": True, "strategy": chosen["plan"]["strategy"], "reason": "checked",
            "expected_hash": "something else"}
    stale = client.post(f"/runs/{run_id}/approval", json=body, headers=approver)
    assert stale.status_code == 409 and stale.json()["code"] == "stale"

    run = client.get(f"/runs/{run_id}", headers=planner).json()
    body["expected_hash"] = next(s for s in run["strategies"]
                                 if s["plan"]["strategy"] == body["strategy"])["snapshot_hash"]
    assert client.post(f"/runs/{run_id}/approval", json=body, headers=approver).status_code == 200
    assert client.get(f"/runs/{run_id}", headers=planner).json()["state"] == "completed"
    assert client.post(f"/runs/{run_id}/approval", json=body, headers=approver).status_code == 409
    assert "## " in client.get(f"/runs/{run_id}/report", headers=planner).json()["report"]
    assert client.get("/runs", headers=planner).json()[0]["id"] == run_id


def test_a_planner_can_close_a_notice_nobody_confirmed(client: TestClient) -> None:
    planner = auth(client, "planner")
    body = {"notice": "Supplier SUP-01: orders PO-0001 and PO-0002 will arrive 10 days late."}
    run_id = client.post("/disruptions", json=body, headers=planner).json()["run_id"]
    assert client.get(f"/runs/{run_id}", headers=planner).json()["closable"] is True
    assert client.post(f"/runs/{run_id}/close", headers=planner).status_code == 200
    run = client.get(f"/runs/{run_id}", headers=planner).json()
    assert (run["state"], run["closable"]) == ("rejected", False)
    assert client.post(f"/runs/{run_id}/close", headers=planner).status_code == 409


def test_missing_run_is_404(client: TestClient) -> None:
    assert client.get("/runs/nope", headers=auth(client, "viewer")).status_code == 404
