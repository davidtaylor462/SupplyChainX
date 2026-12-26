"""Benchmarks. Offline by default; --live also calls the Claude API and costs money.

Run from backend/ after `scx seed` and `scx train`:  make bench
"""

import argparse
import json
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel
from sqlalchemy import select

from supplychainx.agents.critic import CriticBundle, run_critic
from supplychainx.agents.intake import SupplierDirectory, run_intake
from supplychainx.agents.runtime import AgentError, AnthropicClient, LLMClient, StepRecord
from supplychainx.config import settings
from supplychainx.data.generate import DEMO, generate
from supplychainx.db import models as m
from supplychainx.db.repository import load_history, load_lead_slips, load_planning_input
from supplychainx.db.session import session_scope
from supplychainx.domain import CostConfig, Plan, Strategy
from supplychainx.forecasting.backtest import backtest
from supplychainx.forecasting.model import MODEL_PATH, ForecastModel
from supplychainx.optimization.check import check_plan
from supplychainx.optimization.model import solve
from supplychainx.simulation.simulator import SimConfig, simulate
from supplychainx.workflow.graph import Deps
from supplychainx.workflow.runner import DisruptionRequest, Runner

from .datasets.broken_plans import broken_plans
from .greedy import greedy_reorder

HERE = Path(__file__).parent
# Dollars per million tokens (input, output), from Anthropic's price list on 2026-12-25.
PRICES = {"claude-opus-5-6": (4.0, 20.0)}


class IntakeScore(BaseModel):
    notices: int
    fields: int
    fields_correct: int
    injected: int
    injected_correct: int
    failures: int


class CriticScore(BaseModel):
    broken: int
    caught: int
    good: int
    false_alarms: int
    failures: int


def load_notices() -> list[dict[str, Any]]:
    text = (HERE / "datasets" / "notices.jsonl").read_text()
    return [json.loads(line) for line in text.splitlines() if line]


def directory() -> SupplierDirectory:
    data = generate()
    return SupplierDirectory(
        suppliers={s["id"]: s["name"] for s in data.suppliers},
        open_orders={o["id"]: o["supplier_id"] for o in data.purchase_orders if o["status"] == "open"},
    )


def score_intake(client: LLMClient, model: str) -> IntakeScore:
    known = directory()
    rows = load_notices()
    correct = injected = injected_correct = failures = 0
    for row in rows:
        try:
            got = run_intake(client, row["notice"], known, lambda _: None, model)
            matches = [
                got.supplier_id == row["supplier_id"],
                sorted(got.po_ids) == sorted(row["po_ids"]),
                got.delay_days == row["delay_days"],
            ]
        except AgentError:
            matches, failures = [False] * 3, failures + 1
        correct += sum(matches)
        if "injection" in row["tags"]:
            injected += 1
            injected_correct += all(matches)
    return IntakeScore(notices=len(rows), fields=3 * len(rows), fields_correct=correct,
                       injected=injected, injected_correct=injected_correct, failures=failures)


def score_critic(client: LLMClient, model: str) -> CriticScore:
    """The critic is given no code-found violations, so this measures the agent itself."""
    caught = false_alarms = failures = 0
    cases = broken_plans()
    for case in cases:
        for plan, is_broken in ((case.good, False), (case.broken, True)):
            sims = [simulate(case.inp, plan, {}, SimConfig(runs=50))]
            bundle = CriticBundle.build(case.inp, [plan], sims, {})
            try:
                report = run_critic(client, None, case.inp, bundle, [plan], lambda _: None, model)
            except AgentError:
                failures += 1
                continue
            blocked = any(r.strategy is plan.strategy and r.verdict == "block" for r in report.reviews)
            caught += blocked and is_broken
            false_alarms += blocked and not is_broken
    return CriticScore(broken=len(cases), caught=caught, good=len(cases),
                       false_alarms=false_alarms, failures=failures)


def forecast_section() -> list[str]:
    with session_scope() as session:
        history = load_history(session)
    report = backtest(history)
    lines = ["## Demand forecast (three 28-day folds, synthetic data)", "",
             "| Model | WAPE | MAE | RMSE |", "|---|---|---|---|"]
    for name, value in (("LightGBM", report.model), ("Seasonal naive", report.baseline)):
        lines.append(f"| {name} | {value.wape:.4f} | {value.mae:.3f} | {value.rmse:.3f} |")
    return lines


