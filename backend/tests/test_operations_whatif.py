from datetime import date
from functools import partial
from decimal import Decimal as D

import pytest

from sidekick.contracts import Industry, ProductVersion
from sidekick.operations import fnb_plan, retail_plan, saas_plan
from sidekick.whatif import Scenario, compare, evaluate, fnb_units, saas_units, save_scenario


def test_u08_fnb_net_need_25_demand_stays_30():
    p = fnb_plan(D(30), reserve=D(0), sellable_stock=D(5), certain_supply=D(0), batch=D(1),
                 capacity=D(100), shelf_life_days=30)
    assert (p.demand, p.net_need, p.produce, p.shortage, p.shelf_life_ok, p.missing) == (D(30), D(25), D(25), D(0), True, [])


def test_fnb_batch_capacity_shortage_and_never_negative():
    p = fnb_plan(D(30), reserve=D(0), sellable_stock=D(5), certain_supply=D(0), batch=D(10), capacity=D(20), shelf_life_days=1)
    assert (p.net_need, p.produce, p.producible, p.shortage) == (D(25), D(30), D(20), D(10))
    assert fnb_plan(D(3), reserve=D(0), sellable_stock=D(5), certain_supply=D(0), batch=D(1), capacity=D(9)).net_need == 0


def test_fnb_missing_component_outputs_only_computable():
    p = fnb_plan(D(30), reserve=D(0), sellable_stock=None, certain_supply=D(0), batch=D(1), capacity=D(9))
    assert p.demand == 30 and p.net_need is None and "stok layak jual" in p.missing
    p = fnb_plan(D(30), reserve=D(0), sellable_stock=D(5), certain_supply=D(0), batch=None, capacity=None)
    assert p.net_need == 25 and p.produce is None and "ukuran batch" in p.missing


def test_u09_retail_days_left_deadline_quantity():
    p = retail_plan(stock=D(60), daily_usage=D(10), lead_time_days=4, cover_days=9, reserve=D(0), receipts={},
                    today=date(2026, 12, 1))
    assert (p.days_left, p.order_in_days, p.order_by) == (6, 2, date(2026, 12, 3))
    assert (p.demand_total, p.order_quantity, p.missing) == (D(90), D(30), [])


def test_retail_receipts_and_zero_when_covered_and_missing():
    p = retail_plan(stock=D(60), daily_usage=D(10), lead_time_days=4, cover_days=9, reserve=D(0), receipts={7: D(100)})
    assert p.order_quantity == 0 and p.days_left == 16
    p = retail_plan(stock=D(60), daily_usage=D(10), lead_time_days=None, cover_days=None, reserve=None, receipts=None)
    assert p.days_left == 6 and p.order_in_days is None and p.order_quantity is None and len(p.missing) == 4


def test_u10_saas_80_bills_capacity_withheld():
    p = saas_plan(start_customers=D(100), retention=D("0.8"))
    assert p.billing_volume == D("80.0") and p.capacity_withheld and p.extra_capacity is None and p.missing
    p = saas_plan(start_customers=D(100), retention=D("0.8"), new_customers=D(5))
    assert p.billing_volume == D(85)
    q = saas_plan(start_customers=D(1), retention=D(1), peak_usage=D(900), capacity=D(1000), reserve=D(200),
                  usage_unit="trx/menit", capacity_unit="trx/menit")
    assert q.extra_capacity == 100 and not q.capacity_withheld
    r = saas_plan(start_customers=D(1), retention=D(1), peak_usage=D(900), capacity=D(1000),
                  usage_unit="trx/menit", capacity_unit="req/menit")
    assert r.capacity_withheld


S = partial(Scenario, unit='pcs', period='bulan')
A = S(price=D(10000), units=D(100), variable_cost=D(6000), fixed_cost=D(250000))


def test_u11_price_drop_still_profit():
    c = compare(A, S(price=D(9000), units=D(120), variable_cost=D(6000), fixed_cost=D(250000)))
    assert c.a.profit == 150000 and c.b.profit == 110000
    assert c.profit_diff == -40000 and c.b_status == "untung"


def test_u11_loss_and_breakeven():
    base = dict(variable_cost=D(6000), fixed_cost=D(250000))
    loss = evaluate(S(price=D(9000), units=D(80), **base))
    assert loss.profit == -10000 and loss.status == "rugi"
    be = compare(A, S(price=D(8500), units=D(100), **base))
    assert be.b.profit == 0 and be.b_status == "impas"


def test_u11_blank_vs_zero_costs():
    r = evaluate(S(price=D(10000), units=D(100), variable_cost=D(6000)))
    assert r.contribution == 400000 and r.profit is None and r.status is None  # stops at contribution
    assert evaluate(S(price=D(10000), units=D(100))).contribution is None  # revenue only
    z = evaluate(S(price=D(10000), units=D(100), variable_cost=D(0), fixed_cost=D(0)))
    assert z.profit == 1000000 and z.status == "untung"  # confirmed zero is valid
    c = compare(S(price=D(10000), units=D(100), variable_cost=D(6000)),
                S(price=D(9000), units=D(120), variable_cost=D(6000)))
    assert c.profit_diff is None and c.contribution_diff == -40000


