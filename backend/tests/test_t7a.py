"""T7a: F13 Ringkasan Harian (frame 03.1; U08, U12) + owner decisions + notification preference.

Everything is built through the same HTTP entry points the owner uses; model answers are controlled responses.
"""
import uuid
from datetime import timedelta

import psycopg
import pytest
from psycopg.rows import dict_row

from conftest import register
from helpers_review import good_draft  # noqa: F401
from sidekick import daily
from test_analysis import product, sql, start
from test_postrelease import SUP, analyze, day, live, manual, net, tag_by_keywords  # noqa: F401
from test_review import analysed, rec  # noqa: F401
from test_t6a import RETAIL, TODAY, ob, plan, put_params, setup, stock, supply_zero, sell  # noqa: F401
from test_t6a4 import interp, scen


def summ(c, a, bid=None, expect=200):
    r = c.get(f"/businesses/{bid or a['bid']}/daily-summary", headers=a["h"])
    assert r.status_code == expect, r.text
    return r.json()


def decide(c, a, action_id, decision="diterima", note=None, bid=None, key=None, expect=201):
    h = {**a["h"], **({"Idempotency-Key": key} if key else {})}
    r = c.post(f"/businesses/{bid or a['bid']}/daily-actions/{action_id}/decision",
               json={"decision": decision, **({"note": note} if note else {})}, headers=h)
    assert r.status_code == expect, r.text
    return r.json()


def themed(live, net, a, pid, text, n=3, prefix="X"):
    manual(live, a, pid, [{"id_ulasan": f"{prefix}{i}", "tanggal": day(3), "ulasan": text} for i in range(n)])
    net.hooks["feedback"] = lambda p: tag_by_keywords(p)
    analyze(live, a, pid)


def two_products(live, db):
    a = register(live)
    sql(db, "UPDATE entitlements SET product_limit=5 WHERE business_id=%s", a["bid"])
    p1 = product(live, a, SUP)
    p2 = product(live, a, {**SUP, "name": "Sup jagung", "description": "Sup jagung manis siap panas"})
    return a, p1, p2


# ---- U12: two products, different reviews ---------------------------------------------------------
def test_u12_actions_open_the_right_product_and_the_decision_is_stored_on_that_product_only(live, net, db):
    a, p1, p2 = two_products(live, db)
    themed(live, net, a, p1, "Segel bocor")
    themed(live, net, a, p2, "Harga mahal", prefix="Y")
    s = summ(live, a)
    by = {x["product_id"]: x for x in s["actions"]}
    assert set(by) == {p1, p2} and s["count"] == 2 and s["empty"] is False
    A, B = by[p1], by[p2]
    assert (A["kind"], A["target"]) == ("ulasan", "ulasan") and "segel" in A["title"].lower() and "harga" in B["title"].lower()
    assert A["origins"] == ["Data Aktual"] and A["review"]["status"] and A["decision"] is None
    assert A["version_id"] and A["product_name"] == "Sup labu beku" and A["period"]
    for act, pid, text in ((A, p1, "Segel bocor"), (B, p2, "Harga mahal")):   # refs open the quote, in the right product
        got = [live.get(f"/businesses/{a['bid']}/refs/{r['type']}/{r['id']}", headers=a["h"]).json() for r in act["refs"]]
        assert {g["product_id"] for g in got} == {pid}
        assert any(text in g["text"] for g in got if g["type"] == "ulasan")
    d = decide(live, a, A["id"], "diterima", note="Ganti segel minggu ini")
    assert d["product_id"] == p1 and d["decision"] == "diterima" and d["action_id"] == A["id"]
    rows = sql(db, "SELECT product_id::text, decision, note FROM daily_action_decisions WHERE business_id=%s", a["bid"])
    assert rows == [(p1, "diterima", "Ganti segel minggu ini")]
    s2 = {x["product_id"]: x for x in summ(live, a)["actions"]}
    assert s2[p1]["decision"]["decision"] == "diterima" and s2[p1]["decision"]["note"] == "Ganti segel minggu ini"
    assert s2[p2]["decision"] is None


