from supplychainx.domain import CostConfig, Plan, SolveStatus, Strategy
from supplychainx.optimization.model import solve
from supplychainx.simulation.recommend import recommend
from supplychainx.simulation.simulator import SimConfig, SimResult, simulate

from ..factories import tiny_input

PLANS = [Plan(strategy=s, status=SolveStatus.OPTIMAL) for s in Strategy]


def sim(strategy: Strategy, cost: int, service: float) -> SimResult:
    return SimResult(
        strategy=strategy, cost_mean_cents=cost, cost_p50_cents=cost, cost_p90_cents=cost,
        lost_units_mean=0, service_by_product={"P1": service, "P2": 1.0}, order_lines_affected_mean=0,
        delay_days_mean=0, peak_utilization=0, stockout_probability=0, risk="low",
    )


SIMS = [
    sim(Strategy.WAIT, 100, 0.50), sim(Strategy.ALTERNATIVE, 900, 0.99),
    sim(Strategy.TRANSFER, 500, 0.96), sim(Strategy.COMBINED, 700, 0.99),
]


def test_cheapest_that_meets_the_target() -> None:
    result = recommend(PLANS, SIMS, 0.95)
    assert (result.strategy, result.meets_target) == (Strategy.TRANSFER, True)


def test_blocked_and_unsolved_are_skipped() -> None:
    assert recommend(PLANS, SIMS, 0.95, blocked={Strategy.TRANSFER}).strategy is Strategy.COMBINED
    unsolved = [p.model_copy(update={"status": SolveStatus.TIMEOUT})
                if p.strategy is Strategy.TRANSFER else p for p in PLANS]
    assert recommend(unsolved, SIMS, 0.95).strategy is Strategy.COMBINED


def test_none_meets_target_picks_best_worst_product() -> None:
    result = recommend(PLANS, SIMS, 0.999)
    assert (result.strategy, result.meets_target) == (Strategy.COMBINED, False)


def test_nothing_usable() -> None:
    assert recommend(PLANS, SIMS, 0.95, blocked=set(Strategy)).strategy is None


def test_no_shortage_recommends_wait() -> None:
    inp = tiny_input(on_hand={"WH-1": 200, "WH-2": 100})
    plans = [solve(inp, s, CostConfig()) for s in Strategy]
    sims = [simulate(inp, p, {}, SimConfig(runs=3)) for p in plans]
    assert recommend(plans, sims, 0.95).strategy is Strategy.WAIT
