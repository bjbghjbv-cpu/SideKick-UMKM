from datetime import date, timedelta
from decimal import Decimal as D

import pytest

from sidekick.sales import *

START = date(2026, 10, 1)


def series(n, start=START, units=10, **over):
    return [Sale(day=start + timedelta(days=i), units=D(over.get(i, units + i % 3))) for i in range(n)]


def cal_of(sales, n):
    return build_calendar(sales, START, START + timedelta(days=n - 1), variant_id="")


def test_u07_29_days_no_forecast_but_trend():
    cal = cal_of(series(29), 29)
    f = forecast(cal, 7, "pcs")
    assert not f.available and f.eligible_days == 29 and "29" in f.reason
    t = trend(cal, 7, "pcs")  # the 7-day view still works
    assert t.current == (date(2026, 10, 23), date(2026, 10, 29)) and t.previous == (date(2026, 10, 16), date(2026, 10, 22))


def test_u07_30_days_forecast_and_saved_metadata():
    cal = cal_of(series(30), 30)
    f = forecast(cal, 7, "pcs")
    assert f.available and len(f.values) == 7 and f.values[0][0] == date(2026, 10, 31)
    assert (f.cutoff, f.horizon, f.unit, f.method) == (date(2026, 10, 30), 7, "pcs", METHOD_HW)
    assert all(v >= 0 for _, v in f.values)
    # 7-day window does not change eligibility
    trend(cal, 7, "pcs")
    assert forecast(cal, 7, "pcs") == f


def test_u07_gap_restarts_run():
    s = [x for x in series(40) if x.day != START + timedelta(days=5)]  # missing date 5, run after = 34 days
    f = forecast(cal_of(s, 40), 7, "pcs")
    assert f.available and f.eligible_days == 34 and f.run_start == START + timedelta(days=6)
    s2 = [x for x in series(40) if x.day != START + timedelta(days=15)]  # only 24 after the gap
    f2 = forecast(cal_of(s2, 40), 7, "pcs")
    assert not f2.available and f2.eligible_days == 24


def test_u07_missing_vs_confirmed_zero_vs_stockout():
    sales = series(31)
    sales[10] = Sale(day=sales[10].day, units=D(0), zero_confirmed=True)
    cal = cal_of(sales, 31)
    assert cal[10].status == DayStatus.ZERO and forecast(cal, 7, "pcs").available
    sales[10] = Sale(day=sales[10].day, units=D(0))  # unconfirmed zero == gap
    assert cal_of(sales, 31)[10].status == DayStatus.MISSING
    sales[10] = Sale(day=sales[10].day, units=D(3), stockout=True)
    cal = cal_of(sales, 31)
    assert cal[10].status == DayStatus.STOCKOUT
    f = forecast(cal, 7, "pcs")
    assert not f.available and f.eligible_days == 20  # restarts after the censored day


def test_trend_zero_base_shows_unit_change():
    sales = [Sale(day=START + timedelta(days=i), units=D(0 if i < 7 else 5), zero_confirmed=True) for i in range(14)]
    t = trend(cal_of(sales, 14), 7, "pcs")
    assert t.change_units == D(35) and t.change_pct is None


def test_trend_percentage_and_flags():
    sales = [Sale(day=START + timedelta(days=i), units=D(10 if i < 7 else 15), stockout=(i == 8)) for i in range(14)]
    t = trend(cal_of(sales, 14), 7, "pcs")
    assert (t.previous_units, t.current_units, t.change_pct, t.stockout_days) == (D(70), D(105), D(50), 1)


def test_evaluation():
    e = evaluate([10, 0, 20], [8, 1, 25], last_observed=12)
    assert e.mape == pytest.approx((0.2 + 0.25) / 2 * 100)
    assert e.mae == pytest.approx((2 + 1 + 5) / 3)
    assert e.baseline_mae == pytest.approx((2 + 12 + 8) / 3) and e.baseline_mape == pytest.approx((0.2 + 0.4) / 2 * 100)
    assert evaluate([0, 0], [1, 1], 0).mape is None


def test_f3_same_day_sales_aggregate():
    cal = build_calendar([Sale(day=START, units=D(3)), Sale(day=START, units=D(4))], START, START, variant_id="")
    assert cal[0].status == DayStatus.SOLD and cal[0].units == 7
    cal = build_calendar([Sale(day=START, units=D(3), stockout=True), Sale(day=START, units=D(4))], START, START, variant_id="")
    assert cal[0].status == DayStatus.STOCKOUT and cal[0].units == 7
    cal = build_calendar([Sale(day=START, units=D(3)), Sale(day=START, units=D(4), stockout=True)], START, START, variant_id="")
    assert cal[0].status == DayStatus.STOCKOUT


def test_f3_stockout_without_units_is_stockout():
    cal = build_calendar([Sale(day=START, stockout=True)], START, START, variant_id="")
    assert cal[0].status == DayStatus.STOCKOUT and cal[0].units is None


def test_f3_variants_do_not_leak():
    s = [Sale(day=START, units=D(3), variant_id="kecil"), Sale(day=START, units=D(9), variant_id="besar")]
    assert build_calendar(s, START, START, variant_id="kecil")[0].units == 3
    assert build_calendar(s, START, START, variant_id="besar")[0].units == 9
    assert build_calendar(s, START, START, variant_id="lain")[0].status == DayStatus.MISSING


def test_f3_forecast_empty_calendar():
    f = forecast([], 7, "pcs")
    assert not f.available and f.reason


def test_f4_trend_complete_flag():
    ok = [Sale(day=START + timedelta(days=i), units=D(10)) for i in range(14)]
    assert trend(cal_of(ok, 14), 7, "pcs").complete is True
    assert trend(cal_of(ok[:13], 14), 7, "pcs").complete is False  # one missing day
    so = [Sale(day=START + timedelta(days=i), units=D(10), stockout=(i == 3)) for i in range(14)]
    t = trend(cal_of(so, 14), 7, "pcs")
    assert t.complete is False and t.stockout_days == 1
