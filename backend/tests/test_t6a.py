"""T6a: F10 sales/forecast, F11 plans, F12 What-If. U07-U11 through the real HTTP app on real Postgres.

Sales, stock, supply and usage come in through the import endpoints (manual rows or CSV), never inserted directly.
Reporting/Critic answers for the interpretation are controlled responses (httpx.MockTransport): no network.
"""
import json
import uuid
from datetime import date, timedelta
from decimal import Decimal as D

import psycopg
import pytest

from conftest import PRODUCT, register
from helpers_review import ReviewNet, calc, good_draft  # noqa: F401
from test_analysis import product, sql
from test_postrelease import (SUP, csv_bytes, day, imp, live, manual, net, pb, tx_file)  # noqa: F401

TODAY = date.today()
RETAIL = {**PRODUCT, "stage": "Sudah dijual", "name": "Charger kabel", "description": "Charger kabel 2 meter",
          "industry": "Ritel/D2C", "price": "45000", "unit": "per buah", "target": "Pekerja komuter"}
SAAS = {**PRODUCT, "stage": "Sudah dijual", "name": "Aplikasi kasir", "description": "Kasir berlangganan untuk toko",
        "industry": "Software/SaaS", "price": "99000", "unit": "per pelanggan/bulan", "target": "Pemilik toko kecil"}
PRICE10 = {**SUP, "name": "Roti sobek", "description": "Roti sobek isi coklat", "price": "10000", "unit": "per potong"}


def ob(a, pid):
    return f"{pb(a, pid)}/ops"


def daily(n, units=30, end=0, unit="kemasan", price="32000", every=None):
    """n consecutive days ending `end` days ago; one row per day, with an id so the same file twice dedupes."""
    out = []
    for k in range(n):
        d = end + (n - 1 - k)
        u = every(k, d) if every else units
        out.append([f"S{d}", day(d), "", str(u), unit, price])
    return out


def sell(c, a, pid, rows, **kw):
    r = imp(c, a, pid, tx_file(rows), **kw)
    assert r.status_code == 200, r.text
    return r.json()


def setup(c, kind=SUP, n=30, units=30, end=0, unit="kemasan"):
    a = register(c)
    pid = product(c, a, kind)
    sell(c, a, pid, daily(n, units, end, unit))
    return a, pid


def get_sales(c, a, pid, **q):
    r = c.get(f"{ob(a, pid)}/sales", params=q, headers=a["h"])
    assert r.status_code == 200, r.text
    return r.json()


def put_params(c, a, pid, **body):
    r = c.put(f"{ob(a, pid)}/params", json=body, headers=a["h"])
    assert r.status_code == 200, r.text
    return r.json()


def stock(c, a, pid, qty, d=0, unit="kemasan", **extra):
    r = manual(c, a, pid, [{"tanggal": day(d), "jumlah": str(qty), "satuan": unit, **extra}], kind="stok")
    assert r.status_code == 200, r.text
    return r.json()


def supply_zero(c, a, pid, d=-1, unit="kemasan"):
    r = manual(c, a, pid, [{"tanggal": str(TODAY - timedelta(days=d)), "jumlah": "0", "satuan": unit, "nol_terkonfirmasi": "ya"}],
               kind="pasokan")
    assert r.status_code == 200, r.text
    return r.json()


