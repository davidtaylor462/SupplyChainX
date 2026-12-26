import json
from contextlib import nullcontext

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from supplychainx.agents.fake import FakeClient, text_message
from supplychainx.agents.supplier_analyst import run_supplier_analyst
from supplychainx.agents.tools import ReadTools
from supplychainx.data.generate import AS_OF
from supplychainx.db import models as m
from supplychainx.evidence import MemoryEvidenceStore


def verdict(supplier: str, decision: str = "exclude") -> dict[str, object]:
    return {"supplier_id": supplier, "decision": decision, "reason": "late", "evidence_ids": []}


def analyse(verdicts: list[dict[str, object]]):
    client = FakeClient([text_message({"verdicts": verdicts})])
    return run_supplier_analyst(client, None, ["SUP-02", "SUP-07"], lambda _: None, "m")


def test_verdicts_for_unrequested_suppliers_are_dropped() -> None:
    result = analyse([verdict("SUP-02"), verdict("SUP-07"), verdict("SUP-99")])
    assert [v.supplier_id for v in result.verdicts] == ["SUP-02", "SUP-07"]
    assert result.excluded == ["SUP-02", "SUP-07"] and result.unassessed == []


def test_a_supplier_without_a_verdict_is_used_and_flagged() -> None:
    result = analyse([verdict("SUP-07")])
    assert result.excluded == ["SUP-07"] and result.unassessed == ["SUP-02"]


def test_tools_record_evidence(seeded: Session) -> None:
    store = MemoryEvidenceStore()
    tools = {t.name: t for t in ReadTools(lambda: nullcontext(seeded), store, "run-1").all()}
    history = json.loads(tools["delivery_history"].call({"supplier_id": "SUP-07"}))
    assert history["deliveries"] == 40 and history["late_share"] > 0.4
    assert store.get(history["evidence_id"]).payload["deliveries"] == 40
    profile = json.loads(tools["supplier_profile"].call({"supplier_id": "SUP-07"}))
    assert "quality holds" in profile["notes"]
    assert json.loads(tools["price_and_capacity"].call({"supplier_id": "SUP-07"}))["offers"]
    assert json.loads(tools["query_inventory"].call({"product_id": "SKU-001"}))["stock"]
    looked_up = tools["evidence_lookup"].call({"evidence_id": history["evidence_id"]})
    assert json.loads(looked_up)["payload"]["deliveries"] == 40


def test_read_tools_cannot_write(seeded: Session) -> None:
    tools = ReadTools(lambda: nullcontext(seeded), MemoryEvidenceStore(), "run-1")
    with pytest.raises(DBAPIError):
        tools.read(lambda s: s.execute(text("UPDATE inventory SET qty = 0")))
    assert seeded.execute(text("SELECT max(qty) FROM inventory")).scalar_one() > 0


def test_the_capacity_tool_leaves_out_what_is_already_ordered(seeded: Session) -> None:
    tools = {t.name: t for t in ReadTools(
        lambda: nullcontext(seeded), MemoryEvidenceStore(), "run-1").all()}

    def first_offer() -> dict[str, int]:
        return json.loads(tools["price_and_capacity"].call({"supplier_id": "SUP-07"}))["offers"][0]

    before = first_offer()
    seeded.add(m.PurchaseOrder(id="PO-900001", supplier_id="SUP-07", order_date=AS_OF, due_date=AS_OF,
                               status="open", kind="recovery"))
    seeded.flush()
    seeded.add(m.PurchaseOrderLine(po_id="PO-900001", product_id=before["product_id"],
                                   warehouse_id="WH-1", qty=7, unit_price_cents=1))
    seeded.flush()
    assert first_offer()["capacity_units"] == before["capacity_units"] - 7