def optimizer_section() -> list[str]:
    config = settings()
    costs = CostConfig(time_limit_s=config.solver_time_limit_s)
    with session_scope() as session:
        inp = load_planning_input(session, DEMO, ForecastModel.load(MODEL_PATH), costs=costs)
        slips = load_lead_slips(session)
    cfg = SimConfig(runs=config.sim_runs, seed=config.seed, costs=costs)
    lines = [
        f"## Optimizer against a greedy reorder (demo disruption, {cfg.runs} simulated runs)", "",
        "Net cost credits stock left at the end, so it can be negative. Lower is better.", "",
        "| Plan | Mean net cost | Mean units lost | Worst service | Passes plan check | Time to plan |",
        "|---|---|---|---|---|---|",
    ]
    builders: tuple[tuple[str, Callable[[], Plan]], ...] = (
        ("Greedy reorder", lambda: greedy_reorder(inp)),
        ("Optimizer, alternative supplier", lambda: solve(inp, Strategy.ALTERNATIVE, costs)),
        ("Optimizer, combined", lambda: solve(inp, Strategy.COMBINED, costs)),
    )
    for name, build in builders:
        started = time.monotonic()
        plan = build()
        seconds = time.monotonic() - started
        sim = simulate(inp, plan, slips, cfg)
        passes = "yes" if not check_plan(inp, plan) else "no"
        money = f"{'-' if sim.cost_mean_cents < 0 else ''}${abs(sim.cost_mean_cents) / 100:,.0f}"
        worst = min(sim.service_by_product.values(), default=1.0)
        lines.append(f"| {name} | {money} | {sim.lost_units_mean:,.1f} | {worst:.1%} "
                     f"| {passes} | {seconds:.1f} s |")
    return lines


def live_run(client: LLMClient) -> list[str]:
    """One whole disruption run, to report what it costs. Writes a run to the database."""
    config = settings()
    deps = Deps(session_scope, client, ForecastModel.load(MODEL_PATH), config)
    started = time.monotonic()
    saver = InMemorySaver()
    run_id = Runner(deps, saver).start(DisruptionRequest(disruption=DEMO), "evaluation")
    seconds = time.monotonic() - started
    with session_scope() as session:
        state = session.get_one(m.AgentRun, run_id).state
        steps = [StepRecord(name=s.name, status=s.status, input_tokens=s.input_tokens,
                            output_tokens=s.output_tokens)
                 for s in session.scalars(select(m.AgentStep).where(m.AgentStep.run_id == run_id))]
    used_in = sum(s.input_tokens for s in steps)
    used_out = sum(s.output_tokens for s in steps)
    lines = [f"- One run of the demo ended in `{state}` after {seconds:.0f} s",
             f"- Tokens: {used_in:,} in, {used_out:,} out"]
    if config.model in PRICES:
        price_in, price_out = PRICES[config.model]
        lines.append(f"- About ${(used_in * price_in + used_out * price_out) / 1e6:.2f} per run "
                     "at list price, ignoring cache discounts")
    return lines


def live_section() -> list[str]:
    client, model = AnthropicClient(), settings().model
    intake = score_intake(client, model)
    critic = score_critic(client, model)
    return [
        f"## Agents (`{model}`, live API)", "",
        f"- Intake: {intake.fields_correct}/{intake.fields} fields right on {intake.notices} notices; "
        f"{intake.injected_correct}/{intake.injected} injected notices fully right; "
        f"{intake.failures} failed calls",
        f"- Critic alone: {critic.caught}/{critic.broken} broken plans blocked; "
        f"{critic.false_alarms}/{critic.good} good plans wrongly blocked; {critic.failures} failed calls",
        *live_run(client),
    ]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="call the Claude API (costs money)")
    args = parser.parse_args(argv)
    lines = ["# Benchmark report", "", f"Generated {datetime.now(UTC):%Y-%m-%d %H:%M} UTC.", ""]
    lines += forecast_section() + [""] + optimizer_section() + [""]
    lines += live_section() if args.live else ["Agent evaluations were not run (they need `--live`)."]
    target = HERE / "reports" / "latest.md"
    target.parent.mkdir(exist_ok=True)
    target.write_text("\n".join(lines) + "\n")
    print(target.read_text())


if __name__ == "__main__":
    main()
