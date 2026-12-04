"""T5a corrections (seven findings). Each test was written red first; see docs/CHECKPOINT.md for the red/green log."""
import json
import threading
import time
from decimal import Decimal

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from conftest import register
from helpers_ai import SETTINGS
from helpers_review import calc, good_draft
from sidekick import ingest, personal
from sidekick.app import create_app
from sidekick import postrelease_api
from test_analysis import product, sql
from test_postrelease import (SUP, add_hyp, analyze, day, imp, live, manual, net, pb, seed_nine, tag_by_keywords,  # noqa: F401
                              themes, tx_file)
from test_review import critic_says, rec  # noqa: F401


def _draft_from_reviews(p):
    """A Reporting draft for a product WITHOUT persona analysis: it cites the tema calculation and a review."""
    tm = calc(p, "tema")
    rv = next(f for f in p["facts"] if f["type"] == "ulasan" and "Segel kemasan bocor" in f["text"])
    return {"summary": "Ringkasan dari ulasan nyata.", "status": "Revisi Dulu",
            "claims": [{"claim_id": "k1", "kind": "umum", "period": tm["result"]["period"],
                        "text": "Segel bocor sering dilaporkan pelanggan.",
                        "refs": [{"type": "hitungan", "id": tm["id"]}, {"type": "ulasan", "id": rv["id"], "quote": "Segel kemasan bocor"}]}],
            "actions": ["Perbaiki segel."], "assumptions": []}


# ---- 1. sold product, actual evidence, no persona run ----------------------------------------------
def test_1_sold_product_with_reviews_gets_a_critic_checked_recommendation_without_persona_analysis(live, net, db):
    a = register(live)
    pid = product(live, a, SUP)
    seed_nine(live, a, pid)
    net.hooks["feedback"] = lambda p: tag_by_keywords(p)
    assert analyze(live, a, pid).status_code == 200
    seen = {}
    net.hooks["reporting"] = lambda p: (seen.update(calcs=[c["kind"] for c in p["calculations"]]) or json.dumps(_draft_from_reviews(p)))
    out = rec(live, a, pid)
    assert out["status"] == "diterbitkan", out
    assert sql(db, "SELECT count(*) FROM analysis_runs WHERE product_id=%s", pid)[0][0] == 0   # no persona run exists
    assert "tema" in seen["calcs"] and "persona_ringkasan" not in seen["calcs"]
    ready = live.get(f"{pb(a, pid)}/versions/1/readiness", headers=a["h"]).json()
    assert ready["status"] == "Revisi Dulu"                                                  # readiness rules unchanged
    assert net.calls["critic"] == 1


def test_1_a_prerelease_product_or_one_without_any_evidence_still_needs_the_analysis(live, net):
    a = register(live)
    sold = product(live, a, SUP)                                   # sold, but nothing stored yet
    r = live.post(f"{pb(a, sold)}/versions/1/recommendations", json={}, headers=a["h"])
    assert r.status_code == 409 and r.json()["code"] == "analysis_required"
    b = register(live)
    from test_analysis import COFFEE
    pre = product(live, b, COFFEE)                                 # prerelease with a review: persona run still required
    manual(live, b, pre, [{"id_ulasan": "A", "tanggal": day(1), "ulasan": "Segel bocor"}])
    r = live.post(f"{pb(b, pre)}/versions/1/recommendations", json={}, headers=b["h"])
    assert r.status_code == 409 and r.json()["code"] == "analysis_required"


def test_1_sold_product_with_sales_only_and_personal_mode(live, net, db):
    a = register(live)
    pid = product(live, a, SUP)
    imp(live, a, pid, tx_file([[f"S{i}", day(i), "", "20", "kemasan", "32000"] for i in range(1, 6)]))
    with psycopg.connect(db.admin_url, row_factory=dict_row) as c:
        vid = str(c.execute("SELECT id FROM product_versions WHERE product_id=%s", (pid,)).fetchone()["id"])
        inp = personal.export_input(c, vid, "reporting")           # personal mode: no persona run needed either
        assert inp["role"] == "reporting"
        c.commit()
    assert sql(db, "SELECT mode FROM recommendation_runs WHERE product_id=%s", pid)[0][0] == "personal"