# ======================================================================================================
# 1. stock, supply, SaaS usage, sector parameters
# ======================================================================================================
def test_stock_supply_and_usage_import_manual_and_csv_with_corrections_that_append(live, db):
    a = register(live)
    pid = product(live, a, SUP)
    r = imp(live, a, pid, csv_bytes(["tanggal", "jumlah", "satuan", "stok_habis"], [[day(1), "5", "kemasan", ""], [day(2), "0", "kemasan", "ya"]]), kind="stok")
    assert (r.status_code, r.json()["accepted"], r.json()["rejected"]) == (200, 2, 0), r.text
    assert imp(live, a, pid, csv_bytes(["tanggal", "jumlah", "satuan", "stok_habis"], [[day(1), "5", "kemasan", ""]]), kind="stok").json()["duplicate"] == 1
    # a correction for the same day is a NEW row; nothing is overwritten, the newest wins
    stock(live, a, pid, 7, d=1)
    assert sql(db, "SELECT count(*) FROM stock_snapshots WHERE product_id=%s", pid)[0][0] == 3
    inputs = live.get(f"{ob(a, pid)}/inputs", headers=a["h"]).json()
    assert inputs["stock"]["latest"]["quantity"] == "7" and len(inputs["stock"]["history"]) == 3
    # supply: a zero must be confirmed, a future arrival date is fine, a wrong unit is refused
    rows = [{"tanggal": str(TODAY + timedelta(days=1)), "jumlah": "40", "satuan": "kemasan"},
            {"tanggal": str(TODAY + timedelta(days=2)), "jumlah": "0", "satuan": "kemasan"},
            {"tanggal": str(TODAY + timedelta(days=3)), "jumlah": "0", "satuan": "kemasan", "nol_terkonfirmasi": "ya"},
            {"tanggal": str(TODAY + timedelta(days=4)), "jumlah": "9", "satuan": "liter"}]
    j = manual(live, a, pid, rows, kind="pasokan").json()
    assert (j["accepted"], j["rejected"]) == (2, 2)
    assert "nol_terkonfirmasi" in next(x for x in j["rows"] if x["row"] == 3)["reason"]
    assert "Satuan" in next(x for x in j["rows"] if x["row"] == 5)["reason"]
    # every import carries its id and bumps the data revision
    assert live.get(f"{pb(a, pid)}/sources", headers=a["h"]).json()["sources"]["stok"]["count"] == 3


def test_saas_usage_metrics_and_sector_parameters_with_unknown_vs_zero(live, db):
    a = register(live)
    pid = product(live, a, SAAS)
    j = manual(live, a, pid, [{"tanggal": day(1), "pemakaian_puncak": "900", "kapasitas": "1000", "satuan": "transaksi/menit"},
                              {"tanggal": day(2), "pemakaian_puncak": "800", "satuan": "transaksi/menit"},
                              {"tanggal": day(3), "satuan": "transaksi/menit"}], kind="pemakaian").json()
    assert (j["accepted"], j["rejected"]) == (2, 1) and "pemakaian" in j["rows"][-1]["reason"].lower()
    u = live.get(f"{ob(a, pid)}/inputs", headers=a["h"]).json()["usage"]
    assert u["latest"]["peak_usage"] == "900" and u["latest"]["capacity"] == "1000" and u["latest"]["unit"] == "transaksi/menit"
    assert u["history"][0]["capacity"] is None                       # unknown stays unknown, not zero
    # parameters: unknown (null) is not zero; a later correction appends and keeps unmentioned values
    p1 = put_params(live, a, pid, reserve=0, lead_time_days=4, cover_days=None)
    assert p1["params"]["reserve"] == "0" and p1["params"]["cover_days"] is None and p1["params"]["batch"] is None
    p2 = put_params(live, a, pid, cover_days=9)
    assert p2["params"]["reserve"] == "0" and p2["params"]["cover_days"] == 9 and p2["params"]["lead_time_days"] == 4
    assert p2["data_revision"] > p1["data_revision"]
    assert sql(db, "SELECT count(*) FROM sector_params WHERE product_id=%s", pid)[0][0] == 2
    hist = live.get(f"{ob(a, pid)}/params", headers=a["h"]).json()["history"]
    assert len(hist) == 2
    for bad in ({"lead_time_days": -1}, {"cover_days": -3}, {"reserve": -1}, {"batch": 0}):
        r = live.put(f"{ob(a, pid)}/params", json=bad, headers=a["h"])
        assert r.status_code == 422, (bad, r.text)
    assert live.put(f"{ob(a, pid)}/params", json={"variant": str(uuid.uuid4())}, headers=a["h"]).status_code == 422


# ======================================================================================================
# 2. F10 / U07: calendar, trend, forecast eligibility, stored forecasts and their evaluation
# ======================================================================================================
def stored_forecasts(c, a, pid, **q):
    r = c.get(f"{ob(a, pid)}/forecasts", params=q, headers=a["h"])
    assert r.status_code == 200, r.text
    return r.json()


