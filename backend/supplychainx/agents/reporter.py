"""Writes the prose; the server supplies every figure from stored evidence."""

import re
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from supplychainx.agents.runtime import AgentSpec, LLMClient, StepRecord, run_agent
from supplychainx.agents.tools import ReadTools
from supplychainx.evidence import EvidenceStore


class Section(BaseModel):
    title: str
    body: str


class ReportDraft(BaseModel):
    sections: list[Section]


class StrategySummary(BaseModel):
    strategy: str
    evidence_id: str
    cost_vs_wait_cents: int
    spend_cents: int
    lost_units: float
    worst_service: float
    service_target: float
    meets_target: bool
    risk: str
    verdict: str


class RunSummary(BaseModel):
    supplier_id: str
    po_ids: list[str]
    delay_days: int
    recommended: str | None
    meets_target: bool
    strategies: list[StrategySummary]
    outcome: dict[str, Any] | None = None  # filled after execution, with its own evidence_id


class BadReference(ValueError):
    pass


PLACEHOLDER = re.compile(r"\{\{ev:(ev-[0-9a-z]+)\.([a-z0-9_.]+)\}\}")
IDENTIFIER = re.compile(r"\b(?:SKU|SUP|WH|PO|TO)-\d+\b")


def _format(field: str, value: Any) -> str:
    if field.endswith("_cents"):
        return f"{'-' if value < 0 else ''}${abs(value) / 100:,.2f}"
    if "service" in field or field.endswith("_share"):
        return f"{value:.1%}"
    if isinstance(value, float):
        return f"{value:,.1f}"
    return str(value)


def _fill(text: str, evidence: EvidenceStore) -> str:
    bare = IDENTIFIER.sub("", PLACEHOLDER.sub("", text))
    if "{{" in bare or re.search(r"\d", bare):
        raise BadReference(f"a number or placeholder is not backed by evidence: {text[:80]!r}")

    def replace(match: re.Match[str]) -> str:
        evidence_id, path = match.groups()
        try:
            value: Any = evidence.get(evidence_id).payload
            for part in path.split("."):
                value = value[part]
        except (KeyError, TypeError) as error:
            raise BadReference(f"no evidence for {match.group(0)}") from error
        return _format(path.split(".")[-1], value)

    return PLACEHOLDER.sub(replace, text)


def render(draft: ReportDraft, evidence: EvidenceStore) -> str:
    return "\n\n".join(
        f"## {_fill(s.title, evidence)}\n\n{_fill(s.body, evidence)}" for s in draft.sections
    )


SYSTEM = """You write a short recovery report for an operations manager: what happened, the options,
the recommendation and its trade-offs, and, if an outcome is given, what was done.
Never type a number. Every figure must be a placeholder {{ev:<evidence_id>.<field>}} using the ids and
field names in the data you are given, for example {{ev:ev-1a2b3c4d5e.spend_cents}}. Money, percentages
and counts are formatted for you. Product, supplier, warehouse and order ids may be written as they are.
Plain headings and short paragraphs. Say plainly when an option misses the service target."""


def run_reporter(
    client: LLMClient,
    tools: ReadTools | None,
    summary: RunSummary,
    record: Callable[[StepRecord], None],
    model: str,
) -> ReportDraft:
    spec = AgentSpec(
        name="reporter", system=SYSTEM, output_model=ReportDraft,
        tools=tuple(t for t in (tools.all() if tools else []) if t.name == "evidence_lookup"),
    )
    return run_agent(client, spec, summary.model_dump_json(), record, model)


def template_report(summary: RunSummary) -> str:
    lines = [
        "## Disruption",
        f"{summary.supplier_id} delayed {', '.join(summary.po_ids)} by {summary.delay_days} days.",
        "## Options",
    ]
    lines += [
        f"- {s.strategy}: spend {_format('spend_cents', s.spend_cents)}, "
        f"cost versus waiting {_format('cost_vs_wait_cents', s.cost_vs_wait_cents)}, "
        f"lost units {s.lost_units:,.0f}, worst product service {s.worst_service:.1%}, "
        f"risk {s.risk}, review {s.verdict}"
        for s in summary.strategies
    ]
    note = "" if summary.meets_target else " (misses the service target)"
    lines += ["## Recommendation", f"{summary.recommended or 'none'}{note}"]
    if summary.outcome:
        lines += ["## Outcome"]
        lines += [f"- {k}: {_format(k, v)}" for k, v in summary.outcome.items() if k != "evidence_id"]
    return "\n\n".join(lines)
