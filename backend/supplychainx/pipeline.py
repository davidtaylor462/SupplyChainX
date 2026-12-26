"""The deterministic chain: solve every strategy, check it, simulate it, recommend."""

from pydantic import BaseModel

from supplychainx.domain import Plan, PlanningInput, Strategy
from supplychainx.optimization.check import Violation, check_plan
from supplychainx.optimization.model import solve
from supplychainx.simulation.recommend import Recommendation, recommend
from supplychainx.simulation.simulator import SimConfig, SimResult, simulate


class Outcome(BaseModel):
    plans: list[Plan]
    violations: dict[Strategy, list[Violation]]
    sims: list[SimResult]
    recommendation: Recommendation


def evaluate(inp: PlanningInput, slips: dict[str, list[int]], cfg: SimConfig) -> Outcome:
    plans = [solve(inp, strategy, cfg.costs) for strategy in Strategy]
    violations = {p.strategy: check_plan(inp, p) for p in plans}
    sims = [simulate(inp, p, slips, cfg) for p in plans if p.solved]
    blocked = {s for s, v in violations.items() if v}
    return Outcome(
        plans=plans, violations=violations, sims=sims,
        recommendation=recommend(plans, sims, inp.service_target, blocked),
    )


def format_table(outcome: Outcome) -> str:
    sims = {s.strategy: s for s in outcome.sims}
    wait = sims[Strategy.WAIT].cost_mean_cents if Strategy.WAIT in sims else 0
    lines = [f"{'strategy':22}{'status':10}{'vs waiting':>12}{'spend':>11}{'lost units':>12}"
             f"{'worst service':>15}{'risk':>8}"]
    for plan in outcome.plans:
        sim = sims.get(plan.strategy)
        if sim is None:
            lines.append(f"{plan.strategy.value:22}{plan.status.value:10}")
            continue
        worst = min(sim.service_by_product.values(), default=1.0)
        lines.append(
            f"{plan.strategy.value:22}{plan.status.value:10}{(sim.cost_mean_cents - wait) / 100:>+12,.0f}"
            f"{plan.spend_cents / 100:>11,.0f}{sim.lost_units_mean:>12,.0f}{worst:>15.1%}{sim.risk:>8}"
        )
    pick = outcome.recommendation
    lines.append(f"recommended: {pick.strategy.value if pick.strategy else 'none'}"
                 f"{'' if pick.meets_target else ' (misses target)'}")
    return "\n".join(lines)
