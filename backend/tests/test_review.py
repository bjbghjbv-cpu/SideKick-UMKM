"""T4a: F06 Reporting/Critic chain + consultation, F07 readiness/criteria/real tests/comparison, F13 decisions.

U05 through HTTP, U04 as far as possible before review data exists (T5 completes it). Real local Postgres;
Reporting/Critic/consult answers are controlled responses (httpx.MockTransport): no network, keys or paid calls.
"""
import json
import uuid
from datetime import date, timedelta

import httpx2 as httpx
import psycopg
import pytest
from fastapi.testclient import TestClient

from conftest import PRODUCT, register
from helpers_ai import SETTINGS
from helpers_review import ReviewNet, calc, good_draft
from sidekick import retrieval
from sidekick.app import create_app
from sidekick.config import Settings
from sidekick.review_core import lower
from sidekick.contracts import Readiness
from test_analysis import COFFEE, base, demo_workspace, product, sql, start

TODAY = date.today()


@pytest.fixture
def net():
    return ReviewNet()


@pytest.fixture
def live(db, tmp_path, net):
    app = create_app(db.app_url, [], tmp_path / "o", settings=SETTINGS, provider_overrides={"live": net.provider})
    with TestClient(app) as c:
        c.app_ = app
        yield c


def hook(net, role, **by_attempt):
    """Controlled answers; count calls in net.calls."""
    net.hooks[role] = by_attempt["fn"]


def analysed(live, a=None, body=None):
    a = a or register(live)
    pid = product(live, a, body)
    assert start(live, a, pid).status_code == 202
    return a, pid


def rec(live, a, pid, n=1, key=None, question=None):
    h = {**a["h"], **({"Idempotency-Key": key} if key else {})}
    r = live.post(base(a, pid, n=n) + "/recommendations", json={"question": question} if question else {}, headers=h)
    assert r.status_code in (200, 202), r.text
    out = live.get(f"/businesses/{a['bid']}/recommendation-runs/{r.json()['rec_run_id']}", headers=a["h"])
    return out.json()


def ready(live, a, pid, n=1):
    return live.get(base(a, pid, n=n) + "/readiness", headers=a["h"]).json()


def criteria(live, a, pid, n=1, minp=10, share="0.5"):
    r = live.post(base(a, pid, n=n) + "/criteria", json={"min_participants": minp, "min_interested_share": share}, headers=a["h"])
    assert r.status_code == 201, r.text
    return r.json()


def real_test(live, a, pid, n=1, participants=20, interested=12, days_ago=0, origin="Data Aktual"):
    r = live.post(base(a, pid, n=n) + "/real-tests", json={
        "observed_on": str(TODAY - timedelta(days=days_ago)), "participants": participants, "interested": interested,
        "origin": origin}, headers=a["h"])
    return r


def edit_v2(live, a, pid, **kw):
    r = live.put(f"/businesses/{a['bid']}/products/{pid}", json={**COFFEE, **kw, "base_version": 1}, headers=a["h"])
    assert r.status_code == 200, r.text


def critic_says(net, verdict, **extra):
    net.hooks["critic"] = lambda p: json.dumps({"verdict": verdict, "reasons": ["uji"], **extra})


# ---- 1. U05 through HTTP ---------------------------------------------------------------------
def test_u05_v1_test_demo_test_and_simulation_cannot_launch_v2_but_a_qualifying_v2_test_can(live, net):
    a, pid = analysed(live)
    criteria(live, a, pid, 1)
    assert real_test(live, a, pid, 1).status_code == 201  # a qualifying Data Aktual test of v1
    assert rec(live, a, pid, 1)["status"] == "diterbitkan"
    r1 = ready(live, a, pid, 1)
    assert r1["status"] == "Siap Diluncurkan", r1
    edit_v2(live, a, pid, description="Kopi susu botol lebih kecil")
    assert start(live, a, pid, n=2).status_code == 202
    # nothing carries over: not the v1 test, not the v1 criteria, not the v1 review
    r2 = ready(live, a, pid, 2)
    assert r2["status"] == "Siap Uji Pasar Terbatas" and r2["missing"]
    assert any("Kriteria" in m for m in r2["missing"])
    # simulation tests do not count, even with criteria and an approving review
    criteria(live, a, pid, 2)
    assert real_test(live, a, pid, 2, origin="Simulasi AI").status_code == 201
    assert rec(live, a, pid, 2)["status"] == "diterbitkan"
    sim = ready(live, a, pid, 2)
    assert sim["status"] == "Siap Uji Pasar Terbatas" and sim["computed_status"] == "Siap Uji Pasar Terbatas"
    assert any("Simulasi AI" in x for x in sim["reasons"])
    # a Data Demo test cannot even be recorded in a normal workspace
    assert real_test(live, a, pid, 2, origin="Data Demo").status_code == 422
    # a TEST recorded after the review finished never counts as reviewed, even with an earlier observed date
    t = real_test(live, a, pid, 2, days_ago=3)
    assert t.status_code == 201
    late = ready(live, a, pid, 2)
    assert late["status"] == "Siap Uji Pasar Terbatas"
    assert any("setelah tinjauan" in x for x in late["reasons"]), late
    # a new review completed after the test approves it: now v2 can launch
    assert rec(live, a, pid, 2)["status"] == "diterbitkan"
    assert ready(live, a, pid, 2)["status"] == "Siap Diluncurkan"
    assert ready(live, a, pid, 1)["status"] == "Siap Diluncurkan"  # v1 stays on its own facts
    # a later review that rejects lowers it again, with the reason on record
    critic_says(net, "Perlu data tambahan", data_question="Berapa calon pembeli yang membatalkan karena ukuran?")
    assert rec(live, a, pid, 2)["status"] == "perlu_data"
    low = ready(live, a, pid, 2)
    assert low["status"] == "Siap Uji Pasar Terbatas" and low["downgrade_reason"]
    hist = live.get(base(a, pid, n=2) + "/readiness/history", headers=a["h"]).json()["assessments"]
    assert hist[0]["previous_status"] == "Siap Diluncurkan" and "Turun dari" in hist[0]["downgrade_reason"]
    assert [h["status"] for h in hist][-1] == "Siap Uji Pasar Terbatas"  # old assessments stay readable


