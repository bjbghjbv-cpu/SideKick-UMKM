"""U2: "Susun Rencana" must give usable steps and reasons. Reproduction of the owner's screenshot: a Reporting draft
claiming "3 dari 3 persona tertarik" (quote = the Indonesian sentence, compared with the JSON of the calculation) ended
as perlu_data with a question full of UUID/JSON. Provider answers are controlled (MockTransport); no keys, no network.
Written red first."""
import json
import re

import pytest

from helpers_review import calc, good_draft
from sidekick import review_core as rc
from test_analysis import base, sql
from test_review import analysed, criteria, live, net, rec, ready, real_test  # noqa: F401  (fixtures)

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
JSONISH = re.compile(r'\{\s*"|"\s*:\s*[\[{"\d]|\[\s*\{')
TECH = re.compile(r"kutipan|\bjson\b|uuid|claim_id|persona_ringkasan|\bfield\b|kontrak|hitungan_", re.I)


def texts(o):
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for k, v in o.items():
            if k in ("rec_run_id", "business_id", "product_id", "version_id", "recommendation_id", "review_id", "id", "type",
                     "ref", "refs", "evidence_refs", "quote"):
                continue
            yield from texts(v)
    elif isinstance(o, list):
        for v in o:
            yield from texts(v)


def assert_clean(o):
    for t in texts(o):
        assert not UUID.search(t), t
        assert not JSONISH.search(t), t


def all_interested(net):
    net.hooks["reaction"] = lambda p: json.dumps({"persona_id": p["persona"]["persona_id"], "attitude": "Tertarik",
                                                  "reason": "Cocok untuk saya.", "evidence_ids": []})


def three_interested_draft(p, n=3, text=None, quote="3 dari 3 persona tertarik"):
    ps = calc(p, "persona_ringkasan")
    rx = [f for f in p["facts"] if f["type"] == "reaksi"]
    return {"summary": "Semua persona simulasi tertarik.", "status": p["readiness_ceiling"],
            "claims": [{"claim_id": "k1", "kind": "persona", "text": text or f"{n} dari 3 persona tertarik.",
                        "persona_count": {"attitude": "Tertarik", "n": n, "of": 3},
                        "refs": [{"type": "hitungan", "id": ps["id"], "quote": quote},
                                 {"type": "reaksi", "id": rx[0]["id"], "quote": "Persona ini bilang cocok sekali untuknya"}]}],
            "actions": ["Uji pasar kecil."], "assumptions": []}


def confirm(p):
    return json.dumps({"verdict": "Terkonfirmasi", "reasons": ["Cocok dengan sumber."],
                       "findings": [{"claim_id": c["claim_id"], "ok": True} for c in p["draft"]["claims"]]})


# ---- 1/3. diagnosis + fix: three interested, quote paraphrased ---------------------------------
def test_u2_three_of_three_interested_is_published_without_json_or_uuid(live, net):
    all_interested(net)
    a, pid = analysed(live)
    net.hooks["reporting"] = lambda p: json.dumps(three_interested_draft(p))
    net.hooks["critic"] = confirm
    out = rec(live, a, pid)
    assert out["status"] == "diterbitkan", (out["status"], out["data_question"], out["hold_reason"])
    claim = out["recommendations"][-1]["claims"][0]
    assert "3 dari 3 persona tertarik" in claim["text"]
    assert_clean(out)


def test_u2_a_paraphrased_quote_is_replaced_by_the_original_text(live, net):
    all_interested(net)
    a, pid = analysed(live)
    net.hooks["reporting"] = lambda p: json.dumps(three_interested_draft(p))
    net.hooks["critic"] = confirm
    out = rec(live, a, pid)
    refs = out["recommendations"][-1]["claims"][0]["refs"]
    rx = next(r for r in refs if r["type"] == "reaksi")
    orig = live.get(f"/businesses/{a['bid']}/refs/reaksi/{rx['id']}", headers=a["h"]).json()["text"]
    assert rx["quote"] and rx["quote"] in orig and "bilang cocok sekali" not in rx["quote"]
    assert not any(r["type"] == "hitungan" and r.get("quote") for r in refs)   # a count is verified from data, not quoted


def test_u2_a_wrong_count_is_corrected_from_the_stored_reactions(live, net):
    all_interested(net)
    a, pid = analysed(live)
    net.hooks["reporting"] = lambda p: json.dumps(three_interested_draft(p, n=2))
    net.hooks["critic"] = confirm
    out = rec(live, a, pid)
    assert out["status"] == "diterbitkan", (out["data_question"], out["hold_reason"])
    k = out["recommendations"][-1]["claims"][0]
    assert "3 dari 3 persona tertarik" in k["text"] and k["persona_count"]["n"] == 3 and "2 dari 3" not in k["text"]
    assert any("disesuaikan" in x for x in out["recommendations"][-1]["assumptions"])


