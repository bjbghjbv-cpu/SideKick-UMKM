"""T4a-fix: nine review findings. Each test was written before its fix (red first)."""
import json
import uuid

import httpx2 as httpx
import psycopg
import pytest
from fastapi.testclient import TestClient

from conftest import PRODUCT, register
from helpers_review import calc, good_draft
from sidekick import retrieval
from sidekick.app import create_app
from sidekick.config import Settings
from test_analysis import base, demo_workspace, product, sql, start
from test_review import (analysed, criteria, critic_says, live, net, ready, real_test,  # noqa: F401  (fixtures)
                         rec)



# ---- 1. criteria rule ------------------------------------------------------------------------
def test_f1_criteria_changed_after_the_review_needs_a_new_review_but_test_before_criteria_counts(live, net):
    a, pid = analysed(live)
    real_test(live, a, pid)          # test first
    criteria(live, a, pid)           # criteria after the test but before the review: allowed
    assert rec(live, a, pid)["status"] == "diterbitkan"
    assert ready(live, a, pid)["status"] == "Siap Diluncurkan"
    criteria(live, a, pid, minp=5)   # changed after the approving review
    r = ready(live, a, pid)
    assert r["status"] == "Siap Uji Pasar Terbatas" and any("Tinjauan" in m for m in r["missing"]), r
    assert any("kriteria" in x.lower() and "tinjauan" in x.lower() for x in r["reasons"]), r
    assert rec(live, a, pid)["status"] == "diterbitkan"  # a review after the change approves again
    assert ready(live, a, pid)["status"] == "Siap Diluncurkan"


# ---- 2. actions / assumptions ----------------------------------------------------------------
def test_f2_actions_and_assumptions_are_stored_forwarded_returned_and_published(live, net):
    a, pid = analysed(live)
    seen = {"critic": [], "revision": []}

    def rep(p):
        d = good_draft(p)
        d["actions"], d["assumptions"] = ["Uji 20 calon pembeli"], ["Harga tetap Rp50.000"]
        return json.dumps(d)

    def cri(p):
        seen["critic"].append(p["draft"])
        return json.dumps({"verdict": "Turunkan keyakinan" if p["attempt"] == 1 else "Terkonfirmasi", "reasons": ["x"]})

    def rev(p):
        seen["revision"].append(p["draft"])
        return net.default("reporting_revision", p)
    net.hooks.update(reporting=rep, critic=cri, reporting_revision=rev)
    out = rec(live, a, pid)
    assert out["status"] == "diterbitkan"
    assert all(d["actions"] == ["Uji 20 calon pembeli"] and d["assumptions"] == ["Harga tetap Rp50.000"]
               for d in seen["critic"] + seen["revision"]) and len(seen["critic"]) == 2
    for r in out["recommendations"]:  # draft, revision and published
        assert r["actions"] == ["Uji 20 calon pembeli"] and r["assumptions"] == ["Harga tetap Rp50.000"], r["stage"]


# ---- 3. confirmed-with-a-failed-finding ------------------------------------------------------
@pytest.mark.parametrize("extra,expect", [
    ({"findings": [{"claim_id": "k1", "ok": False, "issue": "Angka tidak cocok dengan sumber"}]},
     "Angka tidak cocok dengan sumber"),
    ({"corrected_claims": [{"claim_id": "k1", "text": "Koreksi: 1 dari 3 persona menolak."}]},
     "Koreksi: 1 dari 3 persona menolak."),
])
def test_f3_confirmed_with_a_failed_finding_or_correction_is_lowered_and_the_claim_is_marked(live, net, extra, expect):
    a, pid = analysed(live)
    critic_says(net, "Terkonfirmasi", **extra)
    out = rec(live, a, pid)
    assert out["reviews"][0]["model_verdict"] == "Terkonfirmasi" and out["reviews"][0]["verdict"] == "Turunkan keyakinan"
    assert out["status"] == "diterbitkan"
    pub = out["recommendations"][-1]
    assert pub["model_status"] == "Siap Uji Pasar Terbatas"
    k1 = pub["claims"][0]
    assert k1["lowered"] is True and k1["correction"] == expect and k1["reason"]
    assert k1["original_text"] == out["recommendations"][0]["claims"][0]["text"]  # the original stays beside it