def test_unit_helpers():
    assert saas_units(D(100), D("0.8")) == 80
    assert fnb_units(D(20), D(2), 26) == 1040


def test_u11_save_keeps_active_price():
    p = ProductVersion(business_id="b", product_id="p", version_id="v1", industry=Industry.RETAIL,
                       name="X", description="Y", price="10000", unit="pcs", target="Z")
    s = save_scenario(p, A, S(price=D(9000), units=D(120), variable_cost=D(6000), fixed_cost=D(250000)))
    assert p.price == 10000 and s.active_price == 10000 and s.comparison.b_status == "untung"
    with pytest.raises(Exception):
        p.price = D(9000)  # frozen
    with pytest.raises(ValueError):
        save_scenario(p, S(price=D(9999), units=D(1)), A)


def test_f5_retail_sequence_demand():
    seq = [D(10)] * 3 + [D(40)] * 10
    p = retail_plan(stock=D(60), daily_usage=seq, lead_time_days=1, cover_days=5, reserve=D(0), receipts={})
    assert p.days_left == 3 and p.demand_total == D(110) and p.order_quantity == D(50) and p.missing == []


def test_f5_short_sequence_reported_not_extrapolated():
    p = retail_plan(stock=D(60), daily_usage=[D(10)] * 3, lead_time_days=1, cover_days=5, reserve=D(0), receipts={})
    assert p.days_left is None and p.order_in_days is None  # stock outlasts the forecast
    assert p.demand_total is None and p.order_quantity is None
    assert any("prakiraan" in m for m in p.missing)
    p = retail_plan(stock=D(15), daily_usage=[D(10)] * 3, lead_time_days=1, cover_days=2, reserve=D(0), receipts={})
    assert p.days_left == 1 and p.demand_total == 20 and p.missing == []


def test_f5_demand_total_with_unknown_reserve_and_receipts():
    p = retail_plan(stock=D(60), daily_usage=D(10), lead_time_days=4, cover_days=9, reserve=None, receipts=None)
    assert p.demand_total == 90 and p.order_quantity is None


def test_f5_unknown_receipts_flagged_assumed_none():
    p = retail_plan(stock=D(60), daily_usage=D(10), lead_time_days=4, cover_days=9, reserve=D(0), receipts=None)
    assert p.days_left == 6 and p.assumes_no_receipts and "penerimaan terkonfirmasi" in p.missing
    p = retail_plan(stock=D(60), daily_usage=D(10), lead_time_days=4, cover_days=9, reserve=D(0), receipts={})
    assert not p.assumes_no_receipts


def test_f5_zero_usage_defined():
    p = retail_plan(stock=D(60), daily_usage=D(0), lead_time_days=4, cover_days=9, reserve=D(0), receipts={})
    assert p.no_depletion and p.days_left is None and p.order_in_days is None
    assert p.demand_total == 0 and p.order_quantity == 0


@pytest.mark.parametrize("bad", [dict(batch=D(0)), dict(batch=D(-1)), dict(sellable_stock=D(-1)),
                                 dict(reserve=D(-1)), dict(capacity=D(-1)), dict(demand=D(-1))])
def test_f5_fnb_rejects_invalid(bad):
    kw = dict(demand=D(30), reserve=D(0), sellable_stock=D(5), certain_supply=D(0), batch=D(1), capacity=D(9))
    kw.update(bad)
    with pytest.raises(ValueError):
        fnb_plan(kw.pop("demand"), **kw)


@pytest.mark.parametrize("bad", [dict(stock=D(-1)), dict(daily_usage=D(-1)), dict(daily_usage=[D(1), D(-1)]),
                                 dict(reserve=D(-1))])
def test_f5_retail_rejects_negative(bad):
    kw = dict(stock=D(60), daily_usage=D(10), lead_time_days=4, cover_days=9, reserve=D(0), receipts={})
    kw.update(bad)
    with pytest.raises(ValueError):
        retail_plan(**kw)


def test_f6_scenario_rejects_negative_and_mismatch():
    for kw in (dict(price=D(-1)), dict(units=D(-1)), dict(variable_cost=D(-1)), dict(fixed_cost=D(-1))):
        with pytest.raises(ValueError):
            S(**{**dict(price=D(1), units=D(1)), **kw})
    with pytest.raises(ValueError):
        compare(A, Scenario(price=D(1), units=D(1), unit="kg", period="bulan"))
    with pytest.raises(ValueError):
        compare(A, Scenario(price=D(1), units=D(1), unit="pcs", period="minggu"))


def test_f6_retention_range():
    for bad in (D("1.1"), D("-0.1")):
        with pytest.raises(ValueError):
            saas_units(D(100), bad)
        with pytest.raises(ValueError):
            saas_plan(start_customers=D(100), retention=bad)
