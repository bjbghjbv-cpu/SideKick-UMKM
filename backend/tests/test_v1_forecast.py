"""V1: 7-day demand forecast (T+1..T+7) with a backend summary, spike hint and append-only sales correction.

Everything goes through the real HTTP app; "today" is patched (store.local_day) so no test depends on the wall clock.
"""
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal as D

import pytest

from conftest import register
from sidekick import sales
from test_analysis import product, sql
from test_postrelease import SUP, live, manual, net  # noqa: F401
from test_t6a import get_sales, ob

T = date(2026, 6, 15)   # a Monday


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    monkeypatch.setattr("sidekick.store.local_day",
                        lambda tz, now=None: (T, datetime.combine(T + timedelta(days=1), time.min, tzinfo=timezone.utc)))


def d(n):
    return T - timedelta(days=n)


def put(c, a, pid, items):
    """items: (date, units[, extra]) -> one manual transaksi row each; returns the import response."""
    rows = [{"id_transaksi": f"S{it[0]}{'-' + str(it[2]) if len(it) > 2 and it[2] and not isinstance(it[2], dict) else ''}",
             "tanggal": str(it[0]), "jumlah": str(it[1]), "satuan": "kemasan", **(it[2] if len(it) > 2 and isinstance(it[2], dict) else {})}
            for it in items]
    r = manual(c, a, pid, rows, kind="transaksi")
    assert r.status_code == 200, r.text
    return r.json()


def run_of(n, last, f=lambda day, i: 10):
    """n consecutive days ending at `last`."""
    return [(last - timedelta(days=n - 1 - i), f(last - timedelta(days=n - 1 - i), i)) for i in range(n)]


def fresh(c):
    a = register(c)
    return a, product(c, a, SUP)


def test_new_product_without_stock_variants_reviews_or_params_gets_exactly_seven_days(live):
    a, pid = fresh(live)
    put(live, a, pid, run_of(30, d(1), lambda day, i: 8 + i % 5))
    fc = get_sales(live, a, pid)["forecast"]
    assert fc["available"] and len(fc["values"]) == 7
    assert [v["date"] for v in fc["values"]] == [str(T + timedelta(days=i)) for i in range(1, 8)]
    s = fc["summary"]
    assert D(s["total"]) == sum(D(v["units"]) for v in fc["values"])
    assert s["period"] == {"from": str(T + timedelta(days=1)), "to": str(T + timedelta(days=7))}
    assert s["last_sale_date"] == str(d(1)) and fc["unit"] == "per kemasan" and fc["note"] is None
    assert fc["method"] == sales.METHOD_HW
    assert s["peak"]["weekday"] in sales.WEEKDAYS and s["peak"]["date"] in [v["date"] for v in fc["values"]]


def test_data_three_days_old_still_gives_t1_to_t7_with_a_note(live):
    a, pid = fresh(live)
    put(live, a, pid, run_of(30, d(3)))
    fc = get_sales(live, a, pid)["forecast"]
    assert fc["available"] and [v["date"] for v in fc["values"]] == [str(T + timedelta(days=i)) for i in range(1, 8)]
    assert sales.tgl(d(2)) in fc["note"] and sales.tgl(d(1)) in fc["note"] and "belum tercatat" in fc["note"]
    assert D(fc["summary"]["total"]) == sum(D(v["units"]) for v in fc["values"])


def test_data_one_day_old_has_no_note(live):
    a, pid = fresh(live)
    put(live, a, pid, run_of(30, d(1)))
    assert get_sales(live, a, pid)["forecast"]["note"] is None
    a2, p2 = fresh(live)
    put(live, a2, p2, run_of(30, T))
    fc = get_sales(live, a2, p2)["forecast"]
    assert fc["note"] is None and fc["values"][0]["date"] == str(T + timedelta(days=1))


def test_data_ten_days_old_is_unavailable_and_names_the_dates_to_fill(live):
    a, pid = fresh(live)
    put(live, a, pid, run_of(30, d(10)))
    fc = get_sales(live, a, pid)["forecast"]
    assert not fc["available"] and fc["values"] == [] and fc["summary"] is None
    assert sales.tgl(d(10)) in fc["reason"] and sales.tgl(d(9)) in fc["reason"] and sales.tgl(d(1)) in fc["reason"]


def test_a_gap_inside_the_last_30_days_is_unavailable_names_the_date_and_is_not_zero(live):
    a, pid = fresh(live)
    put(live, a, pid, [x for x in run_of(40, d(1)) if x[0] not in (d(10), d(20))])
    j = get_sales(live, a, pid)
    fc = j["forecast"]
    assert not fc["available"] and fc["values"] == []
    assert sales.tgl(d(10)) in fc["reason"] and "1 tanggal kosong lain" in fc["reason"] and sales.tgl(d(20)) not in fc["reason"].split("(")[0]
    gap = next(x for x in j["calendar"] if x["date"] == str(d(10)))
    assert gap["status"] == "hilang" and gap["units"] is None