# ---- 4. launch draft must cite ---------------------------------------------------------------
def test_f4_launch_status_must_cite_the_qualifying_test_and_the_criteria(live, net):
    a, pid = analysed(live)
    criteria(live, a, pid)
    real_test(live, a, pid)
    net.hooks["reporting"] = lambda p: json.dumps(good_draft(p, cite=False))
    critic_says(net, "Terkonfirmasi")
    out = rec(live, a, pid)
    r1 = out["reviews"][0]
    assert any(c["check"] == "citasi_peluncuran" and not c["ok"] for c in r1["deterministic"]), r1["deterministic"]
    assert r1["model_verdict"] == "Terkonfirmasi" and r1["verdict"] == "Turunkan keyakinan"
    net.hooks["reporting"] = lambda p: json.dumps(good_draft(p))
    out2 = rec(live, a, pid)
    assert not any(not c["ok"] for c in out2["reviews"][0]["deterministic"]), out2["reviews"][0]["deterministic"]
    assert out2["recommendations"][-1]["model_status"] == "Siap Diluncurkan"


# ---- 5. stale citable items ------------------------------------------------------------------
def test_f5_only_the_latest_calculation_and_current_criteria_are_retrieved_or_cited(live, net, db):
    a, pid = analysed(live)
    seen = []
    net.hooks["reporting"] = lambda p: (seen.append(p), json.dumps(good_draft(p)))[1]
    c1 = criteria(live, a, pid, minp=10)["criteria_id"]
    real_test(live, a, pid, participants=20, interested=12)
    rec(live, a, pid)
    old_calc = calc(seen[0], "uji_nyata")["id"]
    assert live.post(base(a, pid) + "/consultation/messages", json={"message": "Kriteria pemilik uji nyata?"},
                     headers=a["h"]).status_code == 201  # chunks of the first criteria/calculation now exist
    c2 = criteria(live, a, pid, minp=5)["criteria_id"]
    real_test(live, a, pid, participants=30, interested=20)
    rec(live, a, pid)
    new_calc = calc(seen[-1], "uji_nyata")["id"]
    assert new_calc != old_calc and c2 != c1
    # facts/calculations handed to the roles carry only the newest
    assert all(f["id"] not in (old_calc, c1) for f in seen[-1]["facts"] + seen[-1]["calculations"])
    # still openable, marked superseded
    for t, i in (("hitungan", old_calc), ("kriteria", c1)):
        op = live.get(f"/businesses/{a['bid']}/refs/{t}/{i}", headers=a["h"])
        assert op.status_code == 200 and op.json()["superseded"] is True, t
    op = live.get(f"/businesses/{a['bid']}/refs/hitungan/{new_calc}", headers=a["h"]).json()
    assert not op.get("superseded")
    # retrieval never returns the old ones
    with psycopg.connect(db.admin_url) as c:
        c.row_factory = psycopg.rows.dict_row
        v = c.execute("SELECT * FROM product_versions WHERE product_id=%s", (pid,)).fetchone()
        retrieval.sync(c, v)
        c.commit()
        ids = {h["ref_id"] for h in retrieval.search(c, v, "Kriteria pemilik uji nyata peserta", k=100)}
    assert new_calc in ids and c2 in ids and not ({old_calc, c1} & ids)
    # a new claim may not cite them
    for t, i in (("hitungan", old_calc), ("kriteria", c1)):
        net.hooks["reporting"] = lambda p, t=t, i=i: json.dumps({"summary": "s", "status": "Revisi Dulu", "claims": [{
            "claim_id": "k1", "text": "x", "refs": [{"type": t, "id": i}]}]})
        out = rec(live, a, pid)
        assert out["status"] == "ditahan" and "digantikan" in out["hold_reason"], t
    # DB backstop: the API role cannot attach the old criteria to a recommendation either
    uid = a["json"]["user"]["user_id"]
    with psycopg.connect(db.app_url) as c:
        c.execute("SELECT set_config('app.user_id', %s, true)", (uid,))
        ver = c.execute("SELECT id FROM product_versions WHERE product_id=%s", (pid,)).fetchone()[0]
        run = c.execute("INSERT INTO recommendation_runs (business_id, product_id, version_id, mode, status) "
                        "VALUES (%s,%s,%s,'live','gagal') RETURNING id", (a["bid"], pid, ver)).fetchone()[0]
        rid = c.execute("INSERT INTO recommendations (business_id, product_id, version_id, rec_run_id, seq, stage, "
                        "summary, claims) VALUES (%s,%s,%s,%s,1,'draf','s','[]') RETURNING id",
                        (a["bid"], pid, ver, run)).fetchone()[0]
        for t, i in (("kriteria", c1), ("hitungan", old_calc)):
            c.execute("SAVEPOINT s")
            with pytest.raises(psycopg.errors.RaiseException):
                c.execute("INSERT INTO recommendation_refs (business_id, product_id, version_id, recommendation_id, "
                          "claim_id, ref_type, ref_id) VALUES (%s,%s,%s,%s,'k1',%s,%s)", (a["bid"], pid, ver, rid, t, i))
            c.execute("ROLLBACK TO s")


