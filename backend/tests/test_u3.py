"""U3-A: next steps must come from the stored evidence of the ACTIVE version (what / why / measure, with refs),
not from a generic checklist. Written red first. No network, no keys."""
import json
import uuid

from helpers_review import good_draft
from test_analysis import base
from test_review import analysed, criteria, live, net, rec, real_test  # noqa: F401  (fixtures)
from test_u2 import assert_clean, plan


def reactions(net, reasons):
    """persona index (from the label) -> (attitude, reason)"""
    def f(p):
        label = p["persona"]["profile"]["label"]
        att, why = reasons[int(label.split()[-1]) % len(reasons)]
        return json.dumps({"persona_id": p["persona"]["persona_id"], "attitude": att, "reason": why, "evidence_ids": []})
    net.hooks["reaction"] = f


def test_u3_first_step_answers_the_most_frequent_objection_and_cites_the_reaction(live, net):
    reactions(net, [("Tertarik", "Cocok untuk saya."), ("Ragu", "Harganya terlalu mahal untuk anak kos."),
                    ("Menolak", "Harganya terlalu mahal untuk anak kos.")])
    a, pid = analysed(live)
    p = plan(live, a, pid)
    s = p["steps"][0]
    assert s["action"]["kind"] == "evidence" and s["evidence"]["type"] == "reaksi"
    assert "terlalu mahal untuk anak kos" in s["what"] + s["why"]
    assert "2 dari 3" in s["why"] and "Simulasi AI" in s["why"] and "usulan eksperimen" in s["why"].lower()
    assert s["measure"]
    kinds = [x["action"]["kind"] for x in p["steps"]]
    assert "real_test" in kinds and len(p["steps"]) <= 3        # criteria / real test stay, never replace the evidence step
    assert_clean(p)
    got = live.get(f"/businesses/{a['bid']}/refs/reaksi/{s['evidence']['id']}", headers=a["h"])
    assert got.status_code == 200


def test_u3_no_objection_still_gives_an_evidence_step_from_the_stored_reasons(live, net):
    reactions(net, [("Tertarik", "Cocok untuk saya.")])
    a, pid = analysed(live)
    p = plan(live, a, pid)
    assert p["steps"][0]["evidence"]["type"] == "reaksi" and "Cocok untuk saya" in p["steps"][0]["why"]


def structured(p, refs=None, **kw):
    d = good_draft(p)
    rx = next(f for f in p["facts"] if f["type"] == "reaksi")
    d["actions"] = [{"what": "Tawarkan ukuran cup lebih kecil ke 15 mahasiswa.", "why": "Sebagian persona keberatan dengan harga.",
                     "measure": "Berapa dari 15 yang mau membeli.",
                     "refs": refs if refs is not None else [{"type": "reaksi", "id": rx["id"], "quote": "kutipan yang salah"}], **kw}]
    return d


def test_u3_reporting_actions_may_be_structured_and_refs_are_checked(live, net):
    a, pid = analysed(live)
    net.hooks["reporting"] = lambda p: json.dumps(structured(p))
    out = rec(live, a, pid)
    assert out["status"] == "diterbitkan", out["hold_reason"]
    act = out["recommendations"][-1]["actions"][0]
    assert act["what"].startswith("Tawarkan ukuran cup") and act["refs"][0]["type"] == "reaksi"
    assert act["refs"][0]["quote"] != "kutipan yang salah"          # replaced by the original source text
    p = plan(live, a, pid)
    s = next(x for x in p["steps"] if x["source"] == "reporting")
    assert s["what"].startswith("Tawarkan ukuran cup") and s["evidence"]["id"] == act["refs"][0]["id"]
    assert len(p["steps"]) <= 3 and p["steps"][0]["source"] == "reporting"


def test_u3_action_with_an_invented_ref_is_rejected_like_a_claim(live, net):
    a, pid = analysed(live)
    net.hooks["reporting"] = lambda p: json.dumps(structured(p, refs=[{"type": "reaksi", "id": str(uuid.uuid4())}]))
    out = rec(live, a, pid)
    assert out["status"] == "ditahan" and "tidak ada" in out["hold_reason"] and out["recommendations"] == []


def test_u3_old_string_actions_still_work(live, net):
    a, pid = analysed(live)
    out = rec(live, a, pid)
    assert out["recommendations"][-1]["actions"] == ["Uji pasar kecil."]
