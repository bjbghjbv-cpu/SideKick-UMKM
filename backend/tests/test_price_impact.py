"""F12 revisi: 'Kenaikan harga per unit' -> dampak 7 hari. Pure module tests plus the real HTTP app on real Postgres.
No network and no paid call: the explanation provider is an httpx.MockTransport (ReviewNet hooks)."""
import json
import math
import random
from datetime import date, timedelta
from decimal import Decimal as D

import httpx2 as httpx
import pytest

from conftest import register
from sidekick import price_impact as pi
from sidekick import sales
from test_analysis import product, sql
from test_postrelease import SUP, live, manual, net  # noqa: F401
from test_s2 import ds
from test_v1_forecast import T, d, fixed_today  # noqa: F401  (autouse: "today" is 2026-06-15)

P15 = {**SUP, "name": "Kopi Susu Botol", "price": "15000", "unit": "per kemasan"}


def url(a, pid, tail="whatif/price-increase"):
    return f"/businesses/{a['bid']}/products/{pid}/ops/{tail}"


def post(c, a, pid, inc=2000, tail="whatif/price-increase", expect=200, **extra):
    r = c.post(url(a, pid, tail), json={"increase": inc, **extra}, headers=a["h"])
    assert r.status_code == expect, r.text
    return r.json()


def put_priced(c, a, pid, rows, tag="P", **extra):
    """rows: (date, units, price[, variant name]) -> manual transaksi rows with a recorded unit price."""
    payload = [{"id_transaksi": f"{tag}{r[0]}-{r[3] if len(r) > 3 else ''}", "tanggal": str(r[0]), "jumlah": str(r[1]), "satuan": "kemasan",
                "harga_satuan": str(r[2]), **({"varian": r[3]} if len(r) > 3 else {}), **extra} for r in rows]
    r = manual(c, a, pid, payload, kind="transaksi")
    assert r.status_code == 200, r.text
    return r.json()


def flat(n=30, units=10, price=15000, last=0, *variant):
    return [(d(last + n - 1 - i), units, price, *variant) for i in range(n)]


DOW = [1.0, 0.9, 0.95, 1.0, 1.15, 1.3, 1.2]