def test_a_later_contradicting_real_test_lowers_the_status(live, net):
    a, pid = analysed(live)
    criteria(live, a, pid)
    real_test(live, a, pid)
    rec(live, a, pid)
    r0 = ready(live, a, pid)
    assert r0["status"] == "Siap Diluncurkan", r0
    real_test(live, a, pid, participants=20, interested=2)  # the newest observation contradicts
    r = ready(live, a, pid)
    assert r["status"] == "Siap Uji Pasar Terbatas" and r["downgrade_reason"]


def test_criteria_after_the_test_still_counts_and_later_criteria_is_a_new_row(live, net):
    a, pid = analysed(live)
    real_test(live, a, pid)
    criteria(live, a, pid)  # recorded after the test (PRD: only before the assessment/review matters)
    rec(live, a, pid)
    assert ready(live, a, pid)["status"] == "Siap Diluncurkan"
    criteria(live, a, pid, minp=5)
    lst = live.get(base(a, pid) + "/criteria", headers=a["h"]).json()["criteria"]
    assert len(lst) == 2 and lst[0]["current"] and lst[0]["min_participants"] == 5


def test_real_test_validation_and_demo_rules(live, db):
    a, pid = analysed(live)
    b = base(a, pid) + "/real-tests"
    bad = live.post(b, json={"observed_on": str(TODAY), "participants": 5, "interested": 6}, headers=a["h"])
    assert bad.status_code == 422 and bad.json()["errors"][0]["field"] == "interested"
    fut = live.post(b, json={"observed_on": str(TODAY + timedelta(days=2)), "participants": 5, "interested": 1}, headers=a["h"])
    assert fut.status_code == 422 and fut.json()["errors"][0]["field"] == "observed_on"
    # the database enforces the same rules (API role, trigger): future date, interested > participants, Data Demo
    with psycopg.connect(db.app_url) as c:
        c.execute("SELECT set_config('app.user_id', %s, true)", (a["json"]["user"]["user_id"],))
        v = c.execute("SELECT id FROM product_versions WHERE product_id=%s", (pid,)).fetchone()[0]
        ins = ("INSERT INTO real_tests (business_id, product_id, version_id, origin, observed_on, participants, interested,"
               " created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)")
        base_args = (a["bid"], pid, v, "Data Aktual", TODAY, 5, 1, a["json"]["user"]["user_id"])
        for args, err in (((*base_args[:4], TODAY + timedelta(days=3), 5, 1, base_args[7]), psycopg.errors.RaiseException),
                          ((*base_args[:5], 5, 9, base_args[7]), psycopg.errors.CheckViolation),
                          ((*base_args[:3], "Data Demo", *base_args[4:]), psycopg.errors.RaiseException)):
            with pytest.raises(err):
                c.execute(ins, args)
            c.rollback()
            c.execute("SELECT set_config('app.user_id', %s, true)", (a["json"]["user"]["user_id"],))