def test_confirmed_zero_inside_the_run_stays_eligible_and_counts_as_zero(live):
    a, pid = fresh(live)
    items = run_of(30, d(1))
    items[10] = (items[10][0], 0, {"nol_terkonfirmasi": "ya"})
    put(live, a, pid, items)
    j = get_sales(live, a, pid)
    assert j["forecast"]["available"]
    z = next(x for x in j["calendar"] if x["date"] == str(items[10][0]))
    assert z["status"] == "nol terkonfirmasi" and z["units"] == "0"


def test_all_zero_baseline_gives_unit_change_but_no_percentage(live):
    a, pid = fresh(live)
    put(live, a, pid, [(day, 0, {"nol_terkonfirmasi": "ya"}) if day > d(8) else (day, 12) for day, _ in run_of(30, d(1))])
    s = get_sales(live, a, pid)["forecast"]["summary"]
    assert s["baseline"] == {"from": str(d(7)), "to": str(d(1)), "units": "0", "complete": True, "missing_days": 0}
    assert s["change_pct"] is None and s["change_units"] is not None and "nol" in s["baseline_note"].lower()


def test_incomplete_baseline_has_no_percentage_or_unit_change():
    cal = sales.build_calendar([sales.Sale(day=d(i), units=D(10)) for i in range(1, 41) if i != 3], d(40), d(1), variant_id="")
    s = sales.summarize(cal, [(T + timedelta(days=i), D("10.00")) for i in range(1, 8)])
    assert s["baseline"]["complete"] is False and s["baseline"]["missing_days"] == 1
    assert s["change_pct"] is None and s["change_units"] is None and "1 hari kosong" in s["baseline_note"]


def test_high_saturday_gives_peak_saturday_and_a_spike_suggestion(live):
    a, pid = fresh(live)
    put(live, a, pid, run_of(35, d(1), lambda day, i: 20 if day.weekday() == 5 else 10))
    fc = get_sales(live, a, pid)["forecast"]
    s = fc["summary"]
    assert s["peak"]["weekday"] == "Sabtu"
    assert s["spike"]["weekday"] == "Sabtu" and s["spike"]["hits"] == "4 dari 4" and s["spike"]["ratio"] >= 1.25
    assert "Sabtu" in s["suggestion"] and s["suggestion"].startswith("Periksa kesiapan tim untuk Sabtu, ")
    assert "lebih tinggi dari rata-rata harian" in s["suggestion"]


def test_flat_noisy_data_has_no_spike_and_no_suggestion(live):
    a, pid = fresh(live)
    put(live, a, pid, run_of(35, d(1), lambda day, i: [10, 11, 9, 10, 12][i % 5]))
    s = get_sales(live, a, pid)["forecast"]["summary"]
    assert s["spike"] is None and s["suggestion"] is None


def test_constant_series_falls_back_to_holt_and_says_so(live):
    a, pid = fresh(live)
    put(live, a, pid, run_of(30, d(1), lambda day, i: 10))
    fc = get_sales(live, a, pid)["forecast"]
    assert fc["available"] and fc["method"] == sales.METHOD and len(fc["values"]) == 7
    assert all(float(v["units"]) >= 0 for v in fc["values"])


def test_correction_replaces_the_day_in_every_aggregate_and_keeps_history(live, db):
    a, pid = fresh(live)
    put(live, a, pid, run_of(30, d(1)))
    day = d(3)
    before = get_sales(live, a, pid)
    old = D(next(x for x in before["calendar"] if x["date"] == str(day))["units"])
    r = put(live, a, pid, [(day, 25, {"ganti_hari": "true"})])
    assert r["accepted"] == 1
    after = get_sales(live, a, pid)
    assert D(after["total_units"]) - D(before["total_units"]) == D(25) - old
    assert next(x for x in after["calendar"] if x["date"] == str(day))["units"] == "25"
    assert after["data_revision"] > before["data_revision"]
    assert sql(db, "SELECT count(*) FROM transactions WHERE product_id=%s AND sold_on=%s", pid, day)[0][0] == 2   # old row kept
    # back to the number used before is still accepted; the identical correction again is a duplicate
    assert put(live, a, pid, [(day, old, {"ganti_hari": "true"})])["accepted"] == 1
    assert next(x for x in get_sales(live, a, pid)["calendar"] if x["date"] == str(day))["units"] == str(old)
    assert put(live, a, pid, [(day, old, {"ganti_hari": "true"})])["duplicate"] == 1
    # a later plain row adds to the corrected day; an earlier-than-correction row never does
    put(live, a, pid, [(day, 2, "extra")])
    assert next(x for x in get_sales(live, a, pid)["calendar"] if x["date"] == str(day))["units"] == str(old + 2)


def test_another_business_cannot_read_the_forecast(live):
    a, pid = fresh(live)
    put(live, a, pid, run_of(30, d(1)))
    b = register(live)
    r = live.get(f"/businesses/{a['bid']}/products/{pid}/ops/sales", headers=b["h"])
    assert r.status_code in (403, 404)
    r = live.get(f"/businesses/{b['bid']}/products/{pid}/ops/sales", headers=b["h"])
    assert r.status_code in (403, 404)


