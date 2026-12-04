"""T7b: A. themes go stale only when reviews change; F14 plans, quotas, Kemitraan."""
import pytest

from conftest import register
from test_analysis import product, sql
from test_postrelease import SUP, analyze, day, imp, live, manual, net, pb, tag_by_keywords, themes, tx_file  # noqa: F401
from test_t6a import put_params, sell, setup  # noqa: F401
from test_t7a import summ


# ---- A. stale themes ------------------------------------------------------------------------------
def _analysed(live, net):
    a = register(live)
    pid = product(live, a, SUP)
    manual(live, a, pid, [{"id_ulasan": "S1", "tanggal": day(3), "ulasan": "Segel bocor"}])
    net.hooks["feedback"] = lambda p: tag_by_keywords(p)
    assert analyze(live, a, pid).status_code == 200
    return a, pid


def test_sales_import_and_params_do_not_make_themes_stale(live, net):
    a, pid = _analysed(live, net)
    assert themes(live, a, pid)["stale"] is False
    sell(live, a, pid, [["S1", day(1), "", "20", "kemasan", "32000"]])
    put_params(live, a, pid, reserve="3")
    t = themes(live, a, pid)
    assert t["stale"] is False and t["calculation"]["stale"] is False
    assert summ(live, a)["actions"][0]["target"] == "ulasan"          # daily-summary applies the same rule


def test_a_new_review_still_makes_themes_stale_and_analyze_refreshes(live, net):
    a, pid = _analysed(live, net)
    manual(live, a, pid, [{"id_ulasan": "S2", "tanggal": day(1), "ulasan": "Kemasan penyok"}])
    assert themes(live, a, pid)["stale"] is True
    assert analyze(live, a, pid).json()["status"] == "selesai"
    assert themes(live, a, pid)["stale"] is False


def test_a_legacy_stale_tema_is_refreshed_by_analyze_even_with_nothing_unanalysed(live, net, db):
    a, pid = _analysed(live, net)
    sql(db, "UPDATE calculations SET result = jsonb_set(result, '{data_revision}', '0') WHERE product_id=%s AND kind='tema'", pid)
    assert themes(live, a, pid)["stale"] is True
    assert analyze(live, a, pid).json()["status"] == "tidak_ada"
    assert themes(live, a, pid)["stale"] is False


# ---- B. (retired in V1) the plan action reason check moved to test_v1_forecast: plans are no longer daily actions


# ======================================================================================================
# C. F14: plans, gating, quota, Kemitraan
# ======================================================================================================
from datetime import datetime, timezone  # noqa: E402

from conftest import PRODUCT  # noqa: E402
from sidekick import admin, store  # noqa: E402
from test_analysis import reactions, start  # noqa: E402
from test_review import edit_v2  # noqa: E402,F401
from test_t6a import wb, whatif  # noqa: E402,F401

COFFEE_P = {"stage": "Prarilis", "name": "Kopi A", "description": "Kopi susu gula aren", "industry": "F&B", "price": "20000",
            "unit": "gelas", "target": "Pekerja kantor"}


def _plan(db, email, plan):
    return admin.set_plan(db.admin_url, email, plan)


def test_gratis_second_product_is_refused_but_a_version_revision_is_not_counted(live):
    a = register(live, plan="gratis")
    pid = product(live, a, COFFEE_P)
    r = live.post(f"/businesses/{a['bid']}/products", json={**COFFEE_P, "name": "Kopi B"}, headers=a["h"])
    assert r.status_code == 403 and r.json()["code"] == "product_quota" and r.json()["limit"] == 1
    r = live.put(f"/businesses/{a['bid']}/products/{pid}", json={**COFFEE_P, "description": "Versi dua", "base_version": 1}, headers=a["h"])
    assert r.status_code == 200 and r.json()["latest_version"]["version_no"] == 2 and r.json()["version_count"] == 2
    assert len(live.get(f"/businesses/{a['bid']}/products", headers=a["h"]).json()["products"]) == 1