# ---- 2. chain rules ----------------------------------------------------------------------------
def test_one_revision_only_counts_the_calls(live, net):
    a, pid = analysed(live)
    critic_says(net, "Turunkan keyakinan")  # never satisfied
    out = rec(live, a, pid)
    assert net.calls["reporting"] == 1 and net.calls["reporting_revision"] == 1 and net.calls["critic"] == 2
    assert out["status"] == "diterbitkan"  # second check still Turunkan but Python checks pass: published, lowered
    assert [r["stage"] for r in out["recommendations"]] == ["draf", "revisi", "diterbitkan"]
    assert [r["attempt"] for r in out["reviews"]] == [1, 2]
    assert out["recommendations"][-1]["model_status"] == "Siap Uji Pasar Terbatas"
    assert out["reviews"][-1]["verdict"] == "Turunkan keyakinan"


def test_first_check_needing_data_stops_with_one_specific_question(live, net):
    a, pid = analysed(live)
    critic_says(net, "Perlu data tambahan", data_question="Berapa calon pembeli yang menolak karena ukuran?")
    out = rec(live, a, pid)
    assert out["status"] == "perlu_data" and out["data_question"].startswith("Berapa calon pembeli")
    assert not out["published"] and net.calls.get("reporting_revision", 0) == 0 and net.calls["critic"] == 1


def test_failed_critic_call_holds_the_recommendation(live, net):
    a, pid = analysed(live)
    net.hooks["critic"] = lambda p: httpx.Response(500, json={"error": "x"})
    out = rec(live, a, pid)
    assert out["status"] == "ditahan" and not out["published"] and "ditahan" in out["hold_reason"]
    assert out["reviews"][0]["status"] == "gagal" and out["reviews"][0]["failure_reason"]
    assert [r["stage"] for r in out["recommendations"]] == ["draf"]  # visible, but never published
    assert ready(live, a, pid)["model_opinion"] is None
    # contract-breaking critic output is a failed check too
    net.hooks["critic"] = lambda p: "bukan json"
    assert rec(live, a, pid)["status"] == "ditahan"


def test_invented_ref_is_rejected_and_nothing_is_stored(live, net):
    a, pid = analysed(live)

    def bad(p):
        d = good_draft(p)
        d["claims"][0]["refs"].append({"type": "reaksi", "id": str(uuid.uuid4())})
        return json.dumps(d)
    net.hooks["reporting"] = bad
    out = rec(live, a, pid)
    assert out["status"] == "ditahan" and "tidak ada" in out["hold_reason"] and out["recommendations"] == []
    assert net.calls.get("critic", 0) == 0


def test_claim_without_support_must_say_so(live, net):
    a, pid = analysed(live)
    d = lambda p: json.dumps({**good_draft(p), "claims": [{"claim_id": "k1", "text": "Pasar besar."}]})  # noqa: E731
    net.hooks["reporting"] = d
    out = rec(live, a, pid)
    assert out["status"] == "ditahan" and "supported=false" in out["hold_reason"]

    def honest(p):
        return json.dumps({**good_draft(p), "claims": [{"claim_id": "k1", "text": "Ukuran pasar belum diketahui.",
                                                        "supported": False, "support_note": "Belum ada data penjualan."}]})
    net.hooks["reporting"] = honest
    out = rec(live, a, pid)
    assert out["status"] == "diterbitkan" and out["recommendations"][-1]["claims"][0]["supported"] is False


def test_foreign_refs_rejected_by_api_and_by_rls_alone(live, net, db):
    a, pid = analysed(live)
    other, opid = analysed(live)
    foreign_ev = live.get(base(other, opid) + "/competitors", headers=other["h"]).json()["offers"][0]["evidence_id"]
    foreign_rx = [p for p in live.get(base(other, opid) + "/reactions", headers=other["h"]).json()["personas"]][0]
    # opening: another business's ref does not exist for the caller
    for t, i in (("pesaing", foreign_ev),):
        assert live.get(f"/businesses/{a['bid']}/refs/{t}/{i}", headers=a["h"]).status_code == 404
        assert live.get(f"/businesses/{other['bid']}/refs/{t}/{i}", headers=a["h"]).status_code == 403
    # a draft citing it is rejected at validation
    net.hooks["reporting"] = lambda p: json.dumps({**good_draft(p), "claims": [{
        "claim_id": "k1", "text": "x", "refs": [{"type": "pesaing", "id": foreign_ev}]}]})
    out = rec(live, a, pid)
    assert out["status"] == "ditahan" and "tidak ada" in out["hold_reason"]
    # RLS + trigger alone: the API role, acting as user A, cannot write or see anything of business B
    uid = a["json"]["user"]["user_id"]
    with psycopg.connect(db.app_url) as c:
        c.execute("SELECT set_config('app.user_id', %s, true)", (uid,))
        assert c.execute("SELECT count(*) FROM evidence WHERE business_id=%s", (other["bid"],)).fetchone()[0] == 0
        ver = c.execute("SELECT id FROM product_versions WHERE product_id=%s", (pid,)).fetchone()[0]
        run = c.execute("INSERT INTO recommendation_runs (business_id, product_id, version_id, mode, status) "
                        "VALUES (%s,%s,%s,'live','gagal') RETURNING id", (a["bid"], pid, ver)).fetchone()[0]
        recid = c.execute("INSERT INTO recommendations (business_id, product_id, version_id, rec_run_id, seq, stage, "
                          "summary, claims) VALUES (%s,%s,%s,%s,1,'draf','s','[]') RETURNING id",
                          (a["bid"], pid, ver, run)).fetchone()[0]
        ins = ("INSERT INTO recommendation_refs (business_id, product_id, version_id, recommendation_id, claim_id, "
               "ref_type, ref_id) VALUES (%s,%s,%s,%s,'k1','pesaing',%s)")
        c.execute("SAVEPOINT s")
        with pytest.raises(psycopg.errors.RaiseException):  # B's evidence is invisible, so it does not "exist"
            c.execute(ins, (a["bid"], pid, ver, recid, foreign_ev))
        c.execute("ROLLBACK TO s")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):  # and A cannot write rows into B's business at all
            c.execute("INSERT INTO owner_criteria (business_id, product_id, version_id, min_participants, "
                      "min_interested_share, created_by) VALUES (%s,%s,%s,1,0.5,%s)", (other["bid"], opid, ver, uid))