# ---- 6. consultation quotes / fixture origin -------------------------------------------------
def test_f6_consultation_shows_the_original_text_never_the_models_quote_and_failure_costs_no_quota(live, net):
    # S1: the model only names ids; a made-up quote is replaced by the original text (it no longer fails the answer)
    a, pid = analysed(live)
    url = base(a, pid) + "/consultation/messages"
    net.hooks["consult"] = lambda p: json.dumps({"answer": "Jawaban.", "refs": [
        {"type": p["evidence"][0]["type"], "id": p["evidence"][0]["id"], "quote": "kutipan karangan"}]})
    ok = live.post(url, json={"message": "Kopi A harganya wajar?"}, headers=a["h"])
    assert ok.status_code == 201, ok.text
    ref = ok.json()["reply"]["refs"][0]
    assert "karangan" not in ref["text"] and ref["quote"] == ref["text"][:400]
    net.hooks["consult"] = lambda p: httpx.Response(500, json={})
    bad = live.post(url, json={"message": "Kopi A harganya wajar?"}, headers=a["h"])
    assert bad.status_code == 502 and "kuota tidak terpakai" in bad.json()["message"]
    assert live.get(f"/businesses/{a['bid']}/chat-quota", headers=a["h"]).json()["used"] == 1   # only the success counted


def test_f6_fixture_consultation_reply_is_stored_as_data_demo(db, tmp_path):
    app = create_app(db.app_url, [], tmp_path / "o", settings=Settings())
    with TestClient(app) as c:
        a = register(c)
        bid = demo_workspace(db, c, a)
        a2 = {**a, "bid": bid}
        pid = product(c, a2, {**PRODUCT, "name": "Pouch kabel lipat"}, bid)
        assert start(c, a2, pid, mode="fixture").status_code == 202
        r = c.post(base(a2, pid) + "/consultation/messages", json={"message": "Persona mana yang menolak?"}, headers=a2["h"])
        assert r.status_code == 201, r.text
        assert r.json()["reply"]["origin"] == "Data Demo"
        msgs = c.get(base(a2, pid) + "/consultation", headers=a2["h"]).json()["messages"]
        assert [m["origin"] for m in msgs if m["role"] == "konsultan"] == ["Data Demo"]
        assert sql(db, "SELECT origin FROM messages WHERE id=%s", r.json()["reply"]["message_id"]) == [("Data Demo",)]


# ---- 7. latest published chain ---------------------------------------------------------------
def test_f7_latest_published_chain_is_returned_separately(live, net):
    a, pid = analysed(live)
    url = base(a, pid) + "/recommendation-run"
    assert rec(live, a, pid)["status"] == "diterbitkan"
    first = live.get(url, headers=a["h"]).json()
    assert first["latest_published"]["rec_run_id"] == first["rec_run_id"]
    net.hooks["critic"] = lambda p: httpx.Response(500, json={"error": "x"})
    held = rec(live, a, pid)
    assert held["status"] == "ditahan"
    g = live.get(url, headers=a["h"]).json()
    assert g["rec_run_id"] == held["rec_run_id"] and g["status"] == "ditahan"
    assert g["latest_published"]["rec_run_id"] == first["rec_run_id"] and g["latest_published"]["published"]
    assert g["latest_published"]["recommendations"][-1]["stage"] == "diterbitkan"


def test_f7_no_published_chain_means_null(live, net):
    a, pid = analysed(live)
    net.hooks["critic"] = lambda p: httpx.Response(500, json={"error": "x"})
    rec(live, a, pid)
    assert live.get(base(a, pid) + "/recommendation-run", headers=a["h"]).json()["latest_published"] is None