def test_another_business_gets_403_or_404_and_nothing_is_stored(live, net, db):
    a, p1, _ = two_products(live, db)
    themed(live, net, a, p1, "Segel bocor")
    act = summ(live, a)["actions"][0]
    b = register(live)
    summ(live, b, bid=a["bid"], expect=403)
    decide(live, b, act["id"], bid=a["bid"], expect=403)
    decide(live, b, act["id"], bid=b["bid"], expect=404)           # a's action id under b's own business
    decide(live, a, f"ulasan:{uuid.uuid4()}", expect=404)
    decide(live, a, "bukan-id", expect=404)
    assert summ(live, b)["actions"] == [] and sql(db, "SELECT count(*) FROM daily_action_decisions WHERE business_id IN (%s,%s)", a["bid"], b["bid"])[0][0] == 0


def test_decision_values_idempotency_and_postponed_returns_the_next_local_day(live, net, db):
    a, p1, _ = two_products(live, db)
    themed(live, net, a, p1, "Segel bocor")
    act = summ(live, a)["actions"][0]
    r = live.post(f"/businesses/{a['bid']}/daily-actions/{act['id']}/decision", json={"decision": "mungkin"}, headers=a["h"])
    assert r.status_code == 422
    d1 = decide(live, a, act["id"], "ditunda", key="k-1")
    again = decide(live, a, act["id"], "ditunda", key="k-1", expect=200)
    assert again["decision_id"] == d1["decision_id"]
    decide(live, a, act["id"], "ditolak", key="k-1", expect=409)      # same key, other body
    assert sql(db, "SELECT count(*) FROM daily_action_decisions WHERE business_id=%s", a["bid"])[0][0] == 1
    assert summ(live, a)["actions"][0]["decision"]["decision"] == "ditunda"
    with psycopg.connect(db.app_url, row_factory=dict_row) as c:       # a postponed action is open again the next local day
        c.execute("SELECT set_config('app.user_id', %s, false)", (a["json"]["user"]["user_id"],))
        tomorrow = daily.build(c, a["bid"], today=TODAY + timedelta(days=1))
        assert tomorrow["actions"][0]["decision"] is None


# ---- evidence rules ------------------------------------------------------------------------------
def test_stale_review_evidence_is_never_used_and_returns_after_a_new_analysis(live, net, db):
    a, p1, _ = two_products(live, db)
    themed(live, net, a, p1, "Segel bocor")
    assert summ(live, a)["count"] == 1
    manual(live, a, p1, [{"id_ulasan": "NEW", "tanggal": day(1), "ulasan": "Kemasan penyok"}])   # unanalysed review: priorities are stale
    s = summ(live, a)
    assert s["count"] == 0 and s["empty"] is True
    analyze(live, a, p1)
    assert summ(live, a)["count"] == 1


def test_nothing_stored_gives_an_honest_empty_summary_with_the_next_step(live):
    a = register(live)
    s = summ(live, a)
    assert s["actions"] == [] and s["empty"] is True and s["count"] == 0
    assert s["next"]["target"] == "produk" and "produk" in s["next"]["text"].lower()
    pid = product(live, a, SUP)
    s = summ(live, a)
    assert s["empty"] and s["next"]["target"] == "ulasan" and "ulasan" in s["next"]["text"].lower()
    assert pid


def test_v1_a_stored_plan_is_no_longer_a_daily_action(live, db):   # was U08 "Siapkan 25": the owner no longer enters stock
    a, pid = setup(live, SUP, n=30, units=30)
    stock(live, a, pid, 5, d=0)
    supply_zero(live, a, pid, d=-1)
    put_params(live, a, pid, reserve=0, batch=1, capacity=100, shelf_life_days=3)
    plan(live, a, pid)   # the endpoint stays; its result is just not an action any more
    s = summ(live, a)
    assert s["count"] == 0 and s["empty"] and not any(x["kind"] == "rencana" for x in s["actions"])


def test_v1_retail_plan_is_not_a_daily_action_either(live):
    a, pid = setup(live, RETAIL, n=30, units=10, unit="buah")
    stock(live, a, pid, 60, d=0, unit="buah")
    supply_zero(live, a, pid, d=-1, unit="buah")
    put_params(live, a, pid, reserve=0, lead_time_days=4, cover_days=9)
    plan(live, a, pid)
    assert summ(live, a)["actions"] == []


