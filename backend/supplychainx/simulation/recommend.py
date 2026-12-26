"""Pick a strategy from simulated figures."""

from pydantic import BaseModel

from supplychainx.domain import Plan, Strategy
from supplychainx.simulation.simulator import SimResult

# Ties go to the option that does the least.
PREFERENCE = [Strategy.WAIT, Strategy.TRANSFER, Strategy.ALTERNATIVE, Strategy.COMBINED]


class Recommendation(BaseModel):
    strategy: Strategy | None
    meets_target: bool


def meets(sim: SimResult, target: float) -> bool:
    return all(level >= target for level in sim.service_by_product.values())


def recommend(
    plans: list[Plan], sims: list[SimResult], target: float, blocked: set[Strategy] | None = None
) -> Recommendation:
    usable = {p.strategy for p in plans if p.solved} - (blocked or set())
    candidates = [s for s in sims if s.strategy in usable]
    if not candidates:
        return Recommendation(strategy=None, meets_target=False)
    qualifying = [s for s in candidates if meets(s, target)]
    if qualifying:
        best = min(qualifying, key=lambda s: (s.cost_mean_cents, PREFERENCE.index(s.strategy)))
        return Recommendation(strategy=best.strategy, meets_target=True)
    best = min(
        candidates,
        key=lambda s: (
            -min(s.service_by_product.values(), default=1.0),
            s.cost_mean_cents,
            PREFERENCE.index(s.strategy),
        ),
    )
    return Recommendation(strategy=best.strategy, meets_target=False)
