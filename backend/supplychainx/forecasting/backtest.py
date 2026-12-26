"""Rolling-origin comparison of the model with the seasonal naive baseline."""

from collections.abc import Sequence

import numpy as np
import pandas as pd
from pydantic import BaseModel

from supplychainx.forecasting.model import seasonal_naive, train


class Metrics(BaseModel):
    wape: float
    mae: float
    rmse: float


class BacktestReport(BaseModel):
    model: Metrics
    baseline: Metrics
    model_beats_baseline: bool


def metrics(actual: Sequence[float], predicted: Sequence[float]) -> Metrics:
    a, p = np.asarray(actual, dtype=float), np.asarray(predicted, dtype=float)
    error = a - p
    total = float(np.abs(a).sum())
    return Metrics(
        wape=float(np.abs(error).sum() / total) if total else 0.0,
        mae=float(np.abs(error).mean()),
        rmse=float(np.sqrt((error**2).mean())),
    )


def backtest(history: pd.DataFrame, folds: int = 3, horizon_days: int = 28) -> BacktestReport:
    days = sorted(history["date"].unique())
    actual: list[float] = []
    ours: list[float] = []
    naive: list[float] = []
    for fold in range(folds, 0, -1):
        start = len(days) - fold * horizon_days
        past = history[history["date"] < days[start]]
        window = history[history["date"].isin(days[start : start + horizon_days])]
        truth = {
            key: group.sort_values("date")["qty"].tolist()
            for key, group in window.groupby(["product_id", "warehouse_id"])
        }
        model = train(past, seed=fold)
        for forecast, sink in (
            (model.forecast(past, horizon_days), ours),
            (seasonal_naive(past, horizon_days), naive),
        ):
            for s in forecast:
                sink.extend(s.mean)
        for s in seasonal_naive(past, 1):
            actual.extend(truth[s.product_id, s.warehouse_id])
    ours_metrics, naive_metrics = metrics(actual, ours), metrics(actual, naive)
    return BacktestReport(
        model=ours_metrics, baseline=naive_metrics,
        model_beats_baseline=ours_metrics.wape < naive_metrics.wape,
    )
