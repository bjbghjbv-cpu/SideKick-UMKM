"""Controlled Reporting / Critic / consultation responses (no network). Builds on the T3a FakeNet."""
import json

from helpers_ai import FakeNet

RANK = ["Revisi Dulu", "Siap Uji Pasar Terbatas", "Siap Diluncurkan"]


def calc(p, kind):
    return next((c for c in p["calculations"] if c["kind"] == kind), None)


def good_draft(p, status=None, cite=True):
    ps = calc(p, "persona_ringkasan")
    r = ps["result"]
    rej = [f for f in p["facts"] if f["type"] == "reaksi" and f["polarity"] == "negatif"]
    refs = [{"type": "hitungan", "id": ps["id"]}] + [{"type": "reaksi", "id": f["id"], "quote": f["text"][:25]} for f in rej]
    status = status or p["readiness_ceiling"]
    if status == "Siap Diluncurkan" and cite:  # a launch status cites the qualifying real test and the criteria
        refs += [{"type": f["type"], "id": f["id"]} for f in p["facts"]
                 if f["type"] == "kriteria" or (f["type"] == "uji_nyata" and f["origin"] == "Data Aktual")]
    return {"summary": "Ringkasan uji.", "status": status,
            "claims": [{"claim_id": "k1", "kind": "persona", "text": f"{r['counts']['Menolak']} dari {r['dinilai']} persona menolak.",
                        "persona_count": {"attitude": "Menolak", "n": r["counts"]["Menolak"], "of": r["dinilai"]},
                        "refs": refs}], "actions": ["Uji pasar kecil."], "assumptions": []}


def ops_draft(p, text=None, figures=None, refs=None):
    """An honest interpretation of a stored What-If scenario or plan: the words and numbers are the stored ones."""
    s, kind = p["calculations"][0], p["subject"]["type"]
    res = s["result"]
    if kind == "skenario":
        text = text or res["headline"]
        figures = {"laba_b": res["b"]["profit"], "perubahan_laba": res["profit_diff"]} if figures is None else figures
    else:
        text = text or f"Produksi {res['action']['produce']} unit untuk permintaan {res['demand']['units']}."
        figures = {"permintaan": res["demand"]["units"], "produce": res["action"]["produce"]} if figures is None else figures
    return {"summary": "Tafsiran hasil hitung.", "status": "Revisi Dulu",
            "claims": [{"claim_id": "k1", "text": text, "figures": figures,
                        "refs": refs if refs is not None else [{"type": kind, "id": s["id"]}]}],
            "actions": [], "assumptions": []}


class ReviewNet(FakeNet):
    def default(self, role, p):
        if role == "reporting" and p.get("subject"):
            return json.dumps(ops_draft(p))
        if role == "reporting":
            return json.dumps(good_draft(p))
        if role == "reporting_revision":
            d = p["draft"]
            for cc in p["review"]["corrected_claims"]:
                for c in d["claims"]:
                    if c["claim_id"] == cc["claim_id"]:
                        c["text"], c["kind"], c["theme"] = cc["text"], "umum", None
            return json.dumps(d)
        if role == "critic":
            return json.dumps({"verdict": "Terkonfirmasi", "reasons": ["Klaim cocok dengan sumber asli."],
                               "findings": [{"claim_id": c["claim_id"], "ok": True} for c in p["draft"]["claims"]]})
        if role == "consult":
            ev = p["evidence"]
            return json.dumps({"answer": f"Menurut bukti: {ev[0]['text'][:60]}",
                               "refs": [{"type": e["type"], "id": e["id"]} for e in ev[:2]]})
        return super().default(role, p)
