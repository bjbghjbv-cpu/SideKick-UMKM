"""F12/U10-U11: What-If calculator in Decimal. None cost = empty; Decimal(0) = confirmed zero."""
from decimal import Decimal

from pydantic import BaseModel, Field

from .contracts import ProductVersion


class Scenario(BaseModel):
    price: Decimal = Field(ge=0)
    units: Decimal = Field(ge=0)  # per `period`, in `unit`
    unit: str
    period: str
    variable_cost: Decimal | None = Field(default=None, ge=0)  # per unit
    fixed_cost: Decimal | None = Field(default=None, ge=0)  # per period


class Result(BaseModel):
    revenue: Decimal
    contribution: Decimal | None = None
    profit: Decimal | None = None
    status: str | None = None  # untung / impas / rugi


def evaluate(s: Scenario) -> Result:
    r = Result(revenue=s.price * s.units)
    if s.variable_cost is None:
        return r  # revenue only
    r.contribution = r.revenue - s.variable_cost * s.units
    if s.fixed_cost is None:
        return r  # stop at contribution
    r.profit = r.contribution - s.fixed_cost
    r.status = "untung" if r.profit > 0 else "impas" if r.profit == 0 else "rugi"
    return r


class Comparison(BaseModel):
    a: Result
    b: Result
    profit_diff: Decimal | None = None  # B - A
    contribution_diff: Decimal | None = None
    b_status: str | None = None  # independent of the diff


def compare(a: Scenario, b: Scenario) -> Comparison:
    if (a.unit, a.period) != (b.unit, b.period):
        raise ValueError("skenario A dan B harus memakai satuan dan periode yang sama")
    ra, rb = evaluate(a), evaluate(b)
    d = lambda x, y: None if x is None or y is None else y - x
    return Comparison(a=ra, b=rb, profit_diff=d(ra.profit, rb.profit),
                      contribution_diff=d(ra.contribution, rb.contribution), b_status=rb.status)


def check_retention(r: Decimal) -> None:
    if not 0 <= r <= 1:
        raise ValueError("retensi harus antara 0 dan 1")


def saas_units(start: Decimal, retention: Decimal, new: Decimal = Decimal(0)) -> Decimal:
    """Billed volume: start x retention + new customers paying one full period."""
    check_retention(retention)
    return start * retention + new


def fnb_units(buyers_per_day: Decimal, units_per_buyer: Decimal, selling_days: int) -> Decimal:
    return buyers_per_day * units_per_buyer * selling_days


class SavedScenario(BaseModel):
    model_config = {"frozen": True}
    active_price: Decimal
    version_id: str
    a: Scenario
    b: Scenario
    comparison: Comparison


def save_scenario(product: ProductVersion, a: Scenario, b: Scenario) -> SavedScenario:
    """Records the active price compared; never writes to the product (frozen)."""
    if a.price != product.price:
        raise ValueError("skenario A harus memakai harga aktif produk")
    return SavedScenario(active_price=product.price, version_id=product.version_id, a=a, b=b,
                         comparison=compare(a, b))
