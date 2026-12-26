"""Every figure shown to a person or an agent points at one of these records."""

import hashlib
import json
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any, Protocol

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from supplychainx.db import models as m

Sessions = Callable[[], AbstractContextManager[Session]]


class Evidence(BaseModel):
    id: str
    run_id: str
    kind: str
    source: str
    inputs_hash: str
    payload: dict[str, Any]


def _plain(value: BaseModel | dict[str, Any]) -> dict[str, Any]:
    raw = value.model_dump(mode="json") if isinstance(value, BaseModel) else value
    result: dict[str, Any] = json.loads(json.dumps(raw, default=str))
    return result


def digest(value: BaseModel | dict[str, Any]) -> str:
    canonical = json.dumps(_plain(value), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _record(
    run_id: str, kind: str, source: str, inputs: BaseModel | dict[str, Any],
    payload: BaseModel | dict[str, Any],
) -> Evidence:
    return Evidence(
        id=f"ev-{uuid.uuid4().hex[:10]}", run_id=run_id, kind=kind, source=source,
        inputs_hash=digest(inputs), payload=_plain(payload),
    )


class EvidenceStore(Protocol):
    def add(self, run_id: str, kind: str, source: str, inputs: BaseModel | dict[str, Any],
            payload: BaseModel | dict[str, Any]) -> str: ...
    def get(self, evidence_id: str) -> Evidence: ...
    def list(self, run_id: str) -> list[Evidence]: ...


class MemoryEvidenceStore:
    def __init__(self) -> None:
        self._items: dict[str, Evidence] = {}

    def add(self, run_id: str, kind: str, source: str, inputs: BaseModel | dict[str, Any],
            payload: BaseModel | dict[str, Any]) -> str:
        record = _record(run_id, kind, source, inputs, payload)
        self._items[record.id] = record
        return record.id

    def get(self, evidence_id: str) -> Evidence:
        return self._items[evidence_id]

    def list(self, run_id: str) -> list[Evidence]:
        return [e for e in self._items.values() if e.run_id == run_id]


class DbEvidenceStore:
    def __init__(self, sessions: Sessions) -> None:
        self._sessions = sessions

    def add(self, run_id: str, kind: str, source: str, inputs: BaseModel | dict[str, Any],
            payload: BaseModel | dict[str, Any]) -> str:
        record = _record(run_id, kind, source, inputs, payload)
        with self._sessions() as session:
            session.add(m.EvidenceRow(**record.model_dump()))
            session.flush()
        return record.id

    def get(self, evidence_id: str) -> Evidence:
        with self._sessions() as session:
            row = session.get(m.EvidenceRow, evidence_id)
            if row is None:
                raise KeyError(evidence_id)
            return Evidence.model_validate(row, from_attributes=True)

    def list(self, run_id: str) -> list[Evidence]:
        query = select(m.EvidenceRow).where(m.EvidenceRow.run_id == run_id)
        with self._sessions() as session:
            rows = session.scalars(query.order_by(m.EvidenceRow.created_at, m.EvidenceRow.seq))
            return [Evidence.model_validate(r, from_attributes=True) for r in rows]