def test_gratis_has_three_personas_and_the_tester_right_five_without_changing_the_plan(live, net, db):
    a = register(live, plan="gratis")
    assert a["json"]["businesses"][0]["persona_limit"] == 3
    pid = product(live, a, COFFEE_P)
    assert start(live, a, pid).status_code in (200, 202)
    assert len(reactions(live, a, pid)["personas"]) == 3
    t = register(live, plan="gratis")
    admin.grant(db.admin_url, t["email"], "penguji_hackathon")
    b = live.get(f"/businesses/{t['bid']}", headers=t["h"]).json()
    assert (b["plan"], b["tester"], b["persona_limit"], b["product_limit"], b["chat_daily_limit"]) == ("gratis", True, 5, 1, 10)
    assert b["features"] == {"pro": False, "kemitraan": False, "tester": True}   # tester does not open Pro
    pid = product(live, t, COFFEE_P)
    assert start(live, t, pid).status_code in (200, 202)
    assert len(reactions(live, t, pid)["personas"]) == 5


def test_chat_quota_resets_at_the_local_midnight_not_at_utc_midnight(db):
    import psycopg
    from psycopg.rows import dict_row
    a_url = db.admin_url
    with psycopg.connect(a_url, autocommit=True, row_factory=dict_row) as c:
        u = c.execute("INSERT INTO users (email, owner_name, password_hash, consented_at) VALUES (%s,'x','x',now()) RETURNING id",
                      (f"{datetime.now().timestamp()}@t.id",)).fetchone()["id"]
        b = c.execute("INSERT INTO businesses (name, created_by) VALUES ('Q',%s) RETURNING id", (u,)).fetchone()["id"]
        before = datetime(2026, 3, 1, 16, 59, tzinfo=timezone.utc)   # 23:59 on 1 March in Jakarta
        after = datetime(2026, 3, 1, 17, 1, tzinfo=timezone.utc)     # 00:01 on 2 March in Jakarta
        for _ in range(10):
            assert store.reserve_chat(c, b, 10, "Asia/Jakarta", before)[0] is True
        ok, reset = store.reserve_chat(c, b, 10, "Asia/Jakarta", before)
        assert ok is False and reset.isoformat() == "2026-03-02T00:00:00+07:00"
        assert store.reserve_chat(c, b, 10, "Asia/Jakarta", after)[0] is True       # a new local day: counter starts again


def test_pro_features_are_closed_on_gratis_with_a_plan_required_error(live, net, db):
    a, pid = setup(live, SUP, n=30, units=30)                                       # Pro account with sales data
    sid = whatif(live, a, pid, wb(), "scenarios", 201)["scenario_id"]
    manual(live, a, pid, [{"id_ulasan": "S1", "tanggal": day(3), "ulasan": "Segel bocor"}])
    n_tx = sql(db, "SELECT count(*) FROM transactions WHERE product_id=%s", pid)[0][0]
    n_rev = sql(db, "SELECT count(*) FROM customer_reviews WHERE product_id=%s", pid)[0][0]
    assert _plan(db, a["email"], "gratis") == 1
    B, P = f"/businesses/{a['bid']}", pb(a, pid)
    calls = [("post", f"{P}/reviews/analyze", None), ("post", f"{P}/ops/forecasts", {"horizon": 7}),
             ("post", f"{P}/ops/plans", {}), ("post", f"{P}/ops/scenarios", wb()),
             ("post", f"{P}/ops/scenarios/{sid}/revise", {"direction": "Naik"}),
             ("post", f"{P}/ops/scenarios/{sid}/interpretation", {}), ("get", f"{B}/daily-summary", None)]
    for verb, url, body in calls:
        r = getattr(live, verb)(url, headers=a["h"], **({"json": body} if body is not None else {}))
        assert r.status_code == 402, (url, r.text)
        j = r.json()
        assert j["code"] == "plan_required" and j["required"] == "pro" and "Pro" in j["message"], url
    # nothing was deleted and what exists stays readable
    assert sql(db, "SELECT count(*) FROM transactions WHERE product_id=%s", pid)[0][0] == n_tx
    assert sql(db, "SELECT count(*) FROM customer_reviews WHERE product_id=%s", pid)[0][0] == n_rev
    assert live.get(f"{P}/ops/scenarios", headers=a["h"]).status_code == 200
    assert live.get(f"{P}/ops/scenarios/{sid}", headers=a["h"]).status_code == 200
    assert live.get(f"{P}/themes", headers=a["h"]).status_code == 200
    assert live.get(f"{P}/reviews", headers=a["h"]).status_code == 200
    assert live.get(f"{P}/ops/sales", headers=a["h"]).status_code == 200
    assert whatif(live, a, pid, wb(), "whatif/calculate", 200)                              # a plain calculation stays open
    assert manual(live, a, pid, [{"id_ulasan": "S9", "tanggal": day(1), "ulasan": "Kemasan penyok"}]).status_code == 200   # import stays open
    # Pro opens them again, same data
    assert _plan(db, a["email"], "pro") == 1
    net.hooks["feedback"] = lambda p: tag_by_keywords(p)
    assert live.post(f"{P}/reviews/analyze", headers=a["h"]).status_code == 200
    assert live.post(f"{P}/ops/forecasts", json={"horizon": 7}, headers=a["h"]).status_code in (200, 201)
    assert live.get(f"{B}/daily-summary", headers=a["h"]).status_code == 200
    assert live.post(f"{P}/ops/scenarios", json=wb(), headers=a["h"]).status_code in (200, 201)


