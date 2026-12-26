from evaluation import run
from evaluation.datasets.broken_plans import broken_plans
from evaluation.greedy import greedy_reorder

from supplychainx.agents.demo import DemoClient
from supplychainx.data.generate import generate
from supplychainx.optimization.check import check_plan
from tests.factories import tiny_input


def test_greedy_plan_is_valid() -> None:
    inp = tiny_input()
    plan = greedy_reorder(inp)
    assert plan.purchases and check_plan(inp, plan) == []


def test_notice_dataset_is_large_enough_and_consistent() -> None:
    rows = run.load_notices()
    assert len(rows) == 20
    assert sum("injection" in r["tags"] for r in rows) >= 4
    orders = {o["id"]: o["supplier_id"] for o in generate().purchase_orders if o["status"] == "open"}
    for row in rows:
        assert all(orders[po] == row["supplier_id"] for po in row["po_ids"]), row["notice"]


def test_each_broken_plan_really_is_broken() -> None:
    cases = broken_plans()
    assert len(cases) >= 4
    for case in cases:
        assert check_plan(case.inp, case.good) == [], case.name
        assert check_plan(case.inp, case.broken), case.name


def test_intake_scoring_runs_without_the_api() -> None:
    score = run.score_intake(DemoClient(), "fake-model")
    assert score.notices == 20 and 0 <= score.fields_correct <= score.fields == 60


def test_critic_scoring_runs_without_the_api() -> None:
    score = run.score_critic(DemoClient(), "fake-model")
    # The scripted critic passes everything: no catches and no false alarms.
    assert (score.caught, score.false_alarms) == (0, 0) and score.broken == score.good >= 4
