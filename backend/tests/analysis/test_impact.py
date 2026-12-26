from supplychainx.analysis.impact import project, safety_stock
from supplychainx.analysis.transfers import transfer_candidates
from supplychainx.domain import BookedLine, DemandSeries, Stock

from ..factories import tiny_input


def test_tiny_stockout() -> None:
    result = project(tiny_input())
    item = next(i for i in result.items if i.warehouse_id == "WH-1")
    assert (item.stockout_day, item.short_units) == (2, 60)
    assert result.affected_product_ids == ["P1"]


def test_order_lines_on_short_days_are_affected() -> None:
    booked = [BookedLine(order_line_id=f"L{d}", product_id="P1", warehouse_id="WH-1", day=d, qty=1)
              for d in (0, 3, 9)]
    assert project(tiny_input(booked=booked)).affected_order_line_ids == ["L3"]


def test_donor_keeps_own_demand_and_safety_stock() -> None:
    (candidate,) = transfer_candidates(tiny_input(), ["P1"])
    assert (candidate.from_warehouse_id, candidate.to_warehouse_id, candidate.max_qty) == ("WH-2", "WH-1", 80)
    safety = [Stock(product_id="P1", warehouse_id="WH-2", qty=30)]
    assert transfer_candidates(tiny_input(safety_stock=safety), ["P1"])[0].max_qty == 50


def test_safety_stock_scales_with_forecast_error() -> None:
    series = DemandSeries(product_id="P1", warehouse_id="WH-1", mean=[1.0], error_std=3.0)
    assert safety_stock([series], z=1.65) == [Stock(product_id="P1", warehouse_id="WH-1", qty=5)]