# ---- 2. provider call outside the transaction -----------------------------------------------------
def test_2_feedback_provider_call_does_not_hold_the_product_lock_or_double_analyse(live, net, db):
    a = register(live)
    pid = product(live, a, SUP)
    seed_nine(live, a, pid)
    nested = {"first": True, "finished": None, "status": None}

    def hook(p):
        if nested["first"]:
            nested["first"] = False

            def inner():
                nested["status"] = analyze(live, a, pid).status_code
            t = threading.Thread(target=inner)
            t.start()
            t.join(8)
            nested["finished"] = not t.is_alive()
        return tag_by_keywords(p)
    net.hooks["feedback"] = hook
    r = analyze(live, a, pid)
    assert nested["finished"] is True, "the second analysis was blocked by the first one's lock during the model call"
    assert r.status_code == 200 and nested["status"] == 200
    # the reviews the nested analysis already covered are skipped: one analysis item per review
    assert sql(db, "SELECT count(*), count(DISTINCT review_id) FROM review_analysis_items i JOIN review_analyses a "
                   "ON a.id=i.analysis_id WHERE a.product_id=%s", pid)[0] == (9, 9)


def test_2_an_unexpected_exception_is_recorded_as_a_failure(db, tmp_path):
    class Boom:
        mode, provider, model = "live", "boom", "m"

        def feedback(self, inp):
            raise RuntimeError("tak terduga")
    app = create_app(db.app_url, [], tmp_path / "o", settings=SETTINGS, provider_overrides={"live": lambda: Boom()})
    with TestClient(app) as c:
        a = register(c)
        pid = product(c, a, SUP)
        seed_nine(c, a, pid)
        r = analyze(c, a, pid)
        assert r.status_code == 502 and r.json()["code"] == "provider_failed", r.text
        row = sql(db, "SELECT status, failure_reason FROM review_analyses WHERE product_id=%s", pid)
        assert row and row[0][0] == "gagal"
        assert sql(db, "SELECT count(*) FROM customer_reviews WHERE product_id=%s", pid)[0][0] == 9  # reviews stay visible


# ---- 3. hypothesis evidence aggregates over batches ---------------------------------------------
def test_3_hypothesis_matches_aggregate_every_batch(live, net, db):
    a = register(live)
    pid = product(live, a, SUP)
    from test_analysis import start
    assert start(live, a, pid).status_code == 202
    add_hyp(db, pid, "Segel kemasan sering bocor")
    manual(live, a, pid, [{"id_ulasan": f"B{i:02d}", "tanggal": day(5), "ulasan": f"Segel bocor ke-{i}"} for i in range(45)])

    def hook(p):
        ids = [r["review_id"] for r in p["reviews"]]
        return tag_by_keywords(p, hyps=lambda _: [{"hypothesis_id": p["hypotheses"][0]["hypothesis_id"], "verdict": "Didukung",
                                                   "supporting": ids, "contradicting": []}])
    net.hooks["feedback"] = hook
    assert analyze(live, a, pid).status_code == 200      # batch of 40
    assert analyze(live, a, pid).status_code == 200      # the remaining 5
    h = themes(live, a, pid)["hypotheses"][0]
    assert h["verdict"] == "Didukung" and len(h["supporting"]) == 45, len(h["supporting"])


# ---- 4. stale tema ------------------------------------------------------------------------------
def test_4_tema_is_refreshed_at_chain_start_and_states_unanalysed_reviews(live, net, db):
    a = register(live)
    pid = product(live, a, SUP)
    seed_nine(live, a, pid)
    net.hooks["feedback"] = lambda p: tag_by_keywords(p)
    analyze(live, a, pid)
    manual(live, a, pid, [{"id_ulasan": "N1", "tanggal": day(1), "ulasan": "Segel bocor lagi"}])   # newer data, not analysed
    rev = sql(db, "SELECT count(*) FROM customer_reviews WHERE product_id=%s", pid)[0][0]   # themes follow reviews only
    seen = {}

    def draft(p):
        tm = calc(p, "tema")
        seen["rev"], seen["unanalysed"] = tm["result"]["data_revision"], tm["result"]["unanalysed_in_period"]
        return json.dumps(_draft_from_reviews(p))
    net.hooks["reporting"] = draft
    out = rec(live, a, pid)
    assert out["status"] == "diterbitkan"
    assert seen["rev"] == rev and seen["unanalysed"] == 1       # refreshed: the current revision, with the open count


