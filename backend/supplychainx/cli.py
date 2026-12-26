import argparse
import secrets
from pathlib import Path

from supplychainx.api.auth import create_user
from supplychainx.config import settings
from supplychainx.data.generate import DEMO, generate, load
from supplychainx.db.repository import load_history, load_lead_slips, load_planning_input
from supplychainx.db.session import session_scope
from supplychainx.domain import Disruption
from supplychainx.forecasting.backtest import backtest
from supplychainx.forecasting.model import MODEL_PATH, ForecastModel, train
from supplychainx.pipeline import evaluate, format_table
from supplychainx.simulation.simulator import SimConfig


def seed(_: argparse.Namespace) -> None:
    dataset = generate()
    with session_scope() as session:
        load(dataset, session)
    for name, rows in vars(dataset).items():
        print(f"{name}: {len(rows)}")
    config = settings()
    passwords = {"viewer": config.seed_viewer_password, "planner": config.seed_planner_password,
                 "approver": config.seed_approver_password}
    with session_scope() as session:
        for role, password in passwords.items():
            if password:
                create_user(session, role, password, role)
                print(f"user {role}: password from SCX_SEED_{role.upper()}_PASSWORD")
            else:
                print(f"user {role}: skipped, SCX_SEED_{role.upper()}_PASSWORD is not set")


ENV_PATH = Path(__file__).resolve().parents[2] / ".env"


def init_env(_: argparse.Namespace) -> None:
    """Write a local .env with random secrets. Never overwrites."""
    path = ENV_PATH
    if path.exists():
        print(f"{path} already exists; left as it is")
        return
    names = ("SCX_JWT_SECRET", "SCX_SEED_VIEWER_PASSWORD", "SCX_SEED_PLANNER_PASSWORD",
             "SCX_SEED_APPROVER_PASSWORD")
    path.touch(mode=0o600)
    path.write_text("".join(f"{name}={secrets.token_urlsafe(32)}\n" for name in names))
    print(f"wrote {path}")


def train_model(_: argparse.Namespace) -> None:
    with session_scope() as session:
        history = load_history(session)
    train(history, seed=settings().seed).save(MODEL_PATH)
    print(f"saved {MODEL_PATH}")


def run_backtest(_: argparse.Namespace) -> None:
    with session_scope() as session:
        history = load_history(session)
    report = backtest(history)
    for name, m in (("lightgbm", report.model), ("seasonal naive", report.baseline)):
        print(f"{name:15s} WAPE {m.wape:.4f}  MAE {m.mae:.3f}  RMSE {m.rmse:.3f}")
    verdict = "beats" if report.model_beats_baseline else "does NOT beat"
    print(f"LightGBM {verdict} the baseline")


def analyze(args: argparse.Namespace) -> None:
    disruption = DEMO if args.demo else Disruption(
        supplier_id=args.supplier, po_ids=args.po, delay_days=args.days)
    model = ForecastModel.load(MODEL_PATH)
    with session_scope() as session:
        inp = load_planning_input(session, disruption, model)
        slips = load_lead_slips(session)
    cfg = SimConfig(runs=settings().sim_runs, seed=settings().seed)
    print(format_table(evaluate(inp, slips, cfg)))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="scx")
    sub = parser.add_subparsers(required=True)
    sub.add_parser("seed", help="replace all data with the synthetic dataset").set_defaults(func=seed)
    sub.add_parser("train", help="train the demand model").set_defaults(func=train_model)
    sub.add_parser("backtest", help="compare the model with seasonal naive").set_defaults(func=run_backtest)
    sub.add_parser("init-env", help="create .env with random secrets").set_defaults(func=init_env)
    command = sub.add_parser("analyze", help="compare recovery strategies for a delay")
    command.add_argument("--demo", action="store_true")
    command.add_argument("--supplier")
    command.add_argument("--po", nargs="+", default=[])
    command.add_argument("--days", type=int, default=10)
    command.set_defaults(func=analyze)
    args = parser.parse_args(argv)
    args.func(args)
