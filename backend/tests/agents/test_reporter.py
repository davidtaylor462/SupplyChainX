import pytest

from supplychainx.agents.reporter import (
    BadReference,
    ReportDraft,
    RunSummary,
    Section,
    StrategySummary,
    render,
    template_report,
)
from supplychainx.evidence import MemoryEvidenceStore

STORE = MemoryEvidenceStore()
EV = STORE.add("run-1", "strategy", "simulator", {}, {
    "spend_cents": 540_000, "cost_vs_wait_cents": -1250, "worst_service": 0.968, "lost_units": 315.4,
})


def draft(body: str, title: str = "Summary") -> ReportDraft:
    return ReportDraft(sections=[Section(title=title, body=body)])


def test_values_are_substituted_and_formatted() -> None:
    body = (f"SKU-001 spends {{{{ev:{EV}.spend_cents}}}}, change {{{{ev:{EV}.cost_vs_wait_cents}}}}, "
            f"service {{{{ev:{EV}.worst_service}}}}, lost {{{{ev:{EV}.lost_units}}}}.")
    assert render(draft(body), STORE) == (
        "## Summary\n\nSKU-001 spends $5,400.00, change -$12.50, service 96.8%, lost 315.4."
    )


@pytest.mark.parametrize(
    "body",
    ["cost {{ev:ev-nope.spend_cents}}", f"cost {{{{ev:{EV}.missing}}}}", "cost is $5,400",
     "cost {{ev:broken}}"],
)
def test_bad_references_and_typed_numbers_are_rejected(body: str) -> None:
    with pytest.raises(BadReference):
        render(draft(body), STORE)


def test_numbers_in_titles_are_rejected() -> None:
    with pytest.raises(BadReference):
        render(draft("fine", title="Save 40%"), STORE)


def test_template_report_uses_the_same_figures() -> None:
    summary = RunSummary(
        supplier_id="SUP-01", po_ids=["PO-0001"], delay_days=10, recommended="combined", meets_target=True,
        strategies=[StrategySummary(
            strategy="combined", evidence_id=EV, cost_vs_wait_cents=-1250, spend_cents=540_000,
            lost_units=315.4, worst_service=0.968, service_target=0.95,
            meets_target=True, risk="high", verdict="pass",
        )],
    )
    report = template_report(summary)
    assert "combined" in report and "$5,400.00" in report and "96.8%" in report