def test_superseded_run_refs_are_rejected(live, net, db):
    a, pid = analysed(live)
    old_ev = live.get(base(a, pid) + "/competitors", headers=a["h"]).json()["offers"][0]["evidence_id"]
    sql(db, "UPDATE analysis_runs SET is_current=false WHERE product_id=%s", pid)
    sql(db, "INSERT INTO analysis_runs (business_id, product_id, version_id, phase, cache_key, status, mode, total_steps) "
            "SELECT business_id, product_id, version_id, phase, 'baru', 'selesai', 'live', total_steps FROM analysis_runs "
            "WHERE product_id=%s LIMIT 1", pid)
    net.hooks["reporting"] = lambda p: json.dumps({"summary": "s", "status": "Revisi Dulu", "claims": [{
        "claim_id": "k1", "text": "x", "refs": [{"type": "pesaing", "id": old_ev}]}]})
    out = rec(live, a, pid)
    assert out["status"] == "ditahan" and "digantikan" in out["hold_reason"]
    # opening the old record still works for the owner (it is marked superseded), only new claims may not cite it
    op = live.get(f"/businesses/{a['bid']}/refs/pesaing/{old_ev}", headers=a["h"]).json()
    assert op["superseded"] is True


def test_model_cannot_raise_status_above_the_readiness_cap(live, net):
    assert lower(Readiness.UJI_TERBATAS, Readiness.DILUNCURKAN) == Readiness.UJI_TERBATAS
    assert lower(Readiness.DILUNCURKAN, Readiness.REVISI) == Readiness.REVISI
    a, pid = analysed(live)
    net.hooks["reporting"] = lambda p: json.dumps(good_draft(p, status="Siap Diluncurkan"))
    critic_says(net, "Terkonfirmasi", status="Siap Diluncurkan")
    out = rec(live, a, pid)
    checks = out["reviews"][0]["deterministic"]
    assert any(c["check"] == "batas_status" and not c["ok"] for c in checks)
    assert out["reviews"][0]["model_verdict"] == "Terkonfirmasi" and out["reviews"][0]["verdict"] == "Turunkan keyakinan"
    r = ready(live, a, pid)
    assert r["status"] != "Siap Diluncurkan" and r["computed_status"] == "Siap Uji Pasar Terbatas"


def test_idempotent_double_click_runs_one_chain(live, net):
    a, pid = analysed(live)
    h = {**a["h"], "Idempotency-Key": "kunci-1"}
    r1 = live.post(base(a, pid) + "/recommendations", json={}, headers=h)
    r2 = live.post(base(a, pid) + "/recommendations", json={}, headers=h)
    assert r1.json()["rec_run_id"] == r2.json()["rec_run_id"] and r2.status_code == 200
    assert net.calls["reporting"] == 1 and net.calls["critic"] == 1
    other = live.post(base(a, pid) + "/recommendations", json={"question": "lain"}, headers=h)
    assert other.status_code == 409 and other.json()["code"] == "idempotency_mismatch"


