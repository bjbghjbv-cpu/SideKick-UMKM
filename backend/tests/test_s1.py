"""S1: (1) consultation answers whose quotes/numbers the model paraphrased, (2) a recommendation held for
"version_id: Extra inputs are not permitted". Model answers are controlled (MockTransport) and imitate
the faulty DeepSeek output; no network, keys or paid calls. Written red first."""
import json
import logging

import httpx2 as httpx
import pytest

from helpers_review import good_draft
from test_analysis import base, sql
from test_review import analysed, edit_v2, live, net, rec  # noqa: F401  (fixtures)

Q = "Halo, menurut Anda apa yang harus diubah agar ini bisa laku?"


def ids(db, pid, table, col="id"):
    return [str(r[0]) for r in sql(db, f"SELECT {col} FROM {table} WHERE product_id=%s ORDER BY created_at" if table != "evidence"
                                   else "SELECT id FROM evidence WHERE product_id=%s", pid)]


def consult(live, a, pid, msg=Q, key=None, n=1):
    h = {**a["h"], **({"Idempotency-Key": key} if key else {})}
    return live.post(base(a, pid, n=n) + "/consultation/messages", json={"message": msg}, headers=h)


def owner_msgs(db, pid):
    return sql(db, "SELECT count(*) FROM messages m JOIN conversations c ON c.id=m.conversation_id WHERE c.product_id=%s "
                   "AND c.mode='konsultasi' AND m.role='owner'", pid)[0][0]


def paraphrasing(p, extra_refs=()):
    ev = [e for e in p["evidence"] if e["type"] == "pesaing"][0]
    return json.dumps({
        "answer": "Harga Rp40.000 terlalu tinggi. Rekap: Menolak: 3, Ragu: 0, Tertarik: 0; jumlah_pembanding: 0.",
        "refs": [{"type": ev["type"], "id": ev["id"], "quote": "harga sekitar Rp40.000 saja (parafrase)"}, *extra_refs],
    })


# ---- problem 1: consultation -----------------------------------------------------------------
def test_s1_paraphrased_quote_and_wrong_numbers_still_answer_with_original_text_and_backend_numbers(live, net, db):
    a, pid = analysed(live)
    sql(db, "UPDATE entitlements SET chat_daily_limit=5 WHERE business_id=%s", a["bid"])
    net.hooks["consult"] = paraphrasing
    r = consult(live, a, pid)
    assert r.status_code == 201, r.text
    j = r.json()
    ref = j["reply"]["refs"][0]
    opened = live.get(f"/businesses/{a['bid']}/refs/{ref['type']}/{ref['id']}", headers=a["h"]).json()
    assert ref["text"] == opened["text"] and "parafrase" not in ref["text"]   # the original text replaces the model's quote
    f = {x["key"]: x for x in j["reply"]["facts"]}
    assert f["persona"]["value"] == "Menolak: 1, Ragu: 1, Tertarik: 1" and f["persona"]["origin"] == "Simulasi AI"
    assert f["harga"]["value"].startswith("Rp50.000")
    assert j["reply"]["corrections"], "the model's contradicting numbers must be flagged, not block the answer"
    c = j["reply"]["content"]   # the wrong numbers are replaced in place by the backend's, never shown as facts
    assert "Menolak: 3" not in c and "Menolak: 1" in c and "Rekap" in c and "jumlah_pembanding: 0" not in c
    assert "Catatan sistem" not in c and c.count("Angka disesuaikan dengan data sistem") == 1
    assert "Menolak: 3" in sql(db, "SELECT meta::text FROM messages WHERE id=%s", j["reply"]["message_id"])[0][0]  # audit copy
    assert owner_msgs(db, pid) == 1 and j["quota"]["used"] == 1


def test_s1_idempotency_key_replays_without_a_second_model_call_message_or_quota(live, net, db):
    a, pid = analysed(live)
    sql(db, "UPDATE entitlements SET chat_daily_limit=5 WHERE business_id=%s", a["bid"])
    r1 = consult(live, a, pid, key="k-1")
    r2 = consult(live, a, pid, key="k-1")
    assert r1.status_code == 201 and r2.status_code == 200, r2.text
    assert r2.json()["reply"]["message_id"] == r1.json()["reply"]["message_id"]
    assert net.calls["consult"] == 1 and owner_msgs(db, pid) == 1 and r2.json()["quota"]["used"] == 1
    assert consult(live, a, pid, msg="pertanyaan lain", key="k-1").status_code == 409