def test_u07_29_days_have_a_trend_but_no_forecast_and_the_30th_day_unlocks_it(live, db):
    a, pid = setup(live, n=29)
    s = get_sales(live, a, pid, window=7)
    assert len(s["calendar"]) == 29 and s["calendar"][0]["status"] == "terjual" and s["calendar"][0]["units"] == "30"
    f = s["forecast"]
    assert f["available"] is False and f["eligible_days"] == 29 and "29" in f["reason"] and f["values"] == []
    t = s["trend"]                                         # the 7-day view works and names both date ranges
    assert t["window"] == 7 and t["current"] == [day(6), day(0)] and t["previous"] == [day(13), day(7)]
    assert t["incomplete"] is False and t["change_units"] == "0"
    r = live.post(f"{ob(a, pid)}/forecasts", json={}, headers=a["h"])
    assert r.status_code == 409 and r.json()["code"] == "forecast_unavailable"
    assert sql(db, "SELECT count(*) FROM sales_forecasts WHERE product_id=%s", pid)[0][0] == 0   # nothing stored
    # the 30th complete day
    sell(live, a, pid, daily(1, 30, end=29))
    s7, s30 = get_sales(live, a, pid, window=7), get_sales(live, a, pid, window=30)
    f = s7["forecast"]
    assert f["available"] and f["eligible_days"] == 30 and f["cutoff"] == day(0) and f["horizon"] == 7 and f["unit"] == "per kemasan"
    assert f["method"] == sales_method() and len(f["values"]) == 7 and f["values"][0]["date"] == str(TODAY + timedelta(days=1))
    assert s30["forecast"] == f                            # the chart filter never changes eligibility
    assert s30["trend"] is None and "60 hari" in s30["trend_note"]    # fewer days than two windows: a note, not an error


def sales_method():
    from sidekick.sales import METHOD
    return METHOD


def test_u07_missing_date_confirmed_zero_and_stockout_are_three_different_things(live, db):
    # a missing date inside the last two weeks: shown as missing (not zero), trend flagged incomplete, run restarts
    b = register(live)
    pb_ = product(live, b, SUP)
    rows = [x for x in daily(40) if x[1] != day(3)]
    sell(live, b, pb_, rows)
    s = get_sales(live, b, pb_, window=7)
    miss = next(d for d in s["calendar"] if d["date"] == day(3))
    assert miss["status"] == "hilang" and miss["units"] is None
    assert s["trend"]["incomplete"] is True and s["trend"]["missing_days"] == 1 and "hilang" in s["trend"]["note"]
    assert s["forecast"]["available"] is False and s["forecast"]["eligible_days"] == 3
    # an unconfirmed 0 is refused at import (so the day stays missing); a confirmed 0 is a real observation
    c = register(live)
    pc = product(live, c, SUP)
    bad = imp(live, c, pc, tx_file([["Z1", day(10), "", "0", "kemasan", "32000"]]), confirm=False).json()
    assert bad["rejected"] == 1 and "nol_terkonfirmasi" in bad["rows"][0]["reason"]
    rows = daily(30)
    rows[19] = ["Z19", day(10), "", "0", "kemasan", "32000", ]
    r = imp(live, c, pc, csv_bytes(["id_transaksi", "tanggal", "varian", "jumlah", "satuan", "harga_satuan", "nol_terkonfirmasi"],
                                   [x + (["ya"] if x[0] == "Z19" else [""]) for x in rows]))
    assert r.json()["accepted"] == 30, r.text
    s = get_sales(live, c, pc)
    z = next(d for d in s["calendar"] if d["date"] == day(10))
    assert z["status"] == "nol terkonfirmasi" and z["units"] == "0"
    assert s["forecast"]["available"] and s["forecast"]["eligible_days"] == 30      # a confirmed zero keeps the run
    # a stock-out day censors demand: the run restarts after it
    d = register(live)
    pd_ = product(live, d, SUP)
    rows = daily(30)
    r = imp(live, d, pd_, csv_bytes(["id_transaksi", "tanggal", "varian", "jumlah", "satuan", "harga_satuan", "stok_habis"],
                                    [x + (["ya"] if x[1] == day(10) else [""]) for x in rows]))
    assert r.json()["accepted"] == 30
    s = get_sales(live, d, pd_)
    assert next(x for x in s["calendar"] if x["date"] == day(10))["status"] == "stok habis"
    assert s["forecast"]["available"] is False and s["forecast"]["eligible_days"] == 10
    # a stock reading flagged habis on a day with no sale censors that day too
    e = register(live)
    pe = product(live, e, SUP)
    sell(live, e, pe, [x for x in daily(30) if x[1] != day(5)])
    stock(live, e, pe, 0, d=5, stok_habis="ya")
    s = get_sales(live, e, pe)
    assert next(x for x in s["calendar"] if x["date"] == day(5))["status"] == "stok habis"