def _store_forecast(c, a, pid):
    r = c.post(f"{ob(a, pid)}/forecasts", json={"horizon": 7}, headers=a["h"])
    assert r.status_code in (200, 201), r.text


def test_daily_summary_forecast_action_uses_the_spike_suggestion(live):
    from test_t7a import summ
    a, pid = fresh(live)
    put(live, a, pid, run_of(35, d(1), lambda day, i: 20 if day.weekday() == 5 else 10))
    _store_forecast(live, a, pid)
    acts = summ(live, a)["actions"]
    assert [x["kind"] for x in acts] == ["prakiraan"]
    assert acts[0]["title"] == get_sales(live, a, pid)["forecast"]["summary"]["suggestion"] and "Sabtu" in acts[0]["title"]
    assert acts[0]["refs"][0]["type"] == "prakiraan"
    r = acts[0]["reason"]   # replaces the old plan-reason check: balanced parentheses, names the method that was used
    assert "Holt-Winters" in r and "))" not in r and r.count("(") == r.count(")")


def test_daily_summary_has_no_forecast_action_without_a_spike(live):
    from test_t7a import summ
    a, pid = fresh(live)
    put(live, a, pid, run_of(35, d(1), lambda day, i: [10, 11, 9, 10, 12][i % 5]))
    _store_forecast(live, a, pid)
    assert summ(live, a)["actions"] == []


# ---- F5: the STORED forecast is anchored like the preview -------------------------------------------
def stored(c, a, pid, **body):
    return c.post(f"{ob(a, pid)}/forecasts", json={"horizon": 7, **body}, headers=a["h"])


def test_stored_forecast_is_exactly_t1_to_t7_for_stale_data_with_sales_only(live):
    a, pid = fresh(live)
    put(live, a, pid, run_of(30, d(3)))          # three days old, no stock rows at all
    r = stored(live, a, pid)
    assert r.status_code == 201, r.text
    f = r.json()
    assert [v["date"] for v in f["values"]] == [str(T + timedelta(days=i)) for i in range(1, 8)]
    assert f["cutoff"] == str(d(3))              # the data cut-off stays the last sale day
    preview = get_sales(live, a, pid)["forecast"]["values"]
    assert [v["units"] for v in f["values"]] == [v["units"] for v in preview]   # same numbers as the owner saw


def test_stored_forecast_refuses_data_older_than_a_week(live):
    a, pid = fresh(live)
    put(live, a, pid, run_of(30, d(9)))
    r = stored(live, a, pid)
    assert r.status_code == 409 and r.json()["code"] == "forecast_unavailable" and "Lengkapi penjualan" in r.json()["message"]


def test_stored_forecast_with_a_gap_day_is_refused_not_filled(live):
    a, pid = fresh(live)
    put(live, a, pid, run_of(30, d(1))[:15] + run_of(30, d(1))[16:])   # one missing day inside the run
    r = stored(live, a, pid)
    assert r.status_code == 409 and r.json()["code"] == "forecast_unavailable"


def test_stored_forecast_follows_the_business_local_day(live, monkeypatch):
    a, pid = fresh(live)
    put(live, a, pid, run_of(30, d(1)))
    nxt = T + timedelta(days=1)                  # local day already rolled over (timezone boundary)
    monkeypatch.setattr("sidekick.store.local_day",
                        lambda tz, now=None: (nxt, datetime.combine(nxt + timedelta(days=1), time.min, tzinfo=timezone.utc)))
    f = stored(live, a, pid).json()
    assert [v["date"] for v in f["values"]] == [str(nxt + timedelta(days=i)) for i in range(1, 8)]


def test_same_data_on_another_day_stores_a_new_forecast_with_current_dates_and_keeps_the_old_one(live, monkeypatch):
    a, pid = fresh(live)
    put(live, a, pid, run_of(30, d(1)))
    first = stored(live, a, pid)
    assert first.status_code == 201
    assert stored(live, a, pid).status_code == 200                      # same data, same day: the same forecast
    nxt = T + timedelta(days=2)
    monkeypatch.setattr("sidekick.store.local_day",
                        lambda tz, now=None: (nxt, datetime.combine(nxt + timedelta(days=1), time.min, tzinfo=timezone.utc)))
    r = stored(live, a, pid)
    assert r.status_code == 201, r.text                                  # no new sales needed
    assert [v["date"] for v in r.json()["values"]] == [str(nxt + timedelta(days=i)) for i in range(1, 8)]
    assert r.json()["forecast_id"] != first.json()["forecast_id"]
    old = live.get(f"{ob(a, pid)}/forecasts/{first.json()['forecast_id']}", headers=a["h"]).json()
    assert old["values"] == first.json()["values"]                      # history untouched (the table is append-only)