def varied(n=70, beta=-1.5, noise=0.03, seed=7, lo=15000, hi=17000, block=10, last=0, **kw):
    """Daily units with a known price effect, weekday pattern and a mild trend; price alternates in blocks of `block` days."""
    rnd = random.Random(seed)
    out = []
    for i in range(n):
        day = d(last + n - 1 - i)
        p = hi if (i // block) % 2 else lo
        u = 100 * DOW[day.weekday()] * (1 + 0.003 * i) * (p / lo) ** beta * math.exp(rnd.gauss(0, noise))
        out.append((day, max(1, round(u)), p))
    return out


def with_dataset(c, a, name="Kopi Susu Botol", cost="9000", extra_rows=()):
    body = "id,bisnis,biaya,harga\n" + "\n".join([f"0,{name},{cost},15000", *extra_rows]) + "\n"
    r = ds(c, a, body.encode(), "confirm")
    assert r.status_code in (200, 201), r.text


def fc(values, last=T):
    return sales.Forecast(available=True, cutoff=last, horizon=7, unit="kemasan", eligible_days=30,
                          values=[(last + timedelta(days=i + 1), v) for i, v in enumerate(values)])


# ---- pure ----------------------------------------------------------------------------------------------------
def test_threshold_100_units_vc_9000_is_75_and_never_a_prediction():
    cost = {"known": True, "value": D(9000), "reason": None, "source": {"row": 1}}
    r = pi.compute(price_old=15000, increase=2000, unit="kemasan", forecast=fc([100 / 7] * 7), est=None, cost=cost)
    assert (r["price_old"], r["price_new"]) == (15000, 17000)
    assert r["old"]["units"] == 100 and r["old"]["contribution"] == 600000
    assert r["threshold"]["min_units"] == 75 and r["threshold"]["max_drop"] == 25 and r["threshold"]["max_drop_pct"] == "25.0"
    assert "25 unit" in r["sentence"] and "75 unit" in r["sentence"] and "bukan perkiraan permintaan" in r["sentence"]
    assert r["new"]["units"] is None and r["delta"]["units"] is None and "prediksi" not in r["sentence"].lower()
    assert r["sensitivity"] is not None and r["sensitivity"]["status"] == "belum_cukup"


def test_threshold_without_cost_keeps_revenue_and_does_not_assume_zero_cost():
    cost = {"known": False, "value": None, "reason": "x", "source": None}
    r = pi.compute(price_old=15000, increase=2000, unit="kemasan", forecast=fc([100 / 7] * 7), est=None, cost=cost)
    assert r["metric"] == "omzet" and r["old"]["contribution"] is None and r["old"]["revenue"] == 1_500_000
    assert r["threshold"]["min_units"] == math.ceil(1_500_000 / 17000) == 89 and "agar omzet sama" in r["sentence"]


def test_threshold_unavailable_when_new_price_does_not_cover_the_cost():
    cost = {"known": True, "value": D(20000), "reason": None, "source": {}}
    r = pi.compute(price_old=15000, increase=2000, unit="kemasan", forecast=fc([10] * 7), est=None, cost=cost)
    assert r["threshold"]["available"] is False and "biaya per unit" in r["sentence"]


def test_known_elasticity_is_recovered_and_used_with_ranges():
    est = pi.estimate(*pi.daily_series(*_cal(varied())))
    assert est["status"] == "dipakai" and -1.9 < est["beta"] < -1.1 and est["ci90"][1] < 0
    assert est["holdout"]["mae_model"] < est["holdout"]["mae_baseline"] and est["n_days"] == 70
    cost = {"known": True, "value": D(9000), "reason": None, "source": {}}
    r = pi.compute(price_old=15000, increase=2000, unit="kemasan", forecast=fc([14] * 7), est=est, cost=cost)
    lo, hi = r["new"]["units_range"]
    assert r["new"]["units"] < r["old"]["units"] and lo <= r["new"]["units"] <= hi and r["threshold"] is None
    assert r["new"]["contribution_range"] and "perkiraan unit terjual" in r["sentence"] and "range_note" in r
    assert r["range_note"] is None                                    # 17000 is inside the history
    far = pi.compute(price_old=15000, increase=9000, unit="kemasan", forecast=fc([14] * 7), est=est, cost=cost)
    assert far["sensitivity"]["di_luar_rentang"] and "tidak pasti" in far["range_note"]


def _cal(rows):
    cal = [sales.Day(day=r[0], status=sales.DayStatus.SOLD, units=D(r[1])) for r in rows]
    return cal, [(r[0], D(r[1]), D(r[2])) for r in rows]


def test_noise_or_missing_variation_falls_back_with_a_reason():
    noisy = pi.estimate(*pi.daily_series(*_cal(varied(beta=0.0, noise=0.35, seed=3))))
    assert noisy["status"] == "belum_cukup" and noisy["reason"]
    one = pi.estimate(*pi.daily_series(*_cal(flat(40))))
    assert one["status"] == "belum_cukup" and "bervariasi" in one["reason"]
    short = pi.estimate(*pi.daily_series(*_cal(varied(n=20))))
    assert short["status"] == "belum_cukup" and "minimal 30" in short["reason"]
    tiny = pi.estimate(*pi.daily_series(*_cal(varied(n=70, lo=15000, hi=15200))))
    assert tiny["status"] == "belum_cukup" and "3%" in tiny["reason"]


def test_only_sold_days_feed_the_model_and_zero_days_are_counted_in_the_basis():
    cal, rows = _cal(flat(30))
    cal[3] = sales.Day(day=cal[3].day, status=sales.DayStatus.ZERO, units=D(0))
    series, zeros = pi.daily_series(cal, rows)
    assert len(series) == 29 and zeros == 1


def test_dataset_cost_matching_rules():
    rows = [{"row": 1, "bisnis": "Kopi  Susu botol", "biaya": D(9000), "profit": D(1)}, {"row": 2, "bisnis": "Teh", "biaya": D(1)}]
    ok = pi.dataset_cost(rows, "kopi susu BOTOL")
    assert ok["known"] and ok["value"] == 9000 and ok["source"]["row"] == 1
    assert not pi.dataset_cost(rows, "Kopi")["known"]                                  # no substring match
    assert not pi.dataset_cost([{"row": 1, "bisnis": "Teh", "profit": D(5), "margin": D("0.5")}], "Teh")["known"]   # profit is not cost
    many = pi.dataset_cost(rows + [{"row": 3, "bisnis": "Kopi Susu Botol", "biaya": D(8000)}, {"row": 4, "bisnis": "kopi susu botol", "biaya": D(11000)}], "Kopi Susu Botol")
    assert many["known"] and many["value"] == 9000 and many["source"]["kind"] == "median" and many["source"]["matched_rows"] == 3
    assert "Median dari 3 baris (Rp8.000–Rp11.000)" in many["note"] and "pilih satu" not in many["note"]
    even = pi.dataset_cost([{"row": 1, "bisnis": "A", "biaya": D(1000)}, {"row": 2, "bisnis": "A", "biaya": D(2000)}], "A")
    assert even["value"] == 1500
    single = pi.dataset_cost(rows + [{"row": 3, "bisnis": "Kopi Susu Botol", "biaya": D(9000)}], "Kopi Susu Botol")
    assert single["known"] and single["source"]["kind"] == "tunggal" and single["note"] is None
    old = [{"row": 1, "bisnis": "A", "biaya": D(1), "dataset": "d1", "created_at": "2026-01-01"}, {"row": 2, "bisnis": "A", "biaya": D(9), "dataset": "d1", "created_at": "2026-01-01"}]
    new = [{"row": 1, "bisnis": "A", "biaya": D(500), "dataset": "d2", "created_at": "2026-02-01"}]
    assert pi.dataset_cost(old + new, "A")["value"] == 500                               # newer dataset beats older multi-row one
    assert pi.dataset_cost(old + [{"row": 1, "bisnis": "A", "dataset": "d2", "created_at": "2026-02-01"}], "A")["value"] == 5   # newer has no cost: older used
    assert not pi.dataset_cost(rows, "Kopi Susu Botol", "Besar")["known"]               # a variant needs its own row


# ---- API -----------------------------------------------------------------------------------------------------
def setup_flat(c, units=10, **kw):
    a = register(c)
    pid = product(c, a, P15)
    put_priced(c, a, pid, flat(30, units, **kw))
    return a, pid


def test_15000_plus_2000_is_17000_without_history_and_without_cost(live):
    a, pid = setup_flat(live)
    r = post(live, a, pid)
    assert (r["price_old"], r["price_new"], r["increase"], r["unit"]) == (15000, 17000, 2000, "per kemasan")
    assert r["forecast"]["available"] and r["forecast"]["period"] == {"from": str(T + timedelta(days=1)), "to": str(T + timedelta(days=7))}
    assert r["cost"]["known"] is False and r["metric"] == "omzet" and r["old"]["contribution"] is None
    assert r["sensitivity"]["status"] == "belum_cukup" and r["new"]["units"] is None
    assert r["threshold"]["label"] == "agar omzet sama" and r["fixed_cost"]["known"] is False
    # the same 7 dates and units as Prediksi Permintaan
    f = live.get(f"/businesses/{a['bid']}/products/{pid}/ops/sales", headers=a["h"]).json()["forecast"]
    assert [v["date"] for v in f["values"]] == [v["date"] for v in r["forecast"]["values"]]
    assert r["old"]["units"] == round(sum(D(v["units"]) for v in f["values"]))


def test_dataset_cost_gives_contribution_and_threshold_while_profit_margin_columns_are_ignored(live):
    a, pid = setup_flat(live)
    with_dataset(live, a, cost="9000")
    r = post(live, a, pid)
    assert r["cost"]["known"] and r["cost"]["value"] == 9000 and r["cost"]["source"]["row"] >= 1
    assert r["metric"] == "kontribusi" and r["old"]["units"] == 70 and r["old"]["contribution"] == 6000 * 70
    assert r["threshold"]["min_units"] == math.ceil(6000 * 70 / 8000) and "laba sebelum biaya tetap" in r["sentence"]
    assert r["basis"]["origin"] == "Data Aktual" and r["basis"]["cost"]["source"]["dataset"]


def test_sufficient_price_variation_uses_elasticity_and_returns_ranges(live):
    a = register(live)
    pid = product(live, a, P15)
    put_priced(live, a, pid, varied())
    with_dataset(live, a, cost="9000")
    r = post(live, a, pid)
    s = r["sensitivity"]
    assert s["status"] == "dipakai" and -1.9 < s["beta"] < -1.1 and s["ci90"][1] < 0 and s["n_days"] == 70
    assert s["holdout"]["mae_model"] < s["holdout"]["mae_baseline"] and s["method"].startswith("Regresi log-log")
    assert r["new"]["units"] < r["old"]["units"] and r["new"]["units_range"][0] <= r["new"]["units"] <= r["new"]["units_range"][1]
    assert r["new"]["contribution_range"] and r["threshold"] is None and "Rp" in r["sentence"]
    noisy = register(live)
    p2 = product(live, noisy, P15)
    put_priced(live, noisy, p2, varied(beta=0.0, noise=0.35, seed=3))
    assert post(live, noisy, p2)["sensitivity"]["status"] == "belum_cukup"


def test_rp0_makes_both_scenarios_identical(live):
    a, pid = setup_flat(live)
    r = post(live, a, pid, 0)
    assert r["price_new"] == r["price_old"] and r["new"]["units"] == r["old"]["units"] and r["new"]["revenue"] == r["old"]["revenue"]
    assert r["delta"]["units"] == 0 and r["delta"]["revenue"] == 0 and r["threshold"] is None


def test_variant_prices_and_history_are_never_pooled(live, db):
    a = register(live)
    pid = product(live, a, {**P15, "variants": [{"name": "Besar", "price": "20000"}, {"name": "Kecil"}]})
    vb, vk = (str(x[0]) for x in sql(db, "SELECT id FROM product_variants WHERE product_id=%s ORDER BY name", pid))
    put_priced(live, a, pid, [(r[0], r[1], r[2], "Kecil") for r in varied()], tag="K")
    put_priced(live, a, pid, [(r[0], 10, 20000, "Besar") for r in varied()], tag="B")
    big, small = post(live, a, pid, 1000, variant=vb), post(live, a, pid, 2000, variant=vk)
    assert big["price_old"] == 20000 and big["price_new"] == 21000 and big["variant"]["name"] == "Besar"
    assert big["sensitivity"]["status"] == "belum_cukup" and "bervariasi" in big["sensitivity"]["reason"]   # Kecil's prices are ignored
    assert small["price_old"] == 15000 and small["sensitivity"]["status"] == "dipakai"                      # product price: Kecil has none
    assert small["variant"]["name"] == "Kecil" and big["old"]["units"] == 70
    post(live, a, pid, 1000, variant="bukan-uuid", expect=422)


def test_api_newest_dataset_wins_and_multi_rows_use_the_median(live):
    a, pid = setup_flat(live)
    with_dataset(live, a, cost="1000", extra_rows=("1,Kopi Susu Botol,3000,15000", "2,Kopi Susu Botol,2000,15000"))
    r = post(live, a, pid)
    assert r["cost"]["value"] == 2000 and r["cost"]["source"]["kind"] == "median" and "Median dari 3 baris (Rp1.000–Rp3.000)" in r["cost"]["note"]
    assert r["metric"] == "kontribusi" and r["old"]["contribution"] == 13000 * r["old"]["units"]
    body = "id,bisnis,biaya,harga\n0,Kopi Susu Botol,9000,15000\n"
    assert ds(live, a, body.encode(), "confirm").status_code in (200, 201)
    r = post(live, a, pid)
    assert r["cost"]["value"] == 9000 and r["cost"]["source"]["kind"] == "tunggal" and r["cost"]["note"] is None


def test_cost_of_another_business_is_never_used_and_other_workspace_is_refused(live):
    a, pid = setup_flat(live)
    other = register(live, business="Usaha Lain")
    op = product(live, other, P15)
    with_dataset(live, other, cost="1000")
    assert post(live, a, pid)["cost"]["known"] is False
    for h in (other["h"], {}):
        r = live.post(url(a, pid), json={"increase": 1000}, headers=h)
        assert r.status_code in (401, 403, 404)
    r = live.post(url({**other}, pid), json={"increase": 1000}, headers=other["h"])     # my product under their business id
    assert r.status_code == 404
    put_priced(live, other, op, flat(30))
    assert post(live, other, op)["cost"]["value"] == 1000


def test_a_sales_correction_changes_the_result(live):
    a, pid = setup_flat(live)
    before = post(live, a, pid)
    put_priced(live, a, pid, [(d(3), 80, 15000)], tag="C", ganti_hari="true")
    after = post(live, a, pid)
    assert after["old"]["units"] != before["old"]["units"] and after["old"]["revenue"] != before["old"]["revenue"]


def test_the_calculation_writes_nothing(live, db):
    a, pid = setup_flat(live)
    with_dataset(live, a)
    q = ("SELECT (SELECT count(*) FROM transactions WHERE product_id=%s), (SELECT count(*) FROM whatif_scenarios WHERE product_id=%s), "
         "(SELECT count(*) FROM sales_forecasts WHERE product_id=%s), (SELECT count(*) FROM product_versions WHERE product_id=%s), "
         "(SELECT string_agg(price::text, ',') FROM product_versions WHERE product_id=%s), (SELECT count(*) FROM business_datasets WHERE business_id=%s), "
         "(SELECT count(*) FROM recommendation_runs WHERE product_id=%s)")
    args = (pid, pid, pid, pid, pid, a["bid"], pid)
    before = sql(db, q, *args)
    post(live, a, pid, 2500)
    post(live, a, pid, 0)
    assert sql(db, q, *args) == before


def test_input_validation(live):
    a, pid = setup_flat(live)
    for bad in (-1, "2000", 2000.5, None, True, 10 ** 10):
        post(live, a, pid, bad, expect=422)
    post(live, a, pid, 1, expect=200, variant=None)
    assert live.post(url(a, pid), json={"increase": 1, "price": 5}, headers=a["h"]).status_code == 422


def test_forecast_unavailable_returns_only_prices_and_the_reason(live):
    a = register(live)
    pid = product(live, a, P15)
    put_priced(live, a, pid, flat(10))
    r = post(live, a, pid)
    assert r["forecast"]["available"] is False and "30" in r["forecast"]["reason"]
    assert r["price_new"] == 17000 and r["old"] is None and r["new"] is None and r["threshold"] is None


# ---- explanation ----------------------------------------------------------------------------------------------
def explain(c, a, pid, **kw):
    return post(c, a, pid, tail="whatif/price-increase/explain", **kw)


def test_explanation_is_checked_against_the_computed_numbers_and_never_takes_the_numbers_away(live, net):
    a, pid = setup_flat(live)
    with_dataset(live, a)
    calc = post(live, a, pid)
    net.hooks["price_explain"] = lambda p: json.dumps({"explanation": f"Dengan harga baru Rp17.000, omzet dan laba per unit berubah. Ambang {calc['threshold']['min_units']} unit."})
    ok = explain(live, a, pid)
    assert ok["explanation"] and ok["reason"] is None and net.calls["price_explain"] == 1
    assert net.seen["price_explain"][0]["data"]["hari"] == 7
    net.hooks["price_explain"] = lambda p: json.dumps({"explanation": "Unit terjual akan turun 45% dan laba naik Rp123.456."})
    bad = explain(live, a, pid)
    assert bad["explanation"] is None and "ditolak" in bad["reason"]
    net.hooks["price_explain"] = lambda p: httpx.Response(500, json={"error": "x"})
    down = explain(live, a, pid)
    assert down["explanation"] is None and down["reason"]
    net.hooks["price_explain"] = lambda p: "bukan json"
    assert explain(live, a, pid)["explanation"] is None
    assert post(live, a, pid)["sentence"] == calc["sentence"]           # the numbers are untouched


def test_explanation_is_a_pro_feature_and_the_calculation_is_not(live, net):
    a = register(live, plan="gratis")
    pid = product(live, a, P15)
    put_priced(live, a, pid, flat(30))
    assert post(live, a, pid)["price_new"] == 17000
    r = live.post(url(a, pid, "whatif/price-increase/explain"), json={"increase": 2000}, headers=a["h"])
    assert r.status_code == 402 and r.json()["code"] == "plan_required"
    assert net.calls.get("price_explain", 0) == 0


def test_demo_fixture_provider_explains_with_the_backend_sentence(live, db):
    from test_analysis import demo_workspace
    a = register(live)
    bid = demo_workspace(db, live, a)
    a = {**a, "bid": bid}
    pid = product(live, a, P15, bid=bid)
    put_priced(live, a, pid, flat(30))
    got = explain(live, a, pid)
    assert got["explanation"] and got["provider"] == "fixture"
