"""F11/U08-U10: sector rules from forecast to action. None = unknown (listed in `missing`);
0 = confirmed none. Demand and action are separate fields."""
from datetime import date, timedelta
from decimal import Decimal
from math import ceil, floor

from pydantic import BaseModel

from .whatif import check_retention


def _nonneg(**vals) -> None:
    for name, v in vals.items():
        for x in (v if isinstance(v, (list, tuple)) else [v]):
            if x is not None and x < 0:
                raise ValueError(f"{name} tidak boleh negatif")


class FnbPlan(BaseModel):
    demand: Decimal
    net_need: Decimal | None = None
    produce: Decimal | None = None  # rounded up to batch
    producible: Decimal | None = None  # within capacity
    shortage: Decimal | None = None  # shown when capacity is not enough
    shelf_life_ok: bool | None = None
    missing: list[str] = []


def fnb_plan(demand: Decimal, *, reserve: Decimal | None, sellable_stock: Decimal | None,
             certain_supply: Decimal | None, batch: Decimal | None, capacity: Decimal | None,
             shelf_life_days: int | None = None, days_to_sell: int = 1) -> FnbPlan:
    _nonneg(demand=demand, reserve=reserve, sellable_stock=sellable_stock, certain_supply=certain_supply,
            capacity=capacity)
    if batch is not None and batch <= 0:
        raise ValueError("ukuran batch harus positif")
    miss = [n for n, v in (("cadangan", reserve), ("stok layak jual", sellable_stock),
                           ("pasokan pasti", certain_supply)) if v is None]
    p = FnbPlan(demand=demand)
    if shelf_life_days is None:
        miss.append("masa simpan")
    else:
        p.shelf_life_ok = shelf_life_days >= days_to_sell
    if not any(n in miss for n in ("cadangan", "stok layak jual", "pasokan pasti")):
        p.net_need = max(Decimal(0), demand + reserve - sellable_stock - certain_supply)
        if batch is None:
            miss.append("ukuran batch")
        else:
            p.produce = Decimal(ceil(p.net_need / batch)) * batch
            if capacity is None:
                miss.append("kapasitas")
            else:
                p.producible = min(p.produce, Decimal(floor(capacity / batch)) * batch)
                p.shortage = p.produce - p.producible
    p.missing = miss
    return p


class RetailPlan(BaseModel):
    demand_total: Decimal | None = None  # usage over the cover period
    days_left: int | None = None
    no_depletion: bool = False  # zero demand: stock never runs out, no deadline
    assumes_no_receipts: bool = False  # days_left computed with receipts unknown = none
    order_in_days: int | None = None  # negative: already late
    order_by: date | None = None
    order_quantity: Decimal | None = None  # 0 when already covered
    missing: list[str] = []


def retail_plan(*, stock: Decimal | None, daily_usage: Decimal | list[Decimal] | None,
                lead_time_days: int | None, cover_days: int | None, reserve: Decimal | None,
                receipts: dict[int, Decimal] | None, today: date | None = None) -> RetailPlan:
    """daily_usage: constant rate, or per-day forecast (index 0 = tomorrow); a forecast shorter than
    needed is reported missing, never extrapolated. receipts: confirmed arrivals, day offset (1 = tomorrow)."""
    _nonneg(stock=stock, daily_usage=daily_usage, reserve=reserve,
            receipts=list((receipts or {}).values()))
    p = RetailPlan()
    miss = []
    seq = list(daily_usage) if isinstance(daily_usage, (list, tuple)) else None
    if stock is None: miss.append("stok awal")
    if daily_usage is None: miss.append("pemakaian harian")
    if stock is not None and daily_usage is not None:
        if seq is None and daily_usage == 0:
            p.no_depletion = True
        else:
            s, covered = stock, 0
            while covered < (len(seq) if seq is not None else 3650):
                s += (receipts or {}).get(covered + 1, Decimal(0))
                need = seq[covered] if seq is not None else daily_usage
                if s < need:
                    p.days_left = covered
                    break
                s -= need
                covered += 1
            else:
                if seq is not None:
                    miss.append(f"prakiraan permintaan hanya {len(seq)} hari; stok masih tersisa")
                else:
                    p.days_left = covered
            p.assumes_no_receipts = receipts is None and p.days_left is not None
        if lead_time_days is None:
            miss.append("waktu pengadaan")
        elif p.days_left is not None:
            p.order_in_days = p.days_left - lead_time_days
            if today:
                p.order_by = today + timedelta(days=p.order_in_days)
    if cover_days is None: miss.append("target hari cakupan")
    if reserve is None: miss.append("cadangan")
    if receipts is None: miss.append("penerimaan terkonfirmasi")
    if daily_usage is not None and cover_days is not None:
        if seq is None:
            p.demand_total = daily_usage * cover_days
        elif len(seq) >= cover_days:
            p.demand_total = sum(seq[:cover_days], Decimal(0))
        else:
            miss.append(f"prakiraan permintaan {len(seq)} hari, kurang dari target cakupan {cover_days} hari")
    if p.demand_total is not None and stock is not None and None not in (reserve, receipts):
        arriving = sum((q for d, q in receipts.items() if d <= cover_days), Decimal(0))
        p.order_quantity = max(Decimal(0), p.demand_total + reserve - stock - arriving)
    p.missing = miss
    return p


class SaasPlan(BaseModel):
    billing_volume: Decimal | None = None  # per billing period
    extra_capacity: Decimal | None = None
    capacity_withheld: bool = True
    missing: list[str] = []


def saas_plan(*, start_customers: Decimal, retention: Decimal, new_customers: Decimal = Decimal(0),
              peak_usage: Decimal | None = None, capacity: Decimal | None = None,
              reserve: Decimal = Decimal(0), usage_unit: str | None = None,
              capacity_unit: str | None = None) -> SaasPlan:
    check_retention(retention)
    _nonneg(start_customers=start_customers, new_customers=new_customers, peak_usage=peak_usage,
            capacity=capacity, reserve=reserve)
    p = SaasPlan(billing_volume=start_customers * retention + new_customers)
    miss = [n for n, v in (("histori pemakaian puncak", peak_usage), ("kapasitas tersedia", capacity)) if v is None]
    if not miss and (not usage_unit or usage_unit != capacity_unit):
        miss.append("satuan pemakaian dan kapasitas yang sama")
    if not miss:
        p.extra_capacity = max(Decimal(0), peak_usage + reserve - capacity)
        p.capacity_withheld = False
    p.missing = miss
    return p