def test_variants_are_separate_and_sales_without_a_variant_are_never_split(live, db):
    a = register(live)
    pid = product(live, a, {**SUP, "variants": [{"name": "Besar"}, {"name": "Kecil"}]})
    vb, vk = (str(x[0]) for x in sql(db, "SELECT id FROM product_variants WHERE product_id=%s ORDER BY name", pid))
    rows = [[f"B{d}", day(d), "Besar", "10", "kemasan", "32000"] for d in range(29, -1, -1)]
    rows += [[f"K{d}", day(d), "Kecil", "3", "kemasan", "32000"] for d in range(9, -1, -1)]
    rows += [[f"N{d}", day(d), "", "7", "kemasan", "32000"] for d in range(4, -1, -1)]
    assert sell(live, a, pid, rows)["accepted"] == 45
    big = get_sales(live, a, pid, variant=vb)
    assert big["variant"]["kind"] == "varian" and big["total_units"] == "300" and big["forecast"]["available"] is True
    small = get_sales(live, a, pid, variant=vk)
    assert small["total_units"] == "30" and small["forecast"]["available"] is False and small["forecast"]["eligible_days"] == 10
    nov = get_sales(live, a, pid)                         # no variant given = sales recorded without a variant
    assert nov["variant"]["kind"] == "tanpa_varian" and nov["total_units"] == "35"
    assert big["unspecified"]["units"] == "35" and big["unspecified"]["days"] == 5     # kept apart, never added to a variant
    assert {v["name"]: v["units"] for v in big["variants"]} == {"Besar": "300", "Kecil": "30"}
    assert live.get(f"{ob(a, pid)}/sales", params={"variant": str(uuid.uuid4())}, headers=a["h"]).status_code == 422


def test_forecast_is_stored_before_the_period_goes_stale_on_new_sales_and_is_evaluated_later(live, db):
    a, pid = setup(live, n=30, end=1)                     # data through yesterday: the forecast covers today and tomorrow
    r = live.post(f"{ob(a, pid)}/forecasts", json={"horizon": 2}, headers=a["h"])
    assert r.status_code == 201, r.text
    f = r.json()
    assert f["cutoff"] == day(1) and [v["units"] for v in f["values"]] == ["30.00", "30.00"] and f["stale"] is False
    assert f["evaluation"]["available"] is False and f["data_revision"] == 30          # no actual yet
    again = live.post(f"{ob(a, pid)}/forecasts", json={"horizon": 2}, headers=a["h"])
    assert again.status_code == 200 and again.json()["forecast_id"] == f["forecast_id"]   # same data: same forecast
    # today's actual arrives: the stored forecast is marked stale but stays, and is evaluated
    sell(live, a, pid, [["S0", day(0), "", "33", "kemasan", "32000"]])
    old = live.get(f"{ob(a, pid)}/forecasts/{f['forecast_id']}", headers=a["h"]).json()
    assert old["stale"] is True and old["current"] is False and old["values"] == f["values"]
    ev = old["evaluation"]
    assert ev["available"] and ev["n"] == 1 and ev["horizon"] == 2 and ev["coverage"] == 0.5
    assert ev["mae"] == 3.0 and ev["mape"] == pytest.approx(9.09, abs=0.01) and ev["baseline_mae"] == 3.0   # baseline = last value (30)
    new = live.post(f"{ob(a, pid)}/forecasts", json={"horizon": 2}, headers=a["h"]).json()
    assert new["forecast_id"] != f["forecast_id"] and new["cutoff"] == day(0) and new["current"] is True
    lst = stored_forecasts(live, a, pid)
    assert [x["forecast_id"] for x in lst["forecasts"]] == [new["forecast_id"], f["forecast_id"]]   # old one kept, with its time
    assert lst["summary"][0]["horizon"] == 2 and lst["summary"][0]["forecasts"] == 2 and lst["summary"][0]["evaluated"] == 1
    assert live.get(f"/businesses/{a['bid']}/refs/prakiraan/{f['forecast_id']}", headers=a["h"]).json()["superseded"] is True
    assert live.get(f"{ob(a, pid)}/forecasts/not-a-uuid", headers=a["h"]).status_code == 404


# ======================================================================================================
# 3. F11 / U08-U10: plans from stored data
# ======================================================================================================
def plan(c, a, pid, expect=201, **body):
    r = c.post(f"{ob(a, pid)}/plans", json=body, headers=a["h"])
    assert r.status_code == expect, r.text
    return r.json()