def test_s1_refs_of_another_business_or_missing_are_dropped_and_the_supported_rest_stays(live, net, db):
    a, pid = analysed(live)
    b, bpid = analysed(live)
    foreign = {"type": "pesaing", "id": ids(db, bpid, "evidence")[0]}
    ghost = {"type": "reaksi", "id": "00000000-0000-4000-8000-000000000001"}
    net.hooks["consult"] = lambda p: paraphrasing(p, (foreign, ghost))
    r = consult(live, a, pid)
    assert r.status_code == 201, r.text
    rep = r.json()["reply"]
    assert len(rep["refs"]) == 1 and rep["dropped_refs"] == 2 and not rep["insufficient"]
    assert all(x["id"] not in (foreign["id"], ghost["id"]) for x in rep["refs"])


def test_s1_a_stale_ref_of_an_older_version_is_dropped(live, net, db):
    a, pid = analysed(live)
    old = ids(db, pid, "evidence")[0]
    edit_v2(live, a, pid, description="Versi dua")
    from test_analysis import start
    assert start(live, a, pid, n=2).status_code == 202
    net.hooks["consult"] = lambda p: json.dumps({"answer": "Lihat pesaing.", "refs": [{"type": "pesaing", "id": old}]})
    r = consult(live, a, pid, n=2)
    assert r.status_code == 201 and r.json()["reply"]["insufficient"] and r.json()["reply"]["refs"] == []


def test_s1_every_claim_unsupported_answers_which_data_is_needed_not_502(live, net, db):
    a, pid = analysed(live)
    net.hooks["consult"] = lambda p: json.dumps({"answer": "Harga Rp40.000 terlalu mahal.",
                                                 "refs": [{"type": "reaksi", "id": "00000000-0000-4000-8000-000000000002"}]})
    r = consult(live, a, pid)
    assert r.status_code == 201, r.text
    rep = r.json()["reply"]
    assert rep["insufficient"] and rep["question"] and rep["refs"] == []
    assert "Rp40.000" not in rep["content"]            # the unsupported claim is not shown as an answer
    assert owner_msgs(db, pid) == 1


def test_s1_zero_competitors_says_market_price_cannot_be_compared(live, net, db):
    net.offers = []   # research finds nothing verifiable
    a, pid = analysed(live)
    r = consult(live, a, pid)
    assert r.status_code == 201, r.text
    f = {x["key"]: x for x in r.json()["reply"]["facts"]}
    assert f["pembanding"]["value"].startswith("0") and "belum dapat dibandingkan" in f["pembanding"]["value"]
    seen = net.seen["consult"][-1]
    assert any(x["key"] == "pembanding" for x in seen["backend_facts"])  # the model is told the same numbers


def test_s1_total_failure_returns_quota_stores_no_message_and_logs_no_message_text(live, net, db, caplog):
    a, pid = analysed(live)
    sql(db, "UPDATE entitlements SET chat_daily_limit=5 WHERE business_id=%s", a["bid"])
    net.hooks["consult"] = lambda p: httpx.Response(500, json={})
    with caplog.at_level(logging.INFO):
        r = consult(live, a, pid, msg="RAHASIA-PERTANYAAN-123")
    assert r.status_code == 502 and "kuota tidak terpakai" in r.json()["message"]
    assert live.get(f"/businesses/{a['bid']}/chat-quota", headers=a["h"]).json()["used"] == 0
    assert owner_msgs(db, pid) == 0 and "RAHASIA-PERTANYAAN-123" not in caplog.text


def test_s1_per_item_vs_per_day_budget_comparison_is_flagged(live, net, db):
    a, pid = analysed(live)
    net.hooks["consult"] = lambda p: json.dumps({
        "answer": "Harga per pcs lebih mahal daripada anggaran per hari persona.",
        "refs": [{"type": e["type"], "id": e["id"]} for e in p["evidence"][:1]]})
    r = consult(live, a, pid)
    assert r.status_code == 201 and any(c["kind"] == "perbandingan_tidak_sah" for c in r.json()["reply"]["corrections"])


def test_s1_competitor_ref_text_is_friendly_not_a_pipe_string(live, net, db):
    a, pid = analysed(live)
    net.hooks["consult"] = paraphrasing
    ref = consult(live, a, pid).json()["reply"]["refs"][0]
    assert " | " not in ref["text"] and "http" not in ref["text"] and "harga Rp" in ref["text"] and "IDR" not in ref["text"]


