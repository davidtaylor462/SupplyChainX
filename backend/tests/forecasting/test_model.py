from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from supplychainx.forecasting.backtest import backtest, metrics
from supplychainx.forecasting.features import build_features
from supplychainx.forecasting.model import ForecastModel, seasonal_naive, train


def make_history(days: int = 200, zero_product: bool = False) -> pd.DataFrame:
    rng = np.random.default_rng(1)
    rows = []
    for p, base in (("P1", 10), ("P2", 0 if zero_product else 20)):
        for w in ("WH-1", "WH-2"):
            for i in range(days):
                day = date(2025, 1, 1) + timedelta(days=i)
                weekend = 0.6 if day.weekday() >= 5 else 1.0
                rows.append((day, p, w, int(rng.poisson(base * weekend)), 1000, False))
    return pd.DataFrame(rows, columns=["date", "product_id", "warehouse_id", "qty", "price_cents", "promo"])


@pytest.fixture(scope="module")
def history() -> pd.DataFrame:
    return make_history()


@pytest.fixture(scope="module")
def model(history: pd.DataFrame) -> ForecastModel:
    return train(history, seed=1)


def _lags(features: pd.DataFrame) -> pd.DataFrame:
    return features[[c for c in features.columns if c.startswith(("lag_", "roll_"))]]


def test_features_use_only_past_values(history: pd.DataFrame) -> None:
    changed = history.copy()
    changed.loc[changed.date == history.date.max(), "qty"] = 9999
    pd.testing.assert_frame_equal(_lags(build_features(changed)), _lags(build_features(history)))


def test_forecast_is_non_negative_and_covers_horizon(model: ForecastModel, history: pd.DataFrame) -> None:
    series = model.forecast(history, 24)
    assert len(series) == 4
    assert all(len(s.mean) == 24 and min(s.mean) >= 0 and s.error_std > 0 for s in series)


def test_saved_model_forecasts_the_same(
    model: ForecastModel, history: pd.DataFrame, tmp_path: Path
) -> None:
    model.save(tmp_path / "m.json")
    assert ForecastModel.load(tmp_path / "m.json").forecast(history, 7) == model.forecast(history, 7)


def test_sparse_series_gets_zero_not_nan(model: ForecastModel) -> None:
    series = model.forecast(make_history(zero_product=True), 5)
    for s in (x for x in series if x.product_id == "P2"):
        assert s.mean == [0.0] * 5 and s.error_std == 0


def test_seasonal_naive_repeats_the_last_week(history: pd.DataFrame) -> None:
    s = seasonal_naive(history, 14)[0]
    assert s.mean[:7] == s.mean[7:]


def test_metrics_hand_computed() -> None:
    m = metrics([10, 20], [12, 16])
    assert (m.wape, m.mae, m.rmse) == pytest.approx((0.2, 3.0, 10**0.5))


def test_backtest_reports_model_and_baseline(history: pd.DataFrame) -> None:
    report = backtest(history, folds=2, horizon_days=14)
    assert 0 < report.model.wape < 1 and 0 < report.baseline.wape < 1
    assert report.model_beats_baseline == (report.model.wape < report.baseline.wape)
