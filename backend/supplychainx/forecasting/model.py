"""One LightGBM model across all product and warehouse series, forecast recursively."""

import json
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd
from numpy.typing import NDArray

from supplychainx.domain import DemandSeries
from supplychainx.forecasting.features import COLUMNS, LAGS, Panel, day_features, to_panel

HOLDOUT_DAYS = 28
QUIET_DAYS = 56  # a series with no sales for this long is forecast as zero
MODEL_PATH = Path(__file__).resolve().parents[2] / "var" / "forecast_model.json"


def _fit(panel: Panel, end: int, seed: int) -> lgb.Booster:
    start = max(LAGS)
    x = np.vstack(
        [day_features(panel.qty, t, panel.days[t], panel.price[:, t], panel.promo[:, t])
         for t in range(start, end)]
    )
    y = panel.qty[:, start:end].T.reshape(-1)
    params = {
        "objective": "tweedie", "learning_rate": 0.05, "num_leaves": 63, "min_data_in_leaf": 20,
        "seed": seed, "deterministic": True, "force_row_wise": True, "verbosity": -1,
    }
    return lgb.train(params, lgb.Dataset(x, y, feature_name=COLUMNS), num_boost_round=200)


def _predict(booster: lgb.Booster, panel: Panel, end: int, horizon: int) -> NDArray[np.float64]:
    """Forecast days end .. end+horizon-1 from history before end. Future promotions are unknown."""
    n = len(panel.series)
    qty = np.concatenate([panel.qty[:, :end], np.zeros((n, horizon))], axis=1)
    price = np.zeros(n)
    for i in range(n):
        regular = panel.price[i, :end][panel.promo[i, :end] == 0]
        price[i] = regular[-1] if regular.size else panel.price[i, end - 1]
    no_promo = np.zeros(n)
    for h in range(horizon):
        day = panel.days[end - 1] + timedelta(days=h + 1)
        x = day_features(qty, end + h, day, price, no_promo)
        qty[:, end + h] = np.clip(np.asarray(booster.predict(x), dtype=np.float64), 0, None)
    out = qty[:, end:]
    out[panel.qty[:, max(0, end - QUIET_DAYS) : end].sum(axis=1) == 0] = 0.0
    return out


@dataclass
class ForecastModel:
    booster: lgb.Booster
    error_std: dict[str, float]  # "product|warehouse" -> holdout residual std
    default_std_ratio: float

    def forecast(self, history: pd.DataFrame, horizon_days: int) -> list[DemandSeries]:
        panel = to_panel(history)
        predicted = _predict(self.booster, panel, len(panel.days), horizon_days)
        out = []
        for i, (product, warehouse) in enumerate(panel.series):
            mean = [float(v) for v in predicted[i]]
            std = self.error_std.get(f"{product}|{warehouse}")
            if not any(mean):
                std = 0.0
            elif std is None or std == 0:
                std = self.default_std_ratio * float(np.mean(mean))
            out.append(DemandSeries(product_id=product, warehouse_id=warehouse, mean=mean, error_std=std))
        return out

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "booster": self.booster.model_to_string(),
            "error_std": self.error_std,
            "default_std_ratio": self.default_std_ratio,
        }))

    @classmethod
    def load(cls, path: Path) -> "ForecastModel":
        data = json.loads(path.read_text())
        return cls(lgb.Booster(model_str=data["booster"]), data["error_std"], data["default_std_ratio"])


def train(history: pd.DataFrame, seed: int) -> ForecastModel:
    panel = to_panel(history)
    end = len(panel.days)
    cut = end - HOLDOUT_DAYS
    holdout = _predict(_fit(panel, cut, seed), panel, cut, HOLDOUT_DAYS)
    residuals = panel.qty[:, cut:] - holdout
    std = {f"{p}|{w}": float(residuals[i].std()) for i, (p, w) in enumerate(panel.series)}
    ratio = float(residuals.std() / max(panel.qty[:, cut:].mean(), 1e-9))
    return ForecastModel(_fit(panel, end, seed), std, ratio)


def seasonal_naive(history: pd.DataFrame, horizon_days: int) -> list[DemandSeries]:
    panel = to_panel(history)
    week = panel.qty[:, -7:]
    error = panel.qty[:, -28:] - panel.qty[:, -35:-7]
    return [
        DemandSeries(
            product_id=p, warehouse_id=w,
            mean=[float(week[i, h % 7]) for h in range(horizon_days)],
            error_std=float(error[i].std()),
        )
        for i, (p, w) in enumerate(panel.series)
    ]