def test_u08_fnb_demand_30_stock_5_no_reserve_no_supply_produces_25_and_demand_stays_30(live, db):
    a, pid = setup(live, SUP, n=30, units=30)                       # 30 complete days of 30 per day, imported
    stock(live, a, pid, 5, d=0)                                       # sellable stock left: 5
    supply_zero(live, a, pid, d=-1)                                   # confirmed: nothing arrives before tomorrow's sales
    put_params(live, a, pid, reserve=0, batch=1, capacity=100, shelf_life_days=3)
    pl = plan(live, a, pid)
    assert pl["sector"] == "fnb" and pl["demand_source"] == "prakiraan" and pl["forecast"]["forecast_id"]
    assert pl["demand"]["units"] == "30" and pl["demand"]["for_date"] == str(TODAY + timedelta(days=1))   # demand ...
    act = pl["action"]
    assert (act["net_need"], act["produce"], act["producible"], act["shortage"], act["shelf_life_ok"]) == ("25", "25", "25", "0", True)
    assert pl["missing"] == [] and pl["stale"] is False and pl["current"] is True and pl["origin"] == "Data Aktual"
    assert pl["inputs"]["stock"]["quantity"] == "5" and pl["inputs"]["params"]["reserve"] == "0" and pl["data_revision"] > 0
    ref = live.get(f"/businesses/{a['bid']}/refs/rencana/{pl['plan_id']}", headers=a["h"]).json()
    assert ref["type"] == "rencana" and '"produksi"' not in ref["text"] and "25" in ref["text"] and ref["current"] is True
    assert "fnb" not in ref["label"] and "F&B" in ref["label"]  # the panel title is for people, not the stored sector key
    # the plan's own inputs open as evidence too: the import and the stock snapshot
    imp_id = pl["forecast"]["sources"]["import_ids"][0]
    assert live.get(f"/businesses/{a['bid']}/refs/impor/{imp_id}", headers=a["h"]).json()["text"].startswith("Impor transaksi")
    assert "Stok 5" in live.get(f"/businesses/{a['bid']}/refs/stok/{pl['inputs']['stock']['stock_id']}", headers=a["h"]).json()["text"]
    # same data: the same plan, not a second row
    assert plan(live, a, pid, expect=200)["plan_id"] == pl["plan_id"]


def test_fnb_missing_components_batch_capacity_shortage_and_shelf_life(live):
    a, pid = setup(live, SUP, n=30, units=30)
    pl = plan(live, a, pid)                                           # nothing but sales: only the demand can be shown
    assert pl["demand"]["units"] == "30" and pl["action"]["net_need"] is None and pl["action"]["produce"] is None
    assert {"cadangan", "stok layak jual", "pasokan pasti", "masa simpan"} <= set(pl["missing"])
    stock(live, a, pid, 5, d=0)
    supply_zero(live, a, pid, d=-1)
    put_params(live, a, pid, reserve=0, batch=10, capacity=20, shelf_life_days=0)
    pl = plan(live, a, pid)
    act = pl["action"]
    assert (act["net_need"], act["produce"], act["producible"], act["shortage"]) == ("25", "30", "20", "10")   # capacity short by 10
    assert act["shelf_life_ok"] is False
    assert any("Kapasitas" in w for w in pl["warnings"]) and any("masa simpan" in w.lower() for w in pl["warnings"])
    # a reserve raises the need; a supply that arrives lowers it
    put_params(live, a, pid, reserve=3, batch=1, capacity=100, shelf_life_days=3)
    manual(live, a, pid, [{"tanggal": str(TODAY + timedelta(days=1)), "jumlah": "4", "satuan": "kemasan"}], kind="pasokan")
    assert plan(live, a, pid)["action"]["net_need"] == "24"            # 30 + 3 - 5 - 4


def test_a_plan_is_never_made_from_an_ineligible_forecast_but_an_owner_assumption_is_labelled(live, db):
    a, pid = setup(live, SUP, n=29, units=30)
    stock(live, a, pid, 5, d=0)
    supply_zero(live, a, pid, d=-1)
    put_params(live, a, pid, reserve=0, batch=1, capacity=100, shelf_life_days=3)
    r = plan(live, a, pid, expect=409)
    assert r["code"] == "forecast_unavailable" and "asumsi" in r["message"].lower()
    assert sql(db, "SELECT count(*) FROM ops_plans WHERE product_id=%s", pid)[0][0] == 0
    pl = plan(live, a, pid, demand={"units": "12", "note": "Perkiraan saya untuk hari raya"})
    assert pl["demand_source"] == "asumsi pemilik" and pl["forecast"] is None and pl["demand"]["units"] == "12"
    assert pl["action"]["produce"] == "7" and "asumsi pemilik" in pl["demand"]["label"].lower()
    assert live.post(f"{ob(a, pid)}/plans", json={"demand": {"units": "-1"}}, headers=a["h"]).status_code == 422


