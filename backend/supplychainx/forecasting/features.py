"""Features for the demand model. Every lag and rolling value looks strictly at earlier days."""

from datetime import date
from typing import NamedTuple

import numpy as np
import pandas as pd
from numpy.typing import NDArray

KEYS = ["product_id", "warehouse_id"]
LAGS = (1, 7, 14, 28)
WINDOWS = (7, 28)
COLUMNS = [
    "dow", "doy_sin", "doy_cos", "promo", "price_cents",
    *(f"lag_{n}" for n in LAGS), *(f"roll_{n}" for n in WINDOWS),
]


class Panel(NamedTuple):
    """History as series x days matrices."""

    series: list[tuple[str, str]]
    days: list[date]
    qty: NDArray[np.float64]
    price: NDArray[np.float64]
    promo: NDArray[np.float64]


def to_panel(history: pd.DataFrame) -> Panel:
    wide = history.pivot_table(index=KEYS, columns="date", values=["qty", "price_cents", "promo"])
    values = {
        name: wide[name].fillna(0).to_numpy(dtype=np.float64) for name in ("qty", "price_cents", "promo")
    }
    return Panel(
        series=[(str(p), str(w)) for p, w in wide.index],
        days=list(wide["qty"].columns),
        qty=values["qty"],
        price=values["price_cents"],
        promo=values["promo"],
    )


def day_features(
    qty: NDArray[np.float64], t: int, day: date, price: NDArray[np.float64], promo: NDArray[np.float64]
) -> NDArray[np.float64]:
    """Feature rows for column t, using only qty[:, :t]."""
    n = qty.shape[0]
    angle = 2 * np.pi * day.timetuple().tm_yday / 365.25
    columns = [np.full(n, day.weekday()), np.full(n, np.sin(angle)), np.full(n, np.cos(angle)), promo, price]
    columns += [qty[:, t - lag] if t >= lag else np.full(n, np.nan) for lag in LAGS]
    columns += [qty[:, max(0, t - w) : t].mean(axis=1) if t else np.full(n, np.nan) for w in WINDOWS]
    return np.column_stack(columns)


def build_features(history: pd.DataFrame) -> pd.DataFrame:
    panel = to_panel(history)
    frames = []
    for t, day in enumerate(panel.days):
        frame = pd.DataFrame(
            day_features(panel.qty, t, day, panel.price[:, t], panel.promo[:, t]), columns=COLUMNS
        )
        frame["product_id"] = [p for p, _ in panel.series]
        frame["warehouse_id"] = [w for _, w in panel.series]
        frame["date"] = day
        frames.append(frame)
    return pd.concat(frames, ignore_index=True)