def test_stale_running_chain_is_recoverable(live, net, db):
    a, pid = analysed(live)
    sql(db, "INSERT INTO recommendation_runs (business_id, product_id, version_id, mode, status, updated_at) "
            "SELECT business_id, product_id, id, 'live', 'berjalan', now() - interval '1 hour' FROM product_versions "
            "WHERE product_id=%s", pid)
    # a fresh 'berjalan' chain blocks (double click), a stale one does not
    out = rec(live, a, pid)
    assert out["status"] == "diterbitkan"
    runs = live.get(base(a, pid) + "/recommendation-runs", headers=a["h"]).json()["runs"]
    assert sorted(r["status"] for r in runs) == ["diterbitkan", "gagal"]
    assert "berhenti" in next(r for r in runs if r["status"] == "gagal")["hold_reason"]
    sql(db, "INSERT INTO recommendation_runs (business_id, product_id, version_id, mode, status) "
            "SELECT business_id, product_id, id, 'live', 'berjalan' FROM product_versions WHERE product_id=%s", pid)
    calls = net.calls["reporting"]
    again = live.post(base(a, pid) + "/recommendations", json={}, headers=a["h"])
    assert again.status_code == 200 and net.calls["reporting"] == calls  # active and fresh: reused, no new chain


def test_unconfigured_service_fails_honestly_and_readiness_still_works(db, tmp_path):
    app = create_app(db.app_url, [], tmp_path / "o", settings=Settings())
    with TestClient(app) as c:
        a = register(c)
        pid = product(c, a)
        assert start(c, a, pid).status_code == 202  # analysis run itself fails honestly (T3a)
        criteria(c, a, pid)
        body = {"question": "Apa risikonya?"}
        r = c.post(base(a, pid) + "/recommendations", json=body, headers=a["h"])
        assert r.status_code == 409 and r.json()["code"] == "analysis_required"  # the analysis itself failed
        sql(db, "UPDATE analysis_runs SET status='selesai' WHERE version_id=(SELECT id FROM product_versions WHERE product_id=%s)", pid)
        r = c.post(base(a, pid) + "/recommendations", json=body, headers=a["h"])
        assert r.status_code == 202 and r.json()["status"] == "gagal" and "belum dikonfigurasi" in r.json()["hold_reason"]
        assert r.json()["question"] == "Apa risikonya?"  # the owner's input is kept
        rd = c.get(base(a, pid) + "/readiness", headers=a["h"]).json()
        assert rd["status"] == "Revisi Dulu" and any("tanggapan" in x for x in rd["concept_notes"])
        assert c.get(base(a, pid) + "/criteria", headers=a["h"]).json()["criteria"][0]["min_participants"] == 10


# ---- 3. U04 (as far as possible before reviews exist) -------------------------------------------
def tema_calc(db, pid, themes, total, start="2026-11-01", end="2026-11-30"):
    sql(db, "INSERT INTO calculations (business_id, product_id, version_id, run_id, kind, origin, result) "
            "SELECT r.business_id, r.product_id, r.version_id, r.id, 'tema', 'Data Aktual', %s::jsonb FROM analysis_runs r "
            "WHERE r.product_id=%s AND r.is_current",
        json.dumps({"period": [start, end], "unique_total": total, "duplicates_dropped": 0,
                    "by_role": {"pelanggan": themes}, "role_totals": {"pelanggan": total}, "totals": themes}), pid)


def test_u04_price_main_complaint_claim_is_lowered_with_counts_period_and_minor_theme(live, net, db):
    a, pid = analysed(live)
    tema_calc(db, pid, {"harga": 1, "segel": 8}, 9)

    def draft(p):
        t = calc(p, "tema")
        d = good_draft(p)
        d["claims"].append({"claim_id": "k2", "kind": "keluhan_utama", "theme": "harga", "period": ["2026-11-01", "2026-11-30"],
                            "text": "Harga adalah keluhan utama pelanggan.", "refs": [{"type": "hitungan", "id": t["id"]}]})
        return json.dumps(d)
    net.hooks["reporting"] = draft
    critic_says(net, "Terkonfirmasi")  # the model missed it; the Python check tightens
    out = rec(live, a, pid)
    r1 = out["reviews"][0]
    assert r1["model_verdict"] == "Terkonfirmasi" and r1["verdict"] == "Turunkan keyakinan"
    bad = [c for c in r1["deterministic"] if not c["ok"]]
    assert bad[0]["check"] == "keluhan_utama" and "hanya 1" in bad[0]["detail"] or "tidak tertinggi" in bad[0]["detail"]
    assert "1 dari 9" in r1["corrected_claims"][0]["text"] and "2026-11-01" in r1["corrected_claims"][0]["text"]
    assert "tema minor" in r1["corrected_claims"][0]["text"] and "segel" in r1["corrected_claims"][0]["text"]
    final = out["recommendations"][-1]
    k2 = next(c for c in final["claims"] if c["claim_id"] == "k2")
    assert out["status"] == "diterbitkan"
    # published text = the revised, re-checked wording; the original and the correction stay beside it
    assert "tema minor" in k2["text"] and "1 dari 9" in k2["text"] and "2026-11-01" in k2["text"]
    assert k2["original_text"] == "Harga adalah keluhan utama pelanggan."
    assert "tema minor" in k2["correction"] and k2["reason"]
    assert k2["lowered"] is False  # the final check confirmed the revised wording
    assert net.calls["reporting_revision"] == 1


