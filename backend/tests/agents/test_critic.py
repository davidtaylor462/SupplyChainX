import json

from supplychainx.agents.critic import (
    Change,
    CriticBundle,
    CriticReport,
    StrategyReview,
    apply_changes,
    run_critic,
    verdicts,
)
from supplychainx.agents.fake import FakeClient, text_message, tool_message
from supplychainx.domain import CostConfig, Stock, Strategy
from supplychainx.optimization.check import Violation
from supplychainx.optimization.model import solve

from ..factories import tiny_input

PLANS = [solve(tiny_input(), s, CostConfig()) for s in (Strategy.WAIT, Strategy.TRANSFER)]


def review(strategy: Strategy, verdict: str = "pass") -> StrategyReview:
    return StrategyReview(strategy=strategy, verdict=verdict, findings=[])  # type: ignore[arg-type]


def test_a_violation_forces_block() -> None:
    report = CriticReport(reviews=[review(Strategy.WAIT), review(Strategy.TRANSFER)], changes=[])
    violations = {Strategy.TRANSFER: [Violation(code="donor_stock", message="x")]}
    assert verdicts(report, violations, PLANS) == {Strategy.WAIT: "pass", Strategy.TRANSFER: "block"}


def test_an_omitted_strategy_is_unreviewed() -> None:
    report = CriticReport(reviews=[review(Strategy.WAIT, "concerns")], changes=[])
    assert verdicts(report, {}, PLANS) == {Strategy.WAIT: "concerns", Strategy.TRANSFER: "unreviewed"}


def test_changes_can_only_tighten() -> None:
    inp = tiny_input(safety_stock=[Stock(product_id="P1", warehouse_id="WH-2", qty=10)])

    def apply(kind: str, value: float | None = None, supplier: str | None = None):
        change = Change(kind=kind, supplier_id=supplier, value=value)  # type: ignore[arg-type]
        return apply_changes(inp, [change])

    assert apply("raise_service_target", 0.5).service_target == 0.95
    assert apply("raise_service_target", 0.99).service_target == 0.99
    assert apply("raise_service_target", 7).service_target == 1.0
    assert apply("raise_safety_stock", 0.5).safety_stock[0].qty == 10
    assert apply("raise_safety_stock", 2).safety_stock[0].qty == 20
    assert apply("exclude_supplier", supplier="SUP-2").excluded_supplier_ids == ["SUP-2"]


def test_critic_sees_figures_and_can_run_the_checker() -> None:
    bundle = CriticBundle.build(tiny_input(), PLANS, [], {})
    client = FakeClient([
        tool_message("check_plan_tool", {"strategy": "transfer"}),
        text_message(CriticReport(reviews=[review(Strategy.TRANSFER)], changes=[])),
    ])
    report = run_critic(client, None, tiny_input(), bundle, PLANS, lambda _: None, "m")
    assert report.reviews[0].verdict == "pass"
    tool_result = client.requests[1]["messages"][-1]["content"][0]["content"]
    assert json.loads(tool_result) == {"violations": []}
    sent = client.requests[0]["messages"][0]["content"]
    assert "lost_units" in sent and "reason" not in sent


def test_critic_sees_each_transfer_the_constraints_and_safety_stock() -> None:
    inp = tiny_input(safety_stock=[Stock(product_id="P1", warehouse_id="WH-2", qty=10)])
    plan = solve(inp, Strategy.TRANSFER, CostConfig())
    bundle = CriticBundle.build(inp, [plan], [], {})
    assert plan.transfers
    assert bundle.plans[0]["transfers"] == [t.model_dump(mode="json") for t in plan.transfers]
    assert bundle.plans[0]["constraints"] == plan.constraints
    assert bundle.situation["safety_stock"] == {"P1|WH-2": 10}
    assert bundle.situation["shipment_cost_cents"] == 5000