def test_a_downgrade_closes_pro_without_touching_data_and_kemitraan_counts_as_pro(live, db):
    a = register(live, plan="gratis")
    assert live.get(f"/businesses/{a['bid']}/daily-summary", headers=a["h"]).status_code == 402
    _plan(db, a["email"], "kemitraan")
    assert live.get(f"/businesses/{a['bid']}", headers=a["h"]).json()["features"]["pro"] is True
    assert live.get(f"/businesses/{a['bid']}/daily-summary", headers=a["h"]).status_code == 200
    with pytest.raises(SystemExit):
        _plan(db, a["email"], "platinum")
    _plan(db, a["email"], "pro")
    assert sql(db, "SELECT plan, product_limit, chat_daily_limit FROM entitlements WHERE business_id=%s", a["bid"])[0] == ("pro", None, None)


def test_another_business_cannot_reach_the_gated_or_the_partner_endpoints_of_this_one(live, db):
    a, pid = setup(live, SUP, n=30, units=30)
    o = register(live)                                                              # another business, Pro
    B, P = f"/businesses/{a['bid']}", pb(a, pid)
    for verb, url in [("get", f"{B}/daily-summary"), ("post", f"{P}/reviews/analyze"), ("post", f"{P}/ops/plans"),
                      ("get", f"{B}/partners"), ("post", f"{B}/partners/{uuid.uuid4()}/revoke"),
                      ("post", f"{B}/partners/{uuid.uuid4()}/accept")]:
        r = getattr(live, verb)(url, headers=o["h"], **({"json": {}} if verb == "post" else {}))
        assert r.status_code in (403, 404), (url, r.status_code)
        assert r.status_code == 403 or "plan_required" not in r.text


# ---- Kemitraan ----------------------------------------------------------------------------------------
import uuid  # noqa: E402


def _mentor(live, db):
    m = register(live, plan="kemitraan")
    return m


def _invite(live, m, email, expect=201):
    r = live.post("/partner/invitations", json={"email": email}, headers=m["h"])
    assert r.status_code == expect, r.text
    return r.json()


def _accept(live, o, lid, bid=None, expect=200):
    r = live.post(f"/businesses/{bid or o['bid']}/partners/{lid}/accept", headers=o["h"])
    assert r.status_code == expect, r.text
    return r.json()


def _owner_with_data(live, net):
    o = register(live, plan="gratis", business="Usaha Binaan")
    pid = product(live, o, SUP)
    manual(live, o, pid, [{"id_ulasan": "R1", "tanggal": day(3), "ulasan": "RAHASIA-ulasan-pribadi segel bocor"}])
    sell(live, o, pid, [["T1", day(1), "", "20", "kemasan", "32000"]])
    return o, pid


def test_mentor_needs_kemitraan_and_sees_nothing_without_the_owners_consent(live, net, db):
    free = register(live, plan="gratis")
    assert live.post("/partner/invitations", json={"email": "x@y.id"}, headers=free["h"]).status_code == 402
    assert live.get("/partner/mentees", headers=free["h"]).status_code == 402
    m = _mentor(live, db)
    o, pid = _owner_with_data(live, net)
    inv = _invite(live, m, o["email"])
    assert inv["status"] == "diundang"
    assert live.get("/partner/mentees", headers=m["h"]).json()["mentees"] == []               # invited, not yet allowed
    _invite(live, m, o["email"], expect=409)                                                    # no duplicate open invitation
    # an unknown email gets the same answer: the mentor learns nothing about who has an account
    assert _invite(live, m, "tidak-ada@contoh.id")["status"] == "diundang"
    # the invitation is visible to the invited owner only
    assert [i["id"] for i in live.get("/me/partner-invitations", headers=o["h"]).json()["invitations"]] == [inv["id"]]
    other = register(live, plan="gratis")
    assert live.get("/me/partner-invitations", headers=other["h"]).json()["invitations"] == []
    assert live.post(f"/businesses/{other['bid']}/partners/{inv['id']}/accept", headers=other["h"]).status_code == 404   # not their invitation
    assert live.get("/partner/mentees", headers=other["h"]).status_code == 402


