"""Types shared by the calculation engines. Money is int cents; a day is an offset from as_of."""

from datetime import date
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Strategy(StrEnum):
    WAIT = "wait"
    ALTERNATIVE = "alternative_supplier"
    TRANSFER = "transfer"
    COMBINED = "combined"


class SolveStatus(StrEnum):
    OPTIMAL = "optimal"
    FEASIBLE = "feasible"
    TIMEOUT = "timeout"
    ERROR = "error"


class Product(Model):
    id: str
    category: str
    unit_price_cents: int
    unit_margin_cents: int


class Warehouse(Model):
    id: str
    name: str
    capacity_units: int


class SupplierOffer(Model):
    supplier_id: str
    product_id: str
    unit_price_cents: int
    capacity_units: int
    min_order_qty: int
    lead_time_days: int


class Lane(Model):
    origin_id: str  # warehouse or supplier
    dest_warehouse_id: str
    cost_cents_per_unit: int
    transit_days: int


class Stock(Model):
    product_id: str
    warehouse_id: str
    qty: int


class OpenPOLine(Model):
    po_id: str
    supplier_id: str
    product_id: str
    warehouse_id: str
    qty: int
    due_day: int


class DemandSeries(Model):
    product_id: str
    warehouse_id: str
    mean: list[float]
    error_std: float


class BookedLine(Model):
    order_line_id: str
    product_id: str
    warehouse_id: str
    day: int
    qty: int


class Disruption(Model):
    supplier_id: str
    po_ids: list[str]
    delay_days: int


class PlanningInput(Model):
    as_of: date
    horizon_days: int
    products: list[Product]
    warehouses: list[Warehouse]
    offers: list[SupplierOffer]
    lanes: list[Lane]
    on_hand: list[Stock]
    open_pos: list[OpenPOLine]  # due_day already includes any delay
    demand: list[DemandSeries]
    booked: list[BookedLine]
    safety_stock: list[Stock]
    service_target: float = 0.95
    budget_cents: int | None = None
    # One shipment is one truck: an origin, a destination and a day.
    shipment_cost_cents: int = Field(default=5000, ge=0)
    excluded_supplier_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _series_cover_horizon(self) -> "PlanningInput":
        for s in self.demand:
            if len(s.mean) != self.horizon_days:
                raise ValueError(f"demand for {s.product_id}/{s.warehouse_id} does not cover horizon")
        return self


class Purchase(Model):
    supplier_id: str
    product_id: str
    warehouse_id: str
    qty: int
    arrival_day: int


class Transfer(Model):
    product_id: str
    from_warehouse_id: str
    to_warehouse_id: str
    qty: int
    dispatch_day: int
    arrival_day: int


class Plan(Model):
    strategy: Strategy
    status: SolveStatus
    purchases: list[Purchase] = Field(default_factory=list)
    transfers: list[Transfer] = Field(default_factory=list)
    meets_target: bool = False
    objective_cents: int = 0
    spend_cents: int = 0
    holding_cents: int = 0
    lost_sales_cents: int = 0
    lost_margin_cents: int = 0
    leftover_credit_cents: int = 0
    total_cost_cents: int = 0
    lost_units: int = 0
    constraints: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)

    @property
    def solved(self) -> bool:
        return self.status in (SolveStatus.OPTIMAL, SolveStatus.FEASIBLE)


class CostConfig(Model):
    holding_cents_per_unit_day: int = 1
    safety_z: float = 1.65
    safety_penalty_cents_per_unit_day: int = 10
    time_limit_s: float = 30.0


def daily_demand(inp: PlanningInput, product_id: str, warehouse_id: str) -> list[int]:
    """Booked orders count against the forecast: demand is the larger of the two."""
    mean = next(
        (s.mean for s in inp.demand if (s.product_id, s.warehouse_id) == (product_id, warehouse_id)),
        [0.0] * inp.horizon_days,
    )
    booked = [0] * inp.horizon_days
    for b in inp.booked:
        if (b.product_id, b.warehouse_id) == (product_id, warehouse_id) and 0 <= b.day < inp.horizon_days:
            booked[b.day] += b.qty
    return [max(round(m), q) for m, q in zip(mean, booked, strict=True)]
