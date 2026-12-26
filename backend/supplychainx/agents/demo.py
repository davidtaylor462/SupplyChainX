"""Scripted agent answers for fake mode and tests. Never a substitute for the real agents."""

import json
import re
from collections.abc import Callable
from typing import Any

from anthropic.types.beta import BetaMessage

from supplychainx.agents import critic, intake, reporter, supplier_analyst
from supplychainx.agents.fake import FakeClient, Scripted, text_message

Responder = Callable[[dict[str, Any]], Scripted]


def _intake(request: dict[str, Any]) -> BetaMessage:
    notice = request["messages"][0]["content"].split("<notice>")[1]
    supplier = re.search(r"SUP-\d+", notice)
    days = re.search(r"(\d+)[ -]days?", notice)
    return text_message({
        "supplier_id": supplier.group(0) if supplier else None,
        "po_ids": re.findall(r"PO-\d+", notice),
        "delay_days": int(days.group(1)) if days else None,
        "missing": [],
    })


def _analyst(request: dict[str, Any]) -> BetaMessage:
    suppliers = json.loads(request["messages"][0]["content"].split(": ", 1)[1])
    return text_message({"verdicts": [
        {"supplier_id": s, "decision": "exclude" if s == "SUP-07" else "use",
         "reason": "Scripted answer: repeated late deliveries." if s == "SUP-07"
         else "Scripted answer: no concern.", "evidence_ids": []}
        for s in suppliers
    ]})


def _critic(request: dict[str, Any]) -> BetaMessage:
    bundle = json.loads(request["messages"][0]["content"])
    return text_message({"reviews": [
        {"strategy": p["strategy"], "verdict": "pass", "findings": []}
        for p in bundle["plans"] if p["status"] in ("optimal", "feasible")
    ], "changes": []})


def _reporter(request: dict[str, Any]) -> BetaMessage:
    data = json.loads(request["messages"][0]["content"])

    def ref(evidence_id: str, field: str) -> str:
        return f"{{{{ev:{evidence_id}.{field}}}}}"

    options = " ".join(
        f"{s['strategy']}: spend {ref(s['evidence_id'], 'spend_cents')}, "
        f"worst service {ref(s['evidence_id'], 'worst_service')}."
        for s in data["strategies"]
    )
    sections = [
        {"title": "Disruption", "body": f"{data['supplier_id']} is late. Scripted report."},
        {"title": "Options", "body": options},
        {"title": "Recommendation", "body": str(data["recommended"])},
    ]
    if data.get("outcome"):
        evidence_id = data["outcome"]["evidence_id"]
        sections.append({"title": "Outcome", "body":
                         f"Simulated lost units {ref(evidence_id, 'simulated_lost_units')}."})
    return text_message({"sections": sections})


class DemoClient(FakeClient):
    def __init__(self, overrides: dict[str, Responder] | None = None) -> None:
        responders: dict[str, Responder] = {
            "intake": _intake, "supplier_analyst": _analyst, "critic": _critic, "reporter": _reporter,
            **(overrides or {}),
        }
        systems = {
            intake.SYSTEM: "intake", supplier_analyst.SYSTEM: "supplier_analyst",
            critic.SYSTEM: "critic", reporter.SYSTEM: "reporter",
        }
        super().__init__(lambda request: responders[systems[request["system"]]](request))