def test_wrong_persona_count_period_and_quote_are_caught_in_python(live, net, db):
    a, pid = analysed(live)
    tema_calc(db, pid, {"segel": 8}, 8)

    def draft(p):
        t = calc(p, "tema")
        d = good_draft(p)
        d["claims"][0]["text"] = "4 dari 5 persona menolak."            # truth: 1 dari 3
        d["claims"][0]["persona_count"] = {"attitude": "Menolak", "n": 4, "of": 5}
        d["claims"][0]["refs"][1]["quote"] = "kutipan karangan"          # not in the original text
        d["claims"].append({"claim_id": "k2", "text": "Segel bermasalah.", "period": ["2026-10-01", "2026-10-31"],
                            "refs": [{"type": "hitungan", "id": t["id"]}]})
        return json.dumps(d)
    net.hooks["reporting"] = draft
    critic_says(net, "Terkonfirmasi")
    out = rec(live, a, pid)
    kinds = {c["check"] for c in out["reviews"][0]["deterministic"] if not c["ok"]}
    # U2: the backend itself corrects the persona count and replaces the quote with the original text before the
    # check; what it cannot fix (a period that contradicts the stored calculation) is still caught
    assert kinds == {"periode"}
    k1 = out["recommendations"][0]["claims"][0]
    assert "1 dari 3 persona menolak" in k1["text"] and k1["persona_count"]["n"] == 1 and "karangan" not in str(k1["refs"])
    assert out["reviews"][0]["verdict"] == "Turunkan keyakinan"


# ---- 4. retrieval + consultation ----------------------------------------------------------------
def test_scope_is_filtered_before_vector_search_and_negative_evidence_is_never_lost(live, net, db):
    a, pid = analysed(live)
    other, opid = analysed(live)
    with psycopg.connect(db.admin_url) as c:
        c.row_factory = psycopg.rows.dict_row
        v = c.execute("SELECT * FROM product_versions WHERE product_id=%s", (pid,)).fetchone()
        ov = c.execute("SELECT * FROM product_versions WHERE product_id=%s", (opid,)).fetchone()
        retrieval.sync(c, v)
        retrieval.sync(c, ov)
        c.commit()
        hits = retrieval.search(c, v, "Kopi A 250 g Rp50.000", k=1)
        ids = {h["ref_id"] for h in hits}
        foreign = {str(r["ref_id"]) for r in c.execute("SELECT ref_id FROM retrieval_chunks WHERE version_id=%s", (ov["id"],))}
        assert not (ids & foreign) and len(hits) >= 2  # k=1 plus the negative evidence
        assert any(h["polarity"] == "negatif" for h in hits)
        assert hits[0]["ref_type"] == "pesaing"  # the question's own best match still ranks first


def test_consultation_cites_refs_without_interviews_and_keeps_negative_evidence(live, net):
    a, pid = analysed(live)  # no interview was ever opened
    r = live.post(base(a, pid) + "/consultation/messages", json={"message": "Kopi A 250 g Rp50.000 harganya wajar?"}, headers=a["h"])
    assert r.status_code == 201, r.text
    j = r.json()
    assert j["reply"]["refs"] and all(x["origin"] and x["label"] for x in j["reply"]["refs"])
    assert any(x["polarity"] == "negatif" for x in j["retrieved"])  # the rejection is in front of the model
    opened = live.get(f"/businesses/{a['bid']}/refs/{j['reply']['refs'][0]['type']}/{j['reply']['refs'][0]['id']}", headers=a["h"])
    assert opened.status_code == 200 and opened.json()["text"] and opened.json()["version_id"]


def test_consultation_without_evidence_asks_a_specific_question_and_costs_nothing(live, net):
    a = register(live)
    pid = product(live, a)  # no analysis at all
    r = live.post(base(a, pid) + "/consultation/messages", json={"message": "Apa langkah selanjutnya?"}, headers=a["h"])
    j = r.json()
    assert r.status_code == 201 and j["reply"]["insufficient"] and j["reply"]["question"] and not j["provider_called"]
    assert j["quota"]["used"] == 0 and net.calls.get("consult", 0) == 0


def test_model_insufficient_answer_must_carry_one_question(live, net):
    a, pid = analysed(live)
    net.hooks["consult"] = lambda p: json.dumps({"answer": "Belum cukup.", "insufficient": True})
    r = live.post(base(a, pid) + "/consultation/messages", json={"message": "Kapan sebaiknya meluncur?"}, headers=a["h"])
    assert r.status_code == 502 and r.json()["code"] == "provider_failed"
    net.hooks["consult"] = lambda p: json.dumps({"answer": "Belum cukup.", "insufficient": True,
                                                  "question": "Berapa calon pembeli yang sudah Anda uji?"})
    ok = live.post(base(a, pid) + "/consultation/messages", json={"message": "Kapan sebaiknya meluncur?"}, headers=a["h"])
    assert ok.status_code == 201 and ok.json()["reply"]["question"].startswith("Berapa")