def test_u2_a_count_claim_without_a_count_ref_gets_the_backend_count_attached(live, net):
    all_interested(net)
    a, pid = analysed(live)

    def draft(p):
        d = three_interested_draft(p)
        d["claims"][0]["refs"] = [r for r in d["claims"][0]["refs"] if r["type"] == "reaksi"]
        return json.dumps(d)
    net.hooks["reporting"] = draft
    net.hooks["critic"] = confirm
    out = rec(live, a, pid)
    assert out["status"] == "diterbitkan", (out["data_question"], out["hold_reason"])
    assert any(r["type"] == "hitungan" for r in out["recommendations"][-1]["claims"][0]["refs"])


# ---- 4. questions to the owner are business questions -------------------------------------------
def test_u2_perlu_data_question_is_a_business_question_never_json_uuid_or_quote_mismatch(live, net):
    all_interested(net)
    a, pid = analysed(live)
    net.hooks["reporting"] = lambda p: json.dumps(three_interested_draft(p))
    net.hooks["critic"] = lambda p: json.dumps({
        "verdict": "Perlu data tambahan", "reasons": ["Kutipan tidak cocok dengan sumber."],
        "data_question": 'Kutipan "3 dari 3 persona tertarik" tidak cocok dengan hitungan '
                         + json.dumps(p["calculations"][0]["result"]) + " (" + p["calculations"][0]["id"] + ")."})
    out = rec(live, a, pid)
    assert out["status"] == "perlu_data"
    q = out["data_question"]
    assert not UUID.search(q) and not JSONISH.search(q) and not TECH.search(q), q
    assert re.search(r"kriteria|uji|pembeli|peserta|biaya", q, re.I), q
    assert_clean(out)


def test_u2_unverifiable_numeric_claim_is_dropped_and_the_rest_published(live, net, caplog):
    all_interested(net)
    a, pid = analysed(live)

    def draft(p):
        d = three_interested_draft(p)
        d["claims"].append({"claim_id": "k2", "text": "5 dari 9 persona antusias.", "supported": False,
                            "support_note": "Angka dari ingatan model."})
        return json.dumps(d)
    net.hooks["reporting"] = draft
    net.hooks["critic"] = confirm
    out = rec(live, a, pid)
    assert out["status"] == "diterbitkan", (out["data_question"], out["hold_reason"])
    ids = [c["claim_id"] for c in out["recommendations"][-1]["claims"]]
    assert ids == ["k1"]
    assert any("dikeluarkan" in x for x in out["recommendations"][-1]["assumptions"])
    assert_clean(out)


def test_u2_all_claims_unverifiable_is_a_technical_hold_with_retry_and_details_only_in_the_log(live, net, caplog):
    all_interested(net)
    a, pid = analysed(live)

    def draft(p):
        d = three_interested_draft(p)
        d["claims"] = [{"claim_id": "k9", "text": "5 dari 9 persona antusias.", "supported": False, "support_note": "Tebakan."}]
        return json.dumps(d)
    net.hooks["reporting"] = draft
    net.hooks["critic"] = confirm
    with caplog.at_level("WARNING"):
        out = rec(live, a, pid)
    assert out["status"] == "ditahan" and out["data_question"] is None
    assert not UUID.search(out["hold_reason"]) and not TECH.search(out["hold_reason"]), out["hold_reason"]
    assert any("5 dari 9" in r.getMessage() for r in caplog.records)   # the diagnosis is in the log


def test_u2_user_text_guard_strips_uuid_and_json():
    u = "11111111-1111-4111-8111-111111111111"
    for raw in (f'Data hitungan {u} {{"total": 3, "counts": {{"Tertarik": 3}}}} belum ada.',
                f'Lihat reaksi {u}. ["a", {{"b": 1}}]', '"kunci": 3'):
        out = rc.user_text(raw)
        assert not UUID.search(out) and not JSONISH.search(out) and "{" not in out, out
    assert rc.user_text("3 dari 3 persona tertarik.") == "3 dari 3 persona tertarik."


# ---- readiness cap -----------------------------------------------------------------------------
def test_u2_simulation_alone_never_reaches_siap_diluncurkan(live, net):
    all_interested(net)
    a, pid = analysed(live)
    criteria(live, a, pid, 1, minp=3, share="0.5")
    net.hooks["reporting"] = lambda p: json.dumps({**three_interested_draft(p), "status": "Siap Diluncurkan"})
    net.hooks["critic"] = confirm
    out = rec(live, a, pid)
    assert out["recommendations"][-1].get("model_status") != "Siap Diluncurkan"
    assert ready(live, a, pid)["status"] != "Siap Diluncurkan"


