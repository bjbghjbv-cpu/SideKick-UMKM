"""R1: persona reactions must follow the content of the version being tested (finding 3), versions are edited in
place (finding 2) and products/versions are deleted softly (finding 5). Every claim about what an agent was told is
checked on the payload the controlled provider really received (FakeNet.seen). No network, no paid call."""
import json

import psycopg
import pytest
from fastapi.testclient import TestClient

from conftest import register
from helpers_ai import SETTINGS, FakeNet
from sidekick.app import create_app
from test_analysis import base, done, reactions, sql, start

ICE1 = {"stage": "Prarilis", "name": "Es krim rasa bawang", "description": "Es krim dengan rasa bawang goreng",
        "industry": "F&B", "price": "40000", "unit": "pcs", "target": "Mahasiswa", "region": "Bandung"}
ICE2 = {**ICE1, "name": "Es krim yoghurt tinggi protein", "description": "Es krim yoghurt, protein 20 g per porsi",
        "price": "70000", "unit": "kg", "target": "Pelanggan gym"}
OLD_TEXT = ("bawang", "40000", "40.000")


@pytest.fixture
def net():
    return FakeNet()


@pytest.fixture
def live(db, tmp_path, net):
    app = create_app(db.app_url, [], tmp_path / "o", settings=SETTINGS, provider_overrides={"live": net.provider})
    with TestClient(app) as c:
        c.app_ = app
        yield c


def leaky_cohort(p):
    """An LLM that writes into each persona whatever it was told: the profile then carries exactly the cohort input."""
    n0 = len(p["existing_labels"])
    blob = json.dumps(p, ensure_ascii=False)
    return json.dumps({"personas": [{"label": f"Persona {n0 + i}", "age": 20 + i, "occupation": "Pembeli",
                                     "budget": "Menengah", "habits": "Jajan", "needs": f"Konteks: {blob}"[:1900]}
                                    for i in range(p["count"])]})


def mk(live, a, body=ICE1):
    r = live.post(f"/businesses/{a['bid']}/products", json=body, headers=a["h"])
    assert r.status_code == 201, r.text
    return r.json()["product_id"]


def revise(live, a, pid, body, base_version):
    r = live.put(f"/businesses/{a['bid']}/products/{pid}", json={**body, "base_version": base_version}, headers=a["h"])
    assert r.status_code == 200, r.text


def patch(live, a, pid, n, body):
    return live.patch(base(a, pid, n=n), json=body, headers=a["h"])


# ---- finding 3: what the agents are told ------------------------------------------------------
def test_cohort_is_formed_without_product_text_and_each_version_is_judged_on_its_own_content(live, net):
    net.hooks["cohort"] = leaky_cohort
    a = register(live)
    pid = mk(live, a)
    done(live, a, pid)
    cohort_in = json.dumps(net.seen["cohort"][0], ensure_ascii=False)
    assert not any(t in cohort_in.lower() for t in OLD_TEXT), cohort_in    # the cohort agent never sees the product
    revise(live, a, pid, ICE2, 1)
    done(live, a, pid, n=2)
    v1_ids = [p["persona_id"] for p in reactions(live, a, pid, n=1)["personas"]]
    v2_ids = [p["persona_id"] for p in reactions(live, a, pid, n=2)["personas"]]
    assert v1_ids == v2_ids and len(v2_ids) == 3                            # IDs stay for the comparison
    r1, r2 = net.seen["reaction"][:3], net.seen["reaction"][3:]
    assert {x["version"]["name"] for x in r1} == {"Es krim rasa bawang"}
    assert {(x["version"]["name"], x["version"]["price"], x["version"]["unit"], x["version"]["target"]) for x in r2} == {
        ("Es krim yoghurt tinggi protein", "70000.00", "kg", "Pelanggan gym")}
    for x in r2:                                                           # a reused profile holds buyer attributes only
        assert not any(t in json.dumps(x["persona"]["profile"], ensure_ascii=False).lower() for t in OLD_TEXT)


def test_cohort_that_names_the_product_is_rejected_and_retried(live, net):
    def names_product(p):
        return json.dumps({"personas": [{"label": f"Persona {i}", "occupation": "Pembeli", "budget": "Rp40.000 per pcs",
                                         "habits": "Jajan", "needs": "Es krim rasa bawang"} for i in range(p["count"])]})
    net.hooks["cohort"] = names_product
    a = register(live)
    pid = mk(live, a)
    run = done(live, a, pid)
    st = {s["step"]: s for s in run["steps"]}
    assert st["kohort"]["status"] == "gagal" and "produk" in st["kohort"]["detail"]
    assert reactions(live, a, pid)["personas"] == []                        # nothing leaked into stored personas