def test_consultation_shares_the_chat_quota_and_releases_it_on_failure(live, net, db):
    a, pid = analysed(live)
    sql(db, "UPDATE entitlements SET chat_daily_limit=2 WHERE business_id=%s", a["bid"])
    url = base(a, pid) + "/consultation/messages"
    net.hooks["consult"] = lambda p: httpx.Response(500, json={})
    f = live.post(url, json={"message": "Kopi A?"}, headers=a["h"])
    assert f.status_code == 502 and "kuota tidak terpakai" in f.json()["message"]
    assert live.get(f"/businesses/{a['bid']}/chat-quota", headers=a["h"]).json()["used"] == 0
    del net.hooks["consult"]
    assert live.post(url, json={"message": "Kopi A?"}, headers=a["h"]).status_code == 201
    p0 = live.get(base(a, pid) + "/reactions", headers=a["h"]).json()["personas"][0]["persona_id"]
    assert live.post(base(a, pid) + f"/personas/{p0}/interview/messages", json={"message": "hai"}, headers=a["h"]).status_code == 201
    blocked = live.post(url, json={"message": "Kopi A?"}, headers=a["h"])
    assert blocked.status_code == 429 and blocked.json()["reset_at"] and blocked.json()["code"] == "chat_quota"


def test_histories_are_separate_per_version_and_empty_message_is_refused(live, net):
    a, pid = analysed(live)
    edit_v2(live, a, pid, description="Versi dua")
    assert start(live, a, pid, n=2).status_code == 202
    for n, text in ((1, "pertanyaan satu"), (2, "pertanyaan dua")):
        assert live.post(base(a, pid, n=n) + "/consultation/messages", json={"message": text}, headers=a["h"]).status_code == 201
    h1 = live.get(base(a, pid, n=1) + "/consultation", headers=a["h"]).json()
    h2 = live.get(base(a, pid, n=2) + "/consultation", headers=a["h"]).json()
    assert h1["conversation_id"] != h2["conversation_id"]
    assert [m["content"] for m in h1["messages"] if m["role"] == "owner"] == ["pertanyaan satu"]
    assert [m["content"] for m in h2["messages"] if m["role"] == "owner"] == ["pertanyaan dua"]
    assert live.post(base(a, pid) + "/consultation/messages", json={"message": "   "}, headers=a["h"]).status_code == 422


# ---- 5. comparison, decisions ----------------------------------------------------------------
def test_retest_comparison_matches_by_persona_id_and_marks_missing_sides(live, net):
    a, pid = analysed(live)
    edit_v2(live, a, pid, price="55000", description="Kopi susu botol, lebih besar")
    # v2: persona 0 changes (Tertarik -> Menolak), others unchanged; persona 2 (rejection) keeps its attitude AND reason
    def react(p):
        label = p["persona"]["profile"]["label"]
        att = "Menolak" if label == "Persona 0" else ["Tertarik", "Ragu", "Menolak"][int(label.split()[-1]) % 3]
        reason = "Terlalu mahal sekarang" if label == "Persona 0" else f"Alasan {label}"
        return json.dumps({"persona_id": p["persona"]["persona_id"], "attitude": att, "reason": reason, "evidence_ids": []})
    net.hooks["reaction"] = react
    assert start(live, a, pid, n=2).status_code == 202
    j = live.get(f"/businesses/{a['bid']}/products/{pid}/compare?from_version=1&to_version=2", headers=a["h"]).json()
    by = {x["profile"]["label"]: x for x in j["personas"]}
    p0, p2 = by["Persona 0"], by["Persona 2"]
    assert p0["changed"] and p0["attitude_changed"] and p0["old"]["attitude"] == "Tertarik" and p0["new"]["attitude"] == "Menolak"
    assert p0["old"]["reason"] == "Alasan Persona 0" and p0["new"]["reason"] == "Terlalu mahal sekarang"
    assert not p2["changed"] and p2["unchanged_rejection"] and p2["old"]["reason"] == p2["new"]["reason"]
    assert {d["field"] for d in j["profile_differences"]} == {"price", "description"}
    assert j["origins"]["lama"] == ["Simulasi AI"] and j["origins"]["baru"] == ["Simulasi AI"]
    assert len({x["persona_id"] for x in j["personas"]}) == 3
    # v3 without analysis: the missing side is marked
    edit = live.put(f"/businesses/{a['bid']}/products/{pid}", json={**COFFEE, "base_version": 2, "description": "v3"}, headers=a["h"])
    assert edit.status_code == 200
    j3 = live.get(f"/businesses/{a['bid']}/products/{pid}/compare?from_version=2&to_version=3", headers=a["h"]).json()
    assert all(x["missing"] == "baru" and not x["changed"] for x in j3["personas"])