def test_plans_and_forecasts_go_stale_on_new_sales_or_a_stock_correction_and_old_ones_are_kept(live):
    a, pid = setup(live, SUP, n=30, units=30)
    stock(live, a, pid, 5, d=0)
    supply_zero(live, a, pid, d=-1)
    put_params(live, a, pid, reserve=0, batch=1, capacity=100, shelf_life_days=3)
    p1 = plan(live, a, pid)
    stock(live, a, pid, 8, d=0)                                       # a stock correction: appended, newest wins
    old = live.get(f"{ob(a, pid)}/plans/{p1['plan_id']}", headers=a["h"]).json()
    assert old["stale"] is True and old["current"] is False and old["action"]["produce"] == "25"   # kept as it was
    p2 = plan(live, a, pid)
    assert p2["plan_id"] != p1["plan_id"] and p2["action"]["produce"] == "22" and p2["current"] is True
    lst = live.get(f"{ob(a, pid)}/plans", headers=a["h"]).json()["plans"]
    assert [x["plan_id"] for x in lst] == [p2["plan_id"], p1["plan_id"]] and lst[0]["created_at"] > lst[1]["created_at"]
    # the old plan is openable but can no longer back a new claim
    assert live.get(f"/businesses/{a['bid']}/refs/rencana/{p1['plan_id']}", headers=a["h"]).json()["superseded"] is True
    sell(live, a, pid, [["EXTRA", day(0), "", "2", "kemasan", "32000"]])    # new sales: the forecast under p2 is stale too
    assert live.get(f"{ob(a, pid)}/plans/{p2['plan_id']}", headers=a["h"]).json()["stale"] is True
    assert live.get(f"{ob(a, pid)}/forecasts/{p2['forecast']['forecast_id']}", headers=a["h"]).json()["stale"] is True


def test_u09_retail_stock_60_usage_10_lead_4_cover_9_orders_30_by_day_2(live):
    a, pid = setup(live, RETAIL, n=30, units=10, unit="buah", )
    stock(live, a, pid, 60, d=0, unit="buah")
    supply_zero(live, a, pid, d=-1, unit="buah")
    put_params(live, a, pid, reserve=0, lead_time_days=4, cover_days=9)
    pl = plan(live, a, pid)
    assert pl["sector"] == "retail" and pl["demand_source"] == "prakiraan"
    assert pl["demand"]["total_over_cover"] == "90" and pl["demand"]["cover_days"] == 9
    act = pl["action"]
    assert (act["days_left"], act["order_in_days"], act["order_by"], act["order_quantity"]) == (6, 2, str(TODAY + timedelta(days=2)), "30")
    assert pl["missing"] == []
    # without confirmed receipts / reserve the quantity is withheld, the days still show
    b, pid2 = setup(live, RETAIL, n=30, units=10, unit="buah")
    stock(live, b, pid2, 60, d=0, unit="buah")
    put_params(live, b, pid2, lead_time_days=4, cover_days=9)
    pl2 = plan(live, b, pid2)
    assert pl2["action"]["days_left"] == 6 and pl2["action"]["order_quantity"] is None
    assert {"cadangan", "penerimaan terkonfirmasi"} <= set(pl2["missing"])