# ---- problem 2: recommendation ----------------------------------------------------------------
def _crit(p, verdict="Terkonfirmasi", **kw):
    return {"verdict": verdict, "reasons": ["uji"], "findings": [{"claim_id": c["claim_id"], "ok": True} for c in p["draft"]["claims"]], **kw}


def _revision_echoing(net, **extra):
    def rev(p):
        d = net.default("reporting_revision", p)
        return json.dumps({**json.loads(d), **extra})
    return rev


def test_s1_revision_echoing_version_id_is_published_and_the_id_is_ignored(live, net, db):
    a, pid = analysed(live)
    other = "11111111-1111-4111-8111-111111111111"
    net.hooks["critic"] = lambda p: json.dumps(_crit(p, "Turunkan keyakinan" if p["attempt"] == 1 else "Terkonfirmasi"))
    net.hooks["reporting_revision"] = lambda p: _revision_echoing(net, version_id=other, version_no=7, product_id=other)(p)
    out = rec(live, a, pid)
    assert out["status"] == "diterbitkan", out["hold_reason"]
    assert out["version_id"] == sql(db, "SELECT id FROM product_versions WHERE product_id=%s", pid)[0][0].__str__()
    assert sql(db, "SELECT count(*) FROM recommendations WHERE version_id=%s", other)[0][0] == 0


def test_s1_draft_and_critic_echoing_identity_fields_do_not_hold_the_run(live, net):
    a, pid = analysed(live)
    net.hooks["reporting"] = lambda p: json.dumps({**json.loads(json.dumps(good_draft(p))), "version_id": p["version"]["version_id"]})
    net.hooks["critic"] = lambda p: json.dumps({**_crit(p), "version_id": p["version"]["version_id"], "product_id": "x"})
    assert rec(live, a, pid)["status"] == "diterbitkan"


def test_s1_other_foreign_fields_are_still_refused_and_the_last_valid_result_stays_the_latest(live, net):
    a, pid = analysed(live)
    first = rec(live, a, pid)
    assert first["status"] == "diterbitkan"
    net.hooks["critic"] = lambda p: json.dumps(_crit(p, "Turunkan keyakinan"))
    net.hooks["reporting_revision"] = _revision_echoing(net, harga_baru=1, version_id="x")
    bad = rec(live, a, pid)
    assert bad["status"] == "ditahan" and "harga_baru" in bad["hold_reason"] and "version_id" not in bad["hold_reason"]
    assert not bad["published"]
    latest = live.get(base(a, pid) + "/recommendation-run", headers=a["h"]).json()
    assert latest["status"] == "ditahan" and latest["latest_published"]["rec_run_id"] == first["rec_run_id"]
    assert latest["latest_published"]["finished_at"]


def test_s1_double_click_with_the_same_key_is_one_chain(live, net, db):
    a, pid = analysed(live)
    r1 = rec(live, a, pid, key="rk-1")
    r2 = rec(live, a, pid, key="rk-1")
    assert r1["rec_run_id"] == r2["rec_run_id"]
    assert sql(db, "SELECT count(*) FROM recommendation_runs WHERE product_id=%s", pid)[0][0] == 1


def test_s1_content_edited_midway_is_not_published_for_the_new_content(live, net, db):
    a, pid = analysed(live)

    def critic(p):
        r = live.patch(base(a, pid), json={"price": "61000"}, headers=a["h"])   # the owner edits while the chain runs
        assert r.status_code == 200, r.text
        return json.dumps(_crit(p))
    net.hooks["critic"] = critic
    out = rec(live, a, pid)
    assert out["status"] != "diterbitkan" and not out["published"]
    assert sql(db, "SELECT count(*) FROM recommendations WHERE version_id=(SELECT id FROM product_versions WHERE product_id=%s) AND stage='diterbitkan'", pid)[0][0] == 0


def test_s1_content_changed_under_the_chain_without_the_api_is_held_at_publish(live, net, db):
    a, pid = analysed(live)

    def critic(p):   # a direct change that bypasses PATCH (which would stop the run): the publish-time hash check catches it
        sql(db, "UPDATE product_versions SET price=61000, content_rev=content_rev+1 WHERE product_id=%s", pid)
        sql(db, "UPDATE product_versions SET content_hash=version_content_hash(id) WHERE product_id=%s", pid)
        return json.dumps(_crit(p))
    net.hooks["critic"] = critic
    out = rec(live, a, pid)
    assert out["status"] == "ditahan" and not out["published"] and "Isi versi diubah" in out["hold_reason"]