# ---- 8. uji_nyata calculation ----------------------------------------------------------------
def test_f8_uji_nyata_calculation_counts_only_data_aktual_in_an_ordinary_business(live, net, db):
    a, pid = analysed(live)
    q = ("SELECT kind, origin, result FROM calculations WHERE business_id=%s AND kind='uji_nyata' ORDER BY created_at")
    criteria(live, a, pid)
    assert real_test(live, a, pid, origin="Simulasi AI").status_code == 201
    rec(live, a, pid)
    assert sql(db, q, a["bid"]) == []  # no Data Aktual test: nothing stored, nothing labelled Data Aktual
    ta = real_test(live, a, pid, participants=20, interested=15).json()["test_id"]
    rec(live, a, pid)
    rows = sql(db, q, a["bid"])
    assert len(rows) == 1 and rows[0][1] == "Data Aktual"
    assert [u["id"] for u in rows[0][2]["uji"]] == [ta] and all(u["asal"] == "Data Aktual" for u in rows[0][2]["uji"])


# ---- 9. interview messages of a superseded run -----------------------------------------------
def test_f9_interview_message_of_a_superseded_run_is_not_citable_but_still_readable(live, net, db):
    a, pid = analysed(live)
    p0 = live.get(base(a, pid) + "/reactions", headers=a["h"]).json()["personas"][0]["persona_id"]
    mid = live.post(base(a, pid) + f"/personas/{p0}/interview/messages", json={"message": "hai"},
                    headers=a["h"]).json()["reply"]["message_id"]
    assert not live.get(f"/businesses/{a['bid']}/refs/pesan/{mid}", headers=a["h"]).json().get("superseded")
    sql(db, "UPDATE analysis_runs SET is_current=false WHERE product_id=%s", pid)
    sql(db, "INSERT INTO analysis_runs (business_id, product_id, version_id, phase, cache_key, status, mode, total_steps) "
            "SELECT business_id, product_id, version_id, phase, 'baru', 'selesai', 'live', total_steps FROM analysis_runs "
            "WHERE product_id=%s LIMIT 1", pid)
    op = live.get(f"/businesses/{a['bid']}/refs/pesan/{mid}", headers=a["h"]).json()
    assert op["superseded"] is True and op["text"]  # readable, marked
    net.hooks["reporting"] = lambda p: json.dumps({"summary": "s", "status": "Revisi Dulu", "claims": [{
        "claim_id": "k1", "text": "x", "refs": [{"type": "pesan", "id": mid}]}]})
    out = rec(live, a, pid)
    assert out["status"] == "ditahan" and "digantikan" in out["hold_reason"]
    with psycopg.connect(db.admin_url) as c:
        c.row_factory = psycopg.rows.dict_row
        v = c.execute("SELECT * FROM product_versions WHERE product_id=%s", (pid,)).fetchone()
        retrieval.sync(c, v)
        assert mid not in {h["ref_id"] for h in retrieval.search(c, v, "hai persona", k=100)}


# ---- 10. hypotheses of a superseded run follow the superseded rule ----------------------------
def test_hypothesis_made_only_from_superseded_run_messages_is_superseded_and_not_retrieved(live, net, db):
    a, pid = analysed(live)
    p0 = live.get(base(a, pid) + "/reactions", headers=a["h"]).json()["personas"][0]["persona_id"]
    mid = live.post(base(a, pid) + f"/personas/{p0}/interview/messages", json={"message": "hai"},
                    headers=a["h"]).json()["reply"]["message_id"]
    hid = live.post(base(a, pid) + "/hypotheses", json={"statement": "Harga terlalu tinggi", "message_ids": [mid]},
                    headers=a["h"]).json()["hypothesis_id"]
    assert not live.get(f"/businesses/{a['bid']}/refs/hipotesis/{hid}", headers=a["h"]).json().get("superseded")
    sql(db, "UPDATE analysis_runs SET is_current=false WHERE product_id=%s", pid)
    sql(db, "INSERT INTO analysis_runs (business_id, product_id, version_id, phase, cache_key, status, mode, total_steps) "
            "SELECT business_id, product_id, version_id, phase, 'baru', 'selesai', 'live', total_steps FROM analysis_runs "
            "WHERE product_id=%s LIMIT 1", pid)
    op = live.get(f"/businesses/{a['bid']}/refs/hipotesis/{hid}", headers=a["h"]).json()
    assert op["superseded"] is True and op["text"]
    with psycopg.connect(db.admin_url) as c:
        c.row_factory = psycopg.rows.dict_row
        v = c.execute("SELECT * FROM product_versions WHERE product_id=%s", (pid,)).fetchone()
        retrieval.sync(c, v)
        assert hid not in {h["ref_id"] for h in retrieval.search(c, v, "harga terlalu tinggi", k=100)}
