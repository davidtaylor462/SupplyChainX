import pytest
from pydantic import ValidationError

from supplychainx.domain import daily_demand

from .factories import make_input


def test_booked_orders_raise_demand_but_do_not_add_to_forecast() -> None:
    inp = make_input(mean=[10, 10], booked=[("WH-1", 0, 4), ("WH-1", 1, 25)])
    assert daily_demand(inp, "P1", "WH-1") == [10, 25]


def test_demand_series_must_match_horizon() -> None:
    with pytest.raises(ValidationError):
        make_input(horizon_days=3, mean=[10, 10])