def test_reaction_prompt_demands_unit_aware_budget_comparison():
    from sidekick.providers import SYSTEM
    s = SYSTEM["reaction"].lower()
    assert "satuan" in s and "jumlah pembelian" in s and "anggaran" in s


# ---- finding 2 + 3: in-place edit --------------------------------------------------------------
def test_edit_keeps_number_marks_old_results_and_retest_uses_new_input(live, net):
    net.hooks["cohort"] = leaky_cohort
    a = register(live)
    pid = mk(live, a)
    done(live, a, pid)
    revise(live, a, pid, ICE2, 1)
    done(live, a, pid, n=2)
    v2 = live.get(base(a, pid, n=2), headers=a["h"]).json()
    r = patch(live, a, pid, 2, {"price": "85000"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["version_no"] == 2 and out["version_id"] == v2["version_id"] and out["price"] == "85000.00"
    assert [v["version_no"] for v in live.get(f"/businesses/{a['bid']}/products/{pid}/versions", headers=a["h"]).json()["versions"]] == [1, 2]
    rx = reactions(live, a, pid, n=2)                                       # old result stays readable but is not current
    assert rx["needs_retest"] is True and "diubah" in rx["needs_retest_reason"].lower()
    assert rx["is_current"] is False and rx["input_snapshot"]["price"] == "70000.00"
    assert [p["state"] for p in rx["personas"]] == ["selesai"] * 3
    run = live.get(base(a, pid, n=2) + "/analysis-run", headers=a["h"]).json()
    assert run["needs_retest"] is True and run["input_snapshot"]["price"] == "70000.00"
    assert reactions(live, a, pid, n=1)["needs_retest"] is False             # V1 untouched
    before = len(net.seen["reaction"])
    done(live, a, pid, n=2)                                                   # retest
    assert {x["version"]["price"] for x in net.seen["reaction"][before:]} == {"85000.00"}
    rx = reactions(live, a, pid, n=2)
    assert rx["needs_retest"] is False and rx["is_current"] is True
    assert live.get(base(a, pid, n=2) + "/analysis-run", headers=a["h"]).json()["input_snapshot"]["price"] == "85000.00"


def test_saving_without_change_is_a_noop(live, net):
    a = register(live)
    pid = mk(live, a)
    done(live, a, pid)
    calls = dict(net.calls)
    v = live.get(base(a, pid), headers=a["h"]).json()
    r = patch(live, a, pid, 1, {"price": "40000", "target": "Mahasiswa", "region": "Bandung"})
    assert r.status_code == 200 and r.json()["version_id"] == v["version_id"]
    rx = reactions(live, a, pid)
    assert rx["needs_retest"] is False and rx["is_current"] is True
    assert net.calls == calls
    assert sql(db_of(live), "SELECT content_rev FROM product_versions WHERE product_id=%s", pid) == [(1,)]


def db_of(live):
    from conftest import ADMIN

    class D:
        admin_url = ADMIN["url"]
    return D


def test_edit_validates_and_covers_old_product_without_region(live, net):
    a = register(live)
    body = {k: v for k, v in ICE1.items() if k != "region"}
    pid = mk(live, a, body)
    assert patch(live, a, pid, 1, {}).status_code == 422
    assert patch(live, a, pid, 1, {"price": "-1"}).status_code == 422
    assert patch(live, a, pid, 1, {"stage": "Sudah dijual"}).status_code == 422
    assert patch(live, a, pid, 9, {"price": "1"}).status_code == 404
    r = patch(live, a, pid, 1, {"region": "Manado", "unit": "kg"})
    assert r.status_code == 200 and r.json()["region"] == "Manado" and r.json()["unit"] == "kg"
    b = register(live)
    assert live.patch(base(a, pid), json={"price": "1"}, headers=b["h"]).status_code == 403   # another business


def test_run_that_finishes_after_a_later_edit_never_becomes_current(live, net, db):
    other = TestClient(live.app_)
    a = register(live)
    pid = mk(live, a)
    edited = {"n": 0}

    def edit_midway(p):
        if not edited["n"]:
            edited["n"] = 1
            assert patch(other, a, pid, 1, {"price": "90000"}).status_code == 200
        return net.default("reaction", p)
    net.hooks["reaction"] = edit_midway
    start(live, a, pid)
    rx = reactions(live, a, pid)
    assert rx["needs_retest"] is True and rx["is_current"] is False          # the late run is old evidence
    assert sql(db, "SELECT count(*) FROM analysis_runs WHERE version_id=(SELECT id FROM product_versions WHERE product_id=%s) AND is_current", pid) == [(0,)]
    ready = live.get(base(a, pid) + "/readiness", headers=a["h"]).json()
    assert ready["basis"]["tanggapan_persona"] == 0 and ready["needs_retest"] is True
    net.hooks.pop("reaction")
    done(live, a, pid)
    assert {x["version"]["price"] for x in net.seen["reaction"][-3:]} == {"90000.00"}
    assert reactions(live, a, pid)["needs_retest"] is False


def test_reverting_an_edit_makes_the_matching_results_current_again(live, net):
    a = register(live)
    pid = mk(live, a)
    done(live, a, pid)
    patch(live, a, pid, 1, {"price": "41000"})
    assert reactions(live, a, pid)["needs_retest"] is True
    patch(live, a, pid, 1, {"price": "40000"})
    assert reactions(live, a, pid)["needs_retest"] is False


# ---- interview ----------------------------------------------------------------------------------
def test_interview_uses_version_context_and_refuses_stale_reaction(live, net):
    a = register(live)
    pid = mk(live, a)
    done(live, a, pid)
    p0 = reactions(live, a, pid)["personas"][0]["persona_id"]
    url = lambda n: base(a, pid, n=n) + f"/personas/{p0}/interview"
    assert live.post(url(1) + "/messages", json={"message": "Mau beli?"}, headers=a["h"]).status_code == 201
    seen = net.seen["interview"][-1]
    assert seen["version"]["name"] == "Es krim rasa bawang" and seen["version"]["price"] == "40000.00"
    patch(live, a, pid, 1, {"price": "55000"})
    r = live.post(url(1) + "/messages", json={"message": "Dan sekarang?"}, headers=a["h"])
    assert r.status_code == 409 and r.json()["code"] == "retest_required"    # no persona voice for unverified content
    old = live.get(url(1), headers=a["h"]).json()["messages"]
    assert len(old) == 2 and all(m["needs_retest"] is True for m in old)      # readable, flagged
    done(live, a, pid)
    assert live.post(url(1) + "/messages", json={"message": "Dan sekarang?"}, headers=a["h"]).status_code == 201
    seen = net.seen["interview"][-1]
    assert seen["version"]["price"] == "55000.00" and seen["history"] == []   # the old exchange is not context
    msgs = live.get(url(1), headers=a["h"]).json()["messages"]
    assert [m["needs_retest"] for m in msgs] == [True, True, False, False]


# ---- readiness / recommendations ------------------------------------------------------------------
def test_old_content_evidence_does_not_count_for_readiness_or_recommendation(live, net):
    a = register(live)
    pid = mk(live, a)
    done(live, a, pid)
    t = live.post(base(a, pid) + "/real-tests", json={"observed_on": "2026-01-02", "participants": 10, "interested": 8},
                  headers=a["h"])
    assert t.status_code == 201
    ready = live.get(base(a, pid) + "/readiness", headers=a["h"]).json()
    assert ready["basis"]["uji_nyata_dihitung"] == 1 and ready["basis"]["tanggapan_persona"] == 3
    assert ready["needs_retest"] is False
    patch(live, a, pid, 1, {"target": "Pelajar SMA"})
    ready = live.get(base(a, pid) + "/readiness", headers=a["h"]).json()
    assert ready["needs_retest"] is True and ready["basis"]["uji_nyata_dihitung"] == 0
    assert ready["basis"]["tanggapan_persona"] == 0 and ready["status"] == "Revisi Dulu"
    assert any("diuji ulang" in r.lower() or "uji ulang" in r.lower() for r in ready["reasons"])
    r = live.post(base(a, pid) + "/recommendations", json={}, headers=a["h"])
    assert r.status_code == 409 and r.json()["code"] in ("analysis_required", "retest_required")
    tests = live.get(base(a, pid) + "/real-tests", headers=a["h"]).json()["tests"]
    assert tests[0]["needs_retest"] is True                                   # still readable


# ---- finding 5: delete ------------------------------------------------------------------------------
def test_delete_version_keeps_other_versions_and_refuses_the_last(live, net):
    a = register(live)
    pid = mk(live, a)
    revise(live, a, pid, ICE2, 1)
    revise(live, a, pid, {**ICE2, "price": "75000"}, 2)
    done(live, a, pid, n=2)
    imp = live.get(base(a, pid, n=2) + "/delete-impact", headers=a["h"])
    assert imp.status_code == 200 and imp.json()["analysis_runs"] == 1 and imp.json()["version_no"] == 2
    assert live.delete(base(a, pid, n=2), headers=a["h"]).status_code == 204
    assert live.delete(base(a, pid, n=2), headers=a["h"]).status_code == 204   # idempotent
    vs = live.get(f"/businesses/{a['bid']}/products/{pid}/versions", headers=a["h"]).json()["versions"]
    assert [v["version_no"] for v in vs] == [1, 3]
    assert live.get(base(a, pid, n=2), headers=a["h"]).status_code == 404
    assert live.get(base(a, pid, n=3), headers=a["h"]).status_code == 200
    assert live.get(f"/businesses/{a['bid']}/products/{pid}", headers=a["h"]).json()["latest_version"]["version_no"] == 3
    revise(live, a, pid, ICE1, 3)                                              # numbers are never reused
    assert [v["version_no"] for v in live.get(f"/businesses/{a['bid']}/products/{pid}/versions", headers=a["h"]).json()["versions"]] == [1, 3, 4]
    assert live.delete(base(a, pid, n=1), headers=a["h"]).status_code == 204
    assert live.delete(base(a, pid, n=3), headers=a["h"]).status_code == 204
    r = live.delete(base(a, pid, n=4), headers=a["h"])
    assert r.status_code == 409 and r.json()["code"] == "last_version"
    assert live.get(base(a, pid, n=4), headers=a["h"]).status_code == 200


def test_delete_product_hides_it_everywhere_but_keeps_owner_data(live, net, db):
    a = register(live)
    sql(db, "UPDATE entitlements SET product_limit=NULL WHERE business_id=%s", a["bid"])
    keep, gone = mk(live, a), mk(live, a, {**ICE1, "name": "Teh melati"})
    done(live, a, gone)
    revise(live, a, gone, ICE2, 1)
    comps = live.get(base(a, gone) + "/competitors", headers=a["h"]).json()
    ev = comps["offers"][0]["evidence_id"]
    imp = live.get(f"/businesses/{a['bid']}/products/{gone}/delete-impact", headers=a["h"])
    assert imp.status_code == 200 and imp.json()["versions"] == 2 and imp.json()["analysis_runs"] == 1
    assert {"personas", "customer_reviews", "transactions", "stock_snapshots", "data_imports"} <= set(imp.json())
    assert live.delete(f"/businesses/{a['bid']}/products/{gone}", headers=a["h"]).status_code == 204
    assert live.delete(f"/businesses/{a['bid']}/products/{gone}", headers=a["h"]).status_code == 204
    ids = [p["product_id"] for p in live.get(f"/businesses/{a['bid']}/products", headers=a["h"]).json()["products"]]
    assert ids == [keep]
    for path in (f"/products/{gone}", f"/products/{gone}/versions", f"/products/{gone}/versions/1",
                 f"/products/{gone}/compare?from_version=1&to_version=2", f"/products/{gone}/versions/1/reactions",
                 f"/products/{gone}/versions/1/readiness", f"/products/{gone}/delete-impact"):
        assert live.get(f"/businesses/{a['bid']}{path}", headers=a["h"]).status_code == 404, path
    assert live.get(f"/businesses/{a['bid']}/refs/pesaing/{ev}", headers=a["h"]).status_code == 404
    assert live.get(f"/businesses/{a['bid']}/evidence/{ev}", headers=a["h"]).status_code == 404
    d = live.get(f"/businesses/{a['bid']}/daily-summary", headers=a["h"])
    assert d.status_code == 200 and "Teh melati" not in json.dumps(d.json(), ensure_ascii=False)
    assert live.get(f"/businesses/{a['bid']}", headers=a["h"]).json()["product_count"] == 1
    # the owner's rows are still there (soft delete), only unreadable through the API
    assert sql(db, "SELECT count(*) FROM analysis_runs WHERE product_id=%s", gone) == [(1,)]
    assert sql(db, "SELECT count(*) FROM product_versions WHERE product_id=%s", gone) == [(2,)]
    assert live.get(f"/businesses/{a['bid']}/products/{keep}", headers=a["h"]).status_code == 200


def test_delete_needs_membership_of_the_owning_business(live, net, db):
    a, b = register(live), register(live)
    pid = mk(live, a)
    assert live.delete(f"/businesses/{a['bid']}/products/{pid}", headers=b["h"]).status_code == 403
    assert live.delete(base(a, pid), headers=b["h"]).status_code == 403
    assert live.get(f"/businesses/{a['bid']}/products/{pid}/delete-impact", headers=b["h"]).status_code == 403
    # own business, someone else's product id: not found, and nothing happens to it
    assert live.delete(f"/businesses/{b['bid']}/products/{pid}", headers=b["h"]).status_code == 404
    assert live.delete(f"/businesses/{b['bid']}/products/{pid}/versions/1", headers=b["h"]).status_code == 404
    assert live.delete(f"/businesses/{a['bid']}/products/{pid}", headers={}).status_code == 401
    assert live.get(f"/businesses/{a['bid']}/products/{pid}", headers=a["h"]).status_code == 200
    # the database refuses it too: another member's UPDATE finds no visible row
    with psycopg.connect(db.app_url) as c:
        c.execute("SELECT set_config('app.user_id', %s, true)", (b["json"]["user"]["user_id"],))
        n = c.execute("UPDATE products SET deleted_at=now() WHERE id=%s", (pid,)).rowcount
        assert n == 0


def test_deleted_product_does_not_count_for_the_free_quota(live, net):
    a = register(live, plan="gratis")                                         # Gratis: one product
    pid = mk(live, a)
    r = live.post(f"/businesses/{a['bid']}/products", json={**ICE1, "name": "Lain"}, headers=a["h"])
    assert r.status_code == 403 and r.json()["code"] == "product_quota"
    assert live.delete(f"/businesses/{a['bid']}/products/{pid}", headers=a["h"]).status_code == 204
    assert live.post(f"/businesses/{a['bid']}/products", json={**ICE1, "name": "Lain"}, headers=a["h"]).status_code == 201


def test_database_still_refuses_unmanaged_content_updates(live, db):
    a = register(live)
    pid = mk(live, a)
    with psycopg.connect(db.admin_url, autocommit=True) as c:
        with pytest.raises(psycopg.errors.RaiseException, match="penyuntingan"):
            c.execute("UPDATE product_versions SET price=1 WHERE product_id=%s", (pid,))


# ---- R2/A: old personas already holding product text are scrubbed when building agent input ---------
def test_old_persona_profile_with_product_text_is_scrubbed_without_changing_id(live, net, db):
    a = register(live)
    pid = mk(live, a)
    done(live, a, pid)
    revise(live, a, pid, ICE2, 1)
    live.delete(base(a, pid, n=1), headers=a["h"])                     # V1 name must still count as a leak term
    ids = [p["persona_id"] for p in reactions(live, a, pid, n=2)["personas"]]
    with psycopg.connect(db.admin_url, autocommit=True) as c:
        c.execute("UPDATE personas SET profile = jsonb_set(jsonb_set(profile, '{needs}', %s::jsonb), '{habits}', %s::jsonb) "
                  "WHERE product_id=%s", (json.dumps('Suka jajan. Mau Es krim rasa bawang tiap hari. Hemat. Konteks: {"name":"Es krim rasa bawang","price":"40000"}'),
                                          json.dumps("Es krim yoghurt tinggi protein cocok. Ke kampus."), pid))
    done(live, a, pid, n=2)
    seen = net.seen["reaction"][-1]["persona"]
    blob = json.dumps(seen["profile"], ensure_ascii=False).lower()
    assert "bawang" not in blob and "konteks" not in blob and "40000" not in blob and "yoghurt" not in blob, blob
    assert "suka jajan" in blob and "hemat" in blob and "ke kampus" in blob
    assert [p["persona_id"] for p in reactions(live, a, pid, n=2)["personas"]] == ids


def test_product_lists_its_surviving_version_numbers(live):
    a = register(live)
    pid = mk(live, a)
    revise(live, a, pid, ICE2, 1)
    revise(live, a, pid, {**ICE2, "price": "71000"}, 2)
    assert live.delete(base(a, pid, n=2), headers=a["h"]).status_code == 204
    r = live.get(f"/businesses/{a['bid']}/products", headers=a["h"]).json()["products"][0]
    assert r["version_nos"] == [1, 3] and r["version_count"] == 2 and r["next_version_no"] == 4