# ---- the steps ---------------------------------------------------------------------------------
def plan(live, a, pid, n=1):
    r = live.get(base(a, pid, n=n) + "/action-plan", headers=a["h"])
    assert r.status_code == 200, r.text
    return r.json()


def test_u2_action_plan_without_any_recommendation_gives_one_to_three_evidence_steps(live, net):
    a, pid = analysed(live)
    p = plan(live, a, pid)
    assert 1 <= len(p["steps"]) <= 3 and p["label"]
    for s in p["steps"]:
        assert s["what"] and s["why"] and s["measure"] and s["action"]["kind"] in ("real_test", "edit_version", "evidence")
    # U3: the first step is evidence-based; criteria stay in the plan but no longer replace it
    assert p["steps"][0]["action"]["kind"] == "evidence" and p["steps"][0]["evidence"]["type"] == "reaksi"
    assert any(s["action"]["kind"] == "real_test" and "kriteria" in s["what"].lower() for s in p["steps"])
    assert any("Simulasi AI" in s["why"] for s in p["steps"])      # persona objections are labelled
    assert_clean(p)


def test_u2_action_plan_follows_the_stored_facts(live, net):
    a, pid = analysed(live)
    criteria(live, a, pid, 1, minp=10, share="0.5")
    p = plan(live, a, pid)
    assert not any("kriteria" in s["what"].lower() and "tetapkan" in s["what"].lower() for s in p["steps"])
    assert any("uji nyata" in s["what"].lower() for s in p["steps"])
    real_test(live, a, pid, participants=20, interested=14)
    p = plan(live, a, pid)
    assert not any(s["action"]["kind"] == "real_test" and "catat uji nyata" in s["what"].lower() for s in p["steps"])


def test_u2_action_plan_other_business_is_hidden(live, net):
    a, pid = analysed(live)
    b, _ = analysed(live)
    r = live.get(base(a, pid) + "/action-plan", headers=b["h"])
    assert r.status_code in (403, 404)


def test_u2_reporting_actions_fill_free_slots_only_when_plain(live, net):
    a, pid = analysed(live)
    criteria(live, a, pid, 1, minp=10, share="0.5")
    real_test(live, a, pid, participants=20, interested=14)

    def draft(p):
        d = good_draft(p)
        d["actions"] = ["Tawarkan paket coba kecil ke 20 pelanggan lama.", 'Cek {"kunci": 1} segera', "pendek"]
        return json.dumps(d)
    net.hooks["reporting"] = draft
    out = rec(live, a, pid)
    assert out["status"] == "diterbitkan", out["hold_reason"]
    steps = plan(live, a, pid)["steps"]
    rep = [s for s in steps if s["source"] == "reporting"]
    assert [s["what"] for s in rep] == ["Tawarkan paket coba kecil ke 20 pelanggan lama."] and len(steps) <= 3
    assert_clean(steps)


# ---- U1 leftover: the summary counts by the card's scope label ----------------------------------
def test_u2_position_summary_counts_by_scope_not_by_kind():
    from decimal import Decimal
    from types import SimpleNamespace as N

    from sidekick import competitors
    mk = lambda n, kind, scope: N(business_name=n, kind=kind, scope=scope, price=None)  # noqa: E731
    cards = [mk("A", "langsung", "langsung"), mk("B", "langsung", "luas"), mk("C", "pengganti", "alternatif"),
             mk("D", "pengganti", "luas")]
    s = competitors.position_summary(Decimal("1"), "pcs", "IDR", cards)
    assert "1 pesaing langsung" in s["text"] and "1 alternatif di area yang sama" in s["text"]
    assert "2 pembanding dari area lebih luas" in s["text"] and "pengganti" not in s["text"]
    assert s["by_scope"] == {"langsung": 1, "alternatif": 1, "luas": 2}


def test_u2_a_cited_count_opens_as_a_sentence_not_json(live, net):
    all_interested(net)
    a, pid = analysed(live)
    net.hooks["reporting"] = lambda p: json.dumps(three_interested_draft(p))
    net.hooks["critic"] = confirm
    out = rec(live, a, pid)
    ref = next(r for r in out["recommendations"][-1]["claims"][0]["refs"] if r["type"] == "hitungan")
    got = live.get(f"/businesses/{a['bid']}/refs/hitungan/{ref['id']}", headers=a["h"]).json()
    assert "{" not in got["text"] and "3 dari 3 persona dinilai: 3 tertarik, 0 ragu, 0 menolak" in got["text"]
    assert got["label"] == "Ringkasan tanggapan persona" and got["kind"] == "persona_ringkasan"   # `kind` stays for the machine
