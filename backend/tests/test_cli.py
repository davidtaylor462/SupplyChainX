from sqlalchemy.orm import Session

from supplychainx import cli
from supplychainx.data.generate import DEMO
from supplychainx.db.repository import load_lead_slips, load_planning_input
from supplychainx.forecasting.model import ForecastModel
from supplychainx.pipeline import evaluate, format_table
from supplychainx.simulation.simulator import SimConfig


def test_demo_analysis(seeded: Session, forecast_model: ForecastModel) -> None:
    inp = load_planning_input(seeded, DEMO, forecast_model)
    outcome = evaluate(inp, load_lead_slips(seeded), SimConfig(runs=20))
    assert [p.strategy.value for p in outcome.plans] == [
        "wait", "alternative_supplier", "transfer", "combined"
    ]
    assert all(p.solved for p in outcome.plans)
    assert all(v == [] for v in outcome.violations.values())
    assert outcome.recommendation.strategy is not None
    table = format_table(outcome)
    assert all(p.strategy.value in table for p in outcome.plans)
    skewed = [s.model_copy(update={"cost_mean_cents": 100_000 * (i + 1), "cost_p50_cents": 0})
              for i, s in enumerate(outcome.sims)]
    table = format_table(outcome.model_copy(update={"sims": skewed}))
    assert "+3,000" in table  # combined against waiting, on average cost


def test_init_env_writes_private_secrets_once(tmp_path, monkeypatch) -> None:
    path = tmp_path / ".env"
    monkeypatch.setattr(cli, "ENV_PATH", path)
    cli.main(["init-env"])
    written = path.read_text()
    assert path.stat().st_mode & 0o077 == 0
    assert "SCX_JWT_SECRET=" in written and "SCX_SEED_APPROVER_PASSWORD=" in written
    cli.main(["init-env"])
    assert path.read_text() == written