def test_accepted_consent_gives_a_summary_without_raw_review_text_and_revoking_removes_access(live, net, db):
    m = _mentor(live, db)
    o, pid = _owner_with_data(live, net)
    inv = _invite(live, m, o["email"])
    acc = _accept(live, o, inv["id"])
    assert acc["status"] == "aktif" and acc["mentee_business_id"] == o["bid"]
    r = live.get("/partner/mentees", headers=m["h"])
    body = r.text
    ment = r.json()["mentees"]
    assert len(ment) == 1 and ment[0]["business_name"] == "Usaha Binaan"
    pr = ment[0]["products"][0]
    assert pr["name"] == "Sup labu beku" and pr["review_count"] == 1 and pr["reviews_unanalysed"] == 1 and pr["sales_days"] == 1
    assert "RAHASIA" not in body and "segel bocor" not in body.lower() and "32000" not in body and o["email"] not in body
    assert set(pr) == {"name", "stage", "version_no", "review_count", "reviews_unanalysed", "sales_days", "last_sale_on",
                       "persona_analysis_status", "persona_analysis_at"}
    # the owner sees who has access and can revoke
    ps = live.get(f"/businesses/{o['bid']}/partners", headers=o["h"]).json()["partners"]
    assert [p["id"] for p in ps] == [inv["id"]]
    assert live.post(f"/businesses/{o['bid']}/partners/{inv['id']}/revoke", headers=o["h"]).json()["status"] == "dicabut"
    assert live.get("/partner/mentees", headers=m["h"]).json()["mentees"] == []
    assert live.get(f"/businesses/{o['bid']}/partners", headers=o["h"]).json()["partners"] == []
    assert live.post(f"/businesses/{o['bid']}/partners/{inv['id']}/revoke", headers=o["h"]).status_code == 404   # already revoked
    assert _accept(live, o, inv["id"], expect=404)                                              # a revoked link cannot be revived


def test_the_mentor_cannot_read_the_mentee_business_through_any_other_endpoint(live, net, db):
    m = _mentor(live, db)
    o, pid = _owner_with_data(live, net)
    _accept(live, o, _invite(live, m, o["email"])["id"])
    for url in [f"/businesses/{o['bid']}", f"{pb(o, pid)}/reviews", f"{pb(o, pid)}/themes", f"/businesses/{o['bid']}/products",
                f"/businesses/{o['bid']}/daily-summary"]:
        assert live.get(url, headers=m["h"]).status_code == 403, url
    # the database says the same: the mentor's own role sees no row of the mentee
    import psycopg
    with psycopg.connect(db.app_url, autocommit=False) as c:
        c.execute("SELECT set_config('app.user_id', %s, true)", (m["json"]["user"]["user_id"],))
        assert c.execute("SELECT count(*) FROM customer_reviews WHERE product_id=%s", (pid,)).fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM transactions WHERE product_id=%s", (pid,)).fetchone()[0] == 0


def test_mentor_can_end_a_link_and_the_owner_can_decline_an_invitation(live, net, db):
    m = _mentor(live, db)
    o, pid = _owner_with_data(live, net)
    i1 = _invite(live, m, o["email"])
    assert live.post(f"/me/partner-invitations/{i1['id']}/decline", headers=o["h"]).json()["status"] == "ditolak"
    assert _accept(live, o, i1["id"], expect=404)
    i2 = _invite(live, m, o["email"])                                                           # a new invitation is allowed after a decline
    _accept(live, o, i2["id"])
    assert live.post(f"/partner/invitations/{i2['id']}/revoke", headers=m["h"]).json()["status"] == "dicabut"
    assert live.get("/partner/mentees", headers=m["h"]).json()["mentees"] == []
    other = _mentor(live, db)
    assert live.post(f"/partner/invitations/{i2['id']}/revoke", headers=other["h"]).status_code == 404


def test_downgraded_mentor_loses_the_report_even_with_an_active_link(live, net, db):
    m = _mentor(live, db)
    o, pid = _owner_with_data(live, net)
    _accept(live, o, _invite(live, m, o["email"])["id"])
    _plan(db, m["email"], "gratis")
    assert live.get("/partner/mentees", headers=m["h"]).status_code == 402