def test_at_most_three_actions_ranked_and_a_plan_never_appears(live, net, db):
    a, pid = setup(live, SUP, n=30, units=30)
    stock(live, a, pid, 5, d=0)
    supply_zero(live, a, pid, d=-1)
    put_params(live, a, pid, reserve=0, batch=1, capacity=100, shelf_life_days=3)
    plan(live, a, pid)
    themed(live, net, a, pid, "Segel bocor")
    assert start(live, a, pid).status_code == 202
    published = rec(live, a, pid)
    assert published["status"] == "diterbitkan"
    assert interp(live, a, pid, "scenarios", scen(live, a, pid))["status"] == "diterbitkan"   # 3rd candidate
    s = summ(live, a)
    assert s["count"] == 3 and [x["kind"] for x in s["actions"]] == ["rekomendasi", "ulasan", "skenario"]
    recact = s["actions"][0]
    assert recact["target"] == "rekomendasi" and recact["review"]["status"] == "Terkonfirmasi" and recact["refs"]
    assert {x["product_id"] for x in s["actions"]} == {pid}
    # a retest replaces the analysis run: the recommendation cited old evidence and is not shown
    sql(db, "UPDATE analysis_runs SET is_current=false WHERE product_id=%s", pid)
    assert "rekomendasi" not in [x["kind"] for x in summ(live, a)["actions"]]


def test_a_saved_scenario_with_a_published_interpretation_is_an_action_labelled_owner_assumption(live, net, db):
    a = register(live)
    from test_t6a4 import PRICE10
    pid = product(live, a, PRICE10)
    sid = scen(live, a, pid)
    run = interp(live, a, pid, "scenarios", sid)
    assert run["status"] == "diterbitkan"
    s = summ(live, a)
    assert s["count"] == 1
    act = s["actions"][0]
    assert act["kind"] == "skenario" and act["target"] == "simulasi" and act["origins"] == ["Asumsi pemilik"]
    assert act["review"]["status"] == "Terkonfirmasi" and act["refs"][0] == {"type": "skenario", "id": sid}
    assert "masih untung" in act["reason"].lower()
    decide(live, a, act["id"], "diterima")
    assert sql(db, "SELECT product_id::text, version_id IS NOT NULL FROM daily_action_decisions WHERE business_id=%s", a["bid"]) == [(pid, True)]


# ---- notification preference ---------------------------------------------------------------------
def test_notifications_are_off_by_default_per_user_and_togglable(live):
    a, b = register(live), register(live)
    me = lambda x: live.get("/me", headers=x["h"]).json()["user"]  # noqa: E731
    assert me(a)["notifications_enabled"] is False
    r = live.put("/me/preferences", json={"notifications_enabled": True}, headers=a["h"])
    assert r.status_code == 200 and r.json() == {"notifications_enabled": True}
    assert me(a)["notifications_enabled"] is True and me(b)["notifications_enabled"] is False
    assert live.put("/me/preferences", json={"notifications_enabled": "ya?"}, headers=a["h"]).status_code == 422
    live.put("/me/preferences", json={"notifications_enabled": False}, headers=a["h"])
    assert me(a)["notifications_enabled"] is False


def test_decision_table_has_rls_forced_is_append_only_and_checks_the_product(db, live):
    rows = dict(sql(db, "SELECT relname, relrowsecurity AND relforcerowsecurity FROM pg_class WHERE relname='daily_action_decisions'"))
    assert rows == {"daily_action_decisions": True}
    g = {p for (p,) in sql(db, "SELECT privilege_type FROM information_schema.role_table_grants WHERE grantee='sidekick_app' "
                               "AND table_name='daily_action_decisions'")}
    assert g == {"SELECT", "INSERT"}
    a, b = register(live), register(live)
    pa = product(live, a, SUP)
    uid = a["json"]["user"]["user_id"]
    with pytest.raises(psycopg.errors.ForeignKeyViolation):     # a product of business A under business B is refused
        sql(db, "INSERT INTO daily_action_decisions (business_id, product_id, action_key, kind, subject_id, decision, decided_by) "
                "VALUES (%s,%s,'ulasan:x','ulasan',gen_random_uuid(),'diterima',%s)", b["bid"], pa, uid)


def test_importing_sales_after_the_review_analysis_does_not_hide_the_review_action(live, net, db):
    a, p1, _ = two_products(live, db)
    themed(live, net, a, p1, "Segel bocor")
    sell(live, a, p1, [["N1", str(TODAY), "", "3", "kemasan", "32000"]])      # bumps the product-wide data revision
    s = summ(live, a)
    assert [x["kind"] for x in s["actions"]] == ["ulasan"]
