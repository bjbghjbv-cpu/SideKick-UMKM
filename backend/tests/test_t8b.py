"""T8b: the same sale imported from CSV and synced from the till is counted once (F10/F15, U13)."""
from datetime import date, timedelta

from conftest import register
from test_analysis import product
from test_postrelease import SUP, day, pb
from test_t6a import daily, get_sales, ob, sell
from test_t7c import connect, mk, sync  # noqa: F401


def till_csv(days, units=30):
    return "id_transaksi,tanggal,jumlah,harga_satuan\n" + "".join(f"K-{d},{day(d)},{units},32000\n" for d in days)


def test_till_days_replace_csv_days_in_every_aggregate(mk):
    c = mk()
    a, b = register(c), register(c)
    pid, ref = product(c, a, SUP), product(c, b, SUP)
    sell(c, a, pid, daily(34, 30))
    sell(c, b, ref, daily(34, 30))                                   # CSV only: the series both must agree on
    connect(c, a, pid, csv=till_csv(range(0, 4)))                     # till reports the last 4 days
    assert sync(c, a, pid)["accepted"] == 4
    s, r = get_sales(c, a, pid, window=7), get_sales(c, b, ref, window=7)
    assert [d["units"] for d in s["calendar"]] == [d["units"] for d in r["calendar"]]
    assert s["total_units"] == r["total_units"] == "1020"
    assert s["forecast"]["values"] == r["forecast"]["values"]
    assert s["unspecified"]["units"] == "1020" and s["unspecified"]["rows"] == 34
    rec = c.get(f"{pb(a, pid)}/pos/reconciliation", headers=a["h"]).json()
    assert [d["date"] for d in rec["superseded_days"]] == [day(3), day(2), day(1), day(0)]


def test_days_without_till_keep_csv_and_till_only_days_count(mk):
    c = mk()
    a = register(c)
    pid = product(c, a, SUP)
    sell(c, a, pid, daily(10, 30, end=5))                              # CSV: days 14..5
    connect(c, a, pid, csv=till_csv([5, 2], units=40))                 # till: day 5 overlaps, day 2 is till-only
    sync(c, a, pid)
    cal = {d["date"]: d["units"] for d in get_sales(c, a, pid, window=30)["calendar"]}
    assert cal[day(5)] == "40" and cal[day(6)] == "30" and cal[day(2)] == "40"


def test_csv_with_till_like_ids_is_not_mistaken_for_till(mk):
    """T8c: source is explicit; a user CSV whose ids start with 'csv_generik:' stays CSV and is counted."""
    from test_postrelease import imp
    c = mk()
    a = register(c)
    pid = product(c, a, SUP)
    imp(c, a, pid, "id_transaksi,tanggal,jumlah,harga_satuan\n" + f"csv_generik:X,{day(1)},30,32000\n")
    cal = {d["date"]: d["units"] for d in get_sales(c, a, pid, window=30)["calendar"]}
    assert cal[day(1)] == "30"
    connect(c, a, pid, csv=till_csv([1], units=40))
    sync(c, a, pid)
    cal = {d["date"]: d["units"] for d in get_sales(c, a, pid, window=30)["calendar"]}
    assert cal[day(1)] == "40"                                       # real till day still replaces the CSV row
    rec = c.get(f"{pb(a, pid)}/pos/reconciliation", headers=a["h"]).json()
    assert [d["date"] for d in rec["superseded_days"]] == [day(1)] and rec["superseded_days"][0]["rows"] == 1