def test_u10_saas_80_bills_and_capacity_withheld_until_usage_data_exists(live, db):
    a = register(live)
    pid = product(live, a, SAAS)
    pl = plan(live, a, pid, saas={"start_customers": "100", "retention": "0.8"})
    assert pl["sector"] == "saas" and pl["demand"]["billing_volume"] == "80" and pl["demand"]["billing_period"] == "pelanggan/bulan"
    assert pl["action"]["capacity_withheld"] is True and pl["action"]["extra_capacity"] is None
    assert "histori pemakaian puncak" in pl["missing"] and "kapasitas tersedia" in pl["missing"]
    assert "metrik layanan" in pl["ask"]                              # the app asks for the metric first
    assert plan(live, a, pid, saas={"start_customers": "100", "retention": "0.8", "new_customers": "5"})["demand"]["billing_volume"] == "85"
    assert live.post(f"{ob(a, pid)}/plans", json={"saas": {"start_customers": "100", "retention": "1.5"}}, headers=a["h"]).status_code == 422
    # usage in the same unit as the capacity unlocks the extra capacity: peak + reserve - capacity
    manual(live, a, pid, [{"tanggal": day(1), "pemakaian_puncak": "900", "kapasitas": "1000", "satuan": "transaksi/menit"}], kind="pemakaian")
    put_params(live, a, pid, reserve=200)
    pl = plan(live, a, pid, saas={"start_customers": "100", "retention": "0.8"})
    assert pl["action"]["capacity_withheld"] is False and pl["action"]["extra_capacity"] == "100" and pl["missing"] == []
    # a newer reading with different units is not comparable: withheld again, and says why
    manual(live, a, pid, [{"tanggal": day(0), "pemakaian_puncak": "50", "kapasitas": "60", "satuan": "transaksi/menit", "satuan_kapasitas": "permintaan/detik"}],
           kind="pemakaian")
    pl = plan(live, a, pid, saas={"start_customers": "100", "retention": "0.8"})
    assert pl["action"]["capacity_withheld"] is True and "satuan pemakaian dan kapasitas yang sama" in pl["missing"]


# ======================================================================================================
# 4. F12 / U10-U11: What-If calculator, saved scenarios
# ======================================================================================================
def wb(**over):
    base = {"direction": "Turun", "a": {"units": "100"}, "b": {"price": "9000", "units": "120"}, "variable_cost": "6000",
            "fixed_cost": "250000", "period": "bulan"}
    base.update(over)
    return base


def whatif(c, a, pid, body, path="whatif/calculate", expect=200):
    r = c.post(f"{ob(a, pid)}/{path}", json=body, headers=a["h"])
    assert r.status_code == expect, r.text
    return r.json()


def test_u11_price_down_still_profitable_loss_break_even_and_the_active_price_stays(live, db):
    a = register(live)
    pid = product(live, a, PRICE10)
    r = whatif(live, a, pid, wb())
    assert r["a"]["price"] == "10000" and r["a"]["profit"] == "150000" and r["a"]["status"] == "untung"      # A = active price
    assert r["b"]["revenue"] == "1080000" and r["b"]["contribution"] == "360000" and r["b"]["profit"] == "110000"
    assert r["profit_diff"] == "-40000" and r["b_status"] == "untung"                                       # diff and status are separate
    assert "masih untung" in r["headline"].lower() and "40.000" in r["headline"] and "turun" in r["headline"].lower()
    assert r["drivers"]["price_effect"] == "-120000" and r["drivers"]["volume_effect"] == "80000"            # (9000-10000)*120, (120-100)*4000
    assert int(r["drivers"]["price_effect"]) + int(r["drivers"]["volume_effect"]) == int(r["contribution_diff"]) == -40000
    lost = whatif(live, a, pid, wb(b={"price": "9000", "units": "80"}))
    assert lost["b"]["profit"] == "-10000" and lost["b_status"] == "rugi" and lost["profit_diff"] == "-160000" and "rugi" in lost["headline"].lower()
    even = whatif(live, a, pid, wb(b={"price": "8500", "units": "100"}))
    assert even["b"]["profit"] == "0" and even["b_status"] == "impas" and even["b"]["status"] == "impas"
    # empty is not zero: no fixed cost stops at the margin; no variable cost shows revenue only; a confirmed 0 is a number
    nofix = whatif(live, a, pid, wb(fixed_cost=None))
    assert nofix["a"]["contribution"] == "400000" and nofix["a"]["profit"] is None and nofix["profit_diff"] is None
    assert nofix["contribution_diff"] == "-40000" and any("biaya tetap" in n.lower() for n in nofix["notes"])
    novar = whatif(live, a, pid, {k: v for k, v in wb().items() if k not in ("variable_cost", "fixed_cost")})
    assert novar["a"]["revenue"] == "1000000" and novar["a"]["contribution"] is None and novar["a"]["profit"] is None
    zero = whatif(live, a, pid, wb(fixed_cost="0"))
    assert zero["a"]["profit"] == "400000" and any("dikonfirmasi" in n for n in zero["notes"])
    # a direction that contradicts the numbers is rejected; Tetap defaults B to the active price
    for d, price in (("Naik", "9000"), ("Turun", "10500"), ("Tetap", "9000"), ("Turun", "10000")):
        r = live.post(f"{ob(a, pid)}/whatif/calculate", json=wb(direction=d, b={"price": price, "units": "100"}), headers=a["h"])
        assert r.status_code == 422, (d, price, r.text)
    assert whatif(live, a, pid, wb(direction="Tetap", b={"units": "90"}))["b"]["price"] == "10000"
    assert live.post(f"{ob(a, pid)}/whatif/calculate", json=wb(direction="Naik", b={"units": "90"}), headers=a["h"]).status_code == 422
    assert live.post(f"{ob(a, pid)}/whatif/calculate", json=wb(a={"price": "9500", "units": "100"}), headers=a["h"]).status_code == 422
    assert live.post(f"{ob(a, pid)}/whatif/calculate", json={k: v for k, v in wb().items() if k != "period"}, headers=a["h"]).status_code == 422
    assert live.post(f"{ob(a, pid)}/whatif/calculate", json=wb(variable_cost="-1"), headers=a["h"]).status_code == 422
    # save: id, the active price and the version are stored; the product price is not touched; saving twice is one scenario
    saved = whatif(live, a, pid, wb(), "scenarios", 201)
    assert saved["active_price"] == "10000" and saved["version_no"] == 1 and saved["result"]["b"]["profit"] == "110000"
    assert saved["result"]["profit_diff"] == "-40000" and saved["ref"] == {"type": "skenario", "id": saved["scenario_id"]}
    again = whatif(live, a, pid, wb(), "scenarios", 200)
    assert again["scenario_id"] == saved["scenario_id"]
    assert sql(db, "SELECT count(*) FROM whatif_scenarios WHERE product_id=%s", pid)[0][0] == 1
    assert live.get(f"/businesses/{a['bid']}/products/{pid}", headers=a["h"]).json()["latest_version"]["price"] in ("10000", "10000.00")
    assert str(sql(db, "SELECT price FROM product_versions WHERE product_id=%s", pid)[0][0]) == "10000.00"
    other = whatif(live, a, pid, wb(b={"price": "9000", "units": "80"}), "scenarios", 201)
    assert other["scenario_id"] != saved["scenario_id"]
    lst = live.get(f"{ob(a, pid)}/scenarios", headers=a["h"]).json()["scenarios"]
    assert {x["scenario_id"] for x in lst} == {saved["scenario_id"], other["scenario_id"]}
    ref = live.get(f"/businesses/{a['bid']}/refs/skenario/{saved['scenario_id']}", headers=a["h"]).json()
    assert ref["type"] == "skenario" and "laba 110000" in ref["text"] and ref["origin"] == "Asumsi pemilik"