def test_decision_is_recorded_without_touching_status_or_price(live, net):
    a, pid = analysed(live)
    out = rec(live, a, pid)
    before = (ready(live, a, pid)["status"], live.get(f"/businesses/{a['bid']}/products/{pid}", headers=a["h"]).json())
    d = live.post(base(a, pid) + "/decisions", json={"action": "Uji pasar 20 orang minggu depan", "rec_run_id": out["rec_run_id"]},
                  headers=a["h"])
    assert d.status_code == 201
    after = (ready(live, a, pid)["status"], live.get(f"/businesses/{a['bid']}/products/{pid}", headers=a["h"]).json())
    assert before == after and after[1]["latest_version"]["price"] == "50000.00"
    assert live.get(base(a, pid) + "/decisions", headers=a["h"]).json()["decisions"][0]["action"].startswith("Uji pasar")
    foreign = live.post(base(a, pid) + "/decisions", json={"action": "x", "rec_run_id": str(uuid.uuid4())}, headers=a["h"])
    assert foreign.status_code == 422


# ---- 6. demo workspace (fixture) ---------------------------------------------------------------
def test_demo_workspace_fixture_chain_and_data_demo_never_launches(db, tmp_path):
    app = create_app(db.app_url, [], tmp_path / "o", settings=Settings())
    with TestClient(app) as c:
        a = register(c)
        bid = demo_workspace(db, c, a)
        a2 = {**a, "bid": bid}
        pid = product(c, a2, {**PRODUCT, "name": "Pouch kabel lipat"}, bid)
        assert start(c, a2, pid, mode="fixture").status_code == 202
        out = rec(c, a2, pid)
        assert out["mode"] == "fixture" and out["status"] == "diterbitkan"
        assert out["recommendations"][-1]["claims"][0]["persona_count"]["attitude"] == "Menolak"
        criteria(c, a2, pid)
        t = real_test(c, a2, pid, origin="Data Aktual")
        assert t.status_code == 422  # demo business: always Data Demo
        assert real_test(c, a2, pid, origin="Data Demo").status_code == 201
        rec(c, a2, pid)
        r = ready(c, a2, pid)
        assert r["status"] == "Siap Uji Pasar Terbatas" and any("Data Demo" in x for x in r["reasons"])


def test_fixture_provider_refuses_other_products():
    from sidekick.providers import FixtureProvider, ProviderError
    from sidekick.review_roles import ReportingInput
    inp = ReportingInput(version={"name": "Teh botol"}, facts=[], calculations=[], readiness_ceiling="Revisi Dulu")
    with pytest.raises(ProviderError):
        FixtureProvider().report(inp)


def test_decision_idempotency_key_replays_and_mismatch_conflicts(live, net):
    a, pid = analysed(live)
    out = rec(live, a, pid)
    h = {**a["h"], "Idempotency-Key": "k-dec-1"}
    body = {"action": "Uji pasar 20 orang", "rec_run_id": out["rec_run_id"], "note": "ok"}
    first = live.post(base(a, pid) + "/decisions", json=body, headers=h)
    again = live.post(base(a, pid) + "/decisions", json=body, headers=h)
    assert first.status_code == 201 and again.status_code == 200
    assert again.json()["decision_id"] == first.json()["decision_id"]
    other = live.post(base(a, pid) + "/decisions", json={**body, "action": "Luncurkan"}, headers=h)
    assert other.status_code == 409 and other.json()["code"] == "idempotency_mismatch"
    assert len(live.get(base(a, pid) + "/decisions", headers=a["h"]).json()["decisions"]) == 1
    # no key: every call records a new decision (unchanged behaviour)
    live.post(base(a, pid) + "/decisions", json=body, headers=a["h"])
    live.post(base(a, pid) + "/decisions", json=body, headers=a["h"])
    assert len(live.get(base(a, pid) + "/decisions", headers=a["h"]).json()["decisions"]) == 3


def test_stale_running_chain_is_healed_on_get(live, net, db):
    a, pid = analysed(live)
    sql(db, "INSERT INTO recommendation_runs (business_id, product_id, version_id, mode, status, updated_at) "
            "SELECT business_id, product_id, id, 'live', 'berjalan', now() - interval '1 hour' FROM product_versions "
            "WHERE product_id=%s", pid)
    r = live.get(base(a, pid) + "/recommendation-run", headers=a["h"]).json()
    assert r["status"] == "gagal" and "berhenti" in r["hold_reason"]
    assert [x["status"] for x in live.get(base(a, pid) + "/recommendation-runs", headers=a["h"]).json()["runs"]] == ["gagal"]