def test_4_a_tema_that_went_stale_during_the_chain_fails_the_deterministic_check(live, net, db):
    a = register(live)
    pid = product(live, a, SUP)
    seed_nine(live, a, pid)
    net.hooks["feedback"] = lambda p: tag_by_keywords(p)
    analyze(live, a, pid)

    def draft(p):
        d = _draft_from_reviews(p)
        manual(live, a, pid, [{"id_ulasan": "L1", "tanggal": day(1), "ulasan": "Segel bocor, terlambat kirim"}])  # data moves on
        return json.dumps(d)
    net.hooks["reporting"] = draft
    critic_says(net, "Terkonfirmasi")
    out = rec(live, a, pid)
    r1 = out["reviews"][0]
    bad = [c for c in r1["deterministic"] if not c["ok"]]
    assert [c["check"] for c in bad] == ["tema_usang"], r1["deterministic"]
    assert "1 ulasan belum dianalisis" in bad[0]["detail"]
    assert r1["verdict"] == "Turunkan keyakinan" and r1["model_verdict"] == "Terkonfirmasi"


# ---- 5. numbers ---------------------------------------------------------------------------------
def test_5_parse_number_leading_zero_and_ambiguous_comma():
    assert ingest.parse_number("0.125") == Decimal("0.125")
    assert ingest.parse_number("0,125") == Decimal("0.125")
    for ok, want in (("1.234", "1234"), ("12,5", "12.5"), ("1.234,5", "1234.5"), ("1,234.5", "1234.5"), ("1,234,567", "1234567")):
        assert ingest.parse_number(ok) == Decimal(want), ok
    for amb in ("32,000", "1,500", "Rp 12,345"):
        with pytest.raises(ValueError, match="ambigu"):
            ingest.parse_number(amb)


def test_5_preview_shows_interpreted_numbers_and_rejects_the_ambiguous_row(live):
    a = register(live)
    pid = product(live, a, SUP)
    r = imp(live, a, pid, tx_file([["A", day(2), "", "1.234", "kemasan", "32.000"], ["B", day(2), "", "12,5", "kemasan", "0.125"],
                                   ["C", day(2), "", "32,000", "kemasan", "32000"]]), confirm=False)
    rows = {x["row"]: x for x in r.json()["rows"]}
    assert rows[2]["interpreted"]["jumlah"] == "1234" and rows[2]["interpreted"]["harga_satuan"] == "32000"
    assert rows[3]["interpreted"]["jumlah"] == "12.5" and rows[3]["interpreted"]["harga_satuan"] == "0.125"
    assert rows[4]["status"] == "ditolak" and "ambigu" in rows[4]["reason"] and "32,000" in rows[4]["reason"]


# ---- 6. personal data inside a source review id ---------------------------------------------------
def test_6_pii_in_a_source_review_id_is_hashed_and_still_dedupes(live, db):
    a = register(live)
    pid = product(live, a, SUP)
    rows = [{"id_ulasan": "budi.s@contoh.id", "tanggal": day(2), "ulasan": "Enak sekali"},
            {"id_ulasan": "+62 812-3456-7890", "tanggal": day(2), "ulasan": "Segel bocor"},
            {"id_ulasan": "@budi_s", "tanggal": day(2), "ulasan": "Kemasan penyok"},
            {"id_ulasan": "R-77", "tanggal": day(2), "ulasan": "Pengiriman cepat"}]
    r1 = manual(live, a, pid, rows).json()
    assert r1["accepted"] == 4
    ids = {x[0] for x in sql(db, "SELECT source_id FROM customer_reviews WHERE product_id=%s", pid)}
    assert "R-77" in ids and len(ids) == 4
    for s in ids - {"R-77"}:
        assert "@" not in s and "budi" not in s and "812" not in s, s
    r2 = manual(live, a, pid, rows).json()                      # same ids again: deduped on the hash
    assert (r2["accepted"], r2["duplicate"]) == (0, 4)
    assert sql(db, "SELECT count(*) FROM customer_reviews WHERE product_id=%s", pid)[0][0] == 4


# ---- 7. the form limiter does not grow without bound ---------------------------------------------
def _hits(app):
    route = next(r for r in app.routes if getattr(r, "path", "") == "/f/{token}" and "POST" in getattr(r, "methods", ()))
    names = route.endpoint.__code__.co_freevars
    cell = route.endpoint.__closure__[names.index("hits")]
    return cell.cell_contents


def test_7_limiter_entries_are_pruned(live, monkeypatch):
    monkeypatch.setattr(postrelease_api, "FORM_PER_IP", (5, 0.05))
    monkeypatch.setattr(postrelease_api, "FORM_PRUNE_AT", 20, raising=False)
    fh = {"Content-Type": "application/x-www-form-urlencoded"}
    for i in range(60):
        live.post(f"/f/token-{i}", content="ulasan=x", headers=fh)
    time.sleep(0.1)
    live.post("/f/token-last", content="ulasan=x", headers=fh)
    assert len(_hits(live.app_)) <= 21, len(_hits(live.app_))