def test_volume_builders_fnb_buyers_saas_retention_and_u10_80_bills(live):
    a = register(live)
    pid = product(live, a, PRICE10)
    r = whatif(live, a, pid, wb(a={"fnb": {"buyers_per_day": "3", "units_per_buyer": "2", "selling_days": "30"}},
                                b={"price": "9000", "fnb": {"buyers_per_day": "4", "units_per_buyer": "2", "selling_days": "30"}}))
    assert r["a"]["units"] == "180" and r["b"]["units"] == "240"
    for bad in (wb(a={"units": "1", "fnb": {"buyers_per_day": "1", "units_per_buyer": "1", "selling_days": "1"}}),
                wb(a={"saas": {"start_customers": "100", "retention": "0.8"}}), wb(a={})):
        assert live.post(f"{ob(a, pid)}/whatif/calculate", json=bad, headers=a["h"]).status_code == 422
    b = register(live)
    sid = product(live, b, SAAS)
    r = whatif(live, b, sid, {"direction": "Turun", "period": "bulan", "variable_cost": "10000", "fixed_cost": "2000000",
                              "a": {"saas": {"start_customers": "100", "retention": "0.8"}},
                              "b": {"price": "89000", "saas": {"start_customers": "100", "retention": "0.9", "new_customers": "10"}}})
    assert r["a"]["units"] == "80" and r["b"]["units"] == "100" and r["a"]["revenue"] == "7920000"       # U10: 80 bills
    assert live.post(f"{ob(b, sid)}/whatif/calculate", json=wb(a={"saas": {"start_customers": "1", "retention": "1.5"}}), headers=b["h"]).status_code == 422
    assert live.post(f"{ob(b, sid)}/whatif/calculate", json=wb(a={"fnb": {"buyers_per_day": "1", "units_per_buyer": "1", "selling_days": "1"}}), headers=b["h"]).status_code == 422
