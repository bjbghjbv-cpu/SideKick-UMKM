"""T6a-4: the Reporting/Critic chain for a stored What-If scenario or plan (F11, F12; U08-U11).

The chain, its storage and its model calls are review_core/review_graph unchanged; a run just carries a
`scenario_id` or `plan_id` as its subject. Reporting interprets the stored deterministic result; every number it
quotes (`figures`, and any Rp amount in the text) must equal the stored one, and "untung / rugi / impas" must match
the stored profit status. Python decides; a model never recalculates.

shortcut: the status-word check reads the whole claim text, so a claim that names A's status next to B's different
one ("A untung, B rugi") is flagged and the Critic's correction is the stored headline. Upgrade to per-sentence
checks if that wording turns out to be common.
"""
import re
from decimal import Decimal, InvalidOperation

from . import refs, store

NOT_OPS = "scenario_id IS NULL AND plan_id IS NULL"   # version recommendations; interpretations stay out of readiness
KIND = {"scenario_id": "skenario", "plan_id": "rencana"}
FIGURES = {"laba_a": ("a", "profit"), "laba_b": ("b", "profit"), "unit_a": ("a", "units"), "unit_b": ("b", "units"),
           "pendapatan_a": ("a", "revenue"), "pendapatan_b": ("b", "revenue")}
STATE = re.compile(r"(?<!tidak )(?<!belum )(?<!bukan )(?<!lagi )\b(untung|rugi|impas)\b")
RP = re.compile(r"Rp\s?(\d{1,3}(?:\.\d{3})+|\d+)")


def subject(run: dict) -> dict | None:
    for col, kind in KIND.items():
        if run.get(col):
            return {"type": kind, "id": str(run[col])}
    return None


def _dec(x) -> Decimal | None:
    try:
        return Decimal(str(x))
    except (InvalidOperation, ValueError):
        return None


def stored_number(kind: str, raw: dict, key: str):
    """The stored value a figure name stands for (None: not calculated or no such figure)."""
    res = raw["result"]
    if kind == "skenario":
        if key == "perubahan_laba":
            return res.get("profit_diff")
        side, f = FIGURES.get(key, (None, None))
        return side and res[side].get(f)
    if key == "permintaan":
        d = res["demand"]
        return d.get("units") or d.get("total_over_cover") or d.get("billing_volume")
    return res["action"].get(key)


def _numbers(o, out: set) -> set:
    if isinstance(o, dict):
        for v in o.values():
            _numbers(v, out)
    elif isinstance(o, list):
        for v in o:
            _numbers(v, out)
    elif isinstance(o, str) and (d := _dec(o)) is not None and d.is_finite():
        out.add(abs(d))
    return out


def insufficient(kind: str, raw: dict) -> str | None:
    """A specific data question when the stored result holds no number worth interpreting; no model is called."""
    if kind == "skenario":
        i = raw["inputs"]
        miss = [n for n, k in (("biaya variabel per unit", "variable_cost"), ("biaya tetap per periode", "fixed_cost"))
                if i.get(k) is None]
        if miss:
            return (f"Berapa {' dan '.join(miss)} untuk skenario ini? Tanpa itu laba tidak dihitung, "
                    "sehingga belum ada angka laba yang dapat ditafsirkan.")
        return None
    res = raw["result"]
    vals = [v for v in res["action"].values() if not isinstance(v, bool) and _dec(v) is not None]   # None / text: not a number
    if vals or res["demand"].get("billing_volume") is not None:
        return None
    q = res.get("ask") or "Data apa yang dapat melengkapi rencana ini?"
    return f"{q} Belum ada: {', '.join(raw['missing']) or 'hasil hitung rencana'}."[:400]


def common(conn, v: dict, run: dict) -> dict:
    """Facts/calculations/ceiling for the Reporting and Critic inputs of an interpretation run."""
    sub, b = subject(run), str(v["business_id"])
    g = refs.resolve(conn, b, sub["type"], sub["id"])
    facts = [{"type": g["type"], "id": g["id"], "origin": g["origin"], "polarity": "netral", "text": g["text"]}]
    result = g["raw"]["result"] if sub["type"] == "skenario" else {**g["raw"]["result"], "missing": g["raw"]["missing"]}
    if sub["type"] == "rencana":
        fid = conn.execute("SELECT forecast_id FROM ops_plans WHERE id=%s", (sub["id"],)).fetchone()["forecast_id"]
        fc = fid and refs.resolve(conn, b, "prakiraan", str(fid))
        if fc:
            facts.append({"type": "prakiraan", "id": fc["id"], "origin": fc["origin"], "polarity": "netral", "text": fc["text"]})
    return {"version": store.version_in(v).model_dump(), "facts": facts, "subject": sub, "criteria": None,
            "calculations": [{"type": g["type"], "id": g["id"], "kind": g["type"], "origin": g["origin"], "result": result}],
            "readiness_ceiling": "Revisi Dulu"}   # an interpretation never claims readiness


def checks(conn, run: dict, claims) -> list[dict]:
    """Failed checks (empty when all pass) for the claims of an interpretation draft."""
    sub, out = subject(run), []
    b, p, v = str(run["business_id"]), str(run["product_id"]), str(run["version_id"])
    g = refs.resolve(conn, b, sub["type"], sub["id"])

    def fail(check, c, detail, **kw):
        out.append({"check": check, "claim_id": c.claim_id, "ok": False, "detail": detail, **kw})
    headline = g and g["raw"]["result"].get("headline")
    fix = {"corrected_text": headline} if headline else {}
    for c in claims:
        probs = refs.validate_refs(conn, b, p, v, c.refs)
        if probs:
            fail("ref_usang", c, "; ".join(probs[:2]))
            continue
        cites = {(r.type, r.id) for r in c.refs}
        if any(t in ("skenario", "rencana") and (t, i) != (sub["type"], sub["id"]) for t, i in cites):
            fail("rujukan_subjek", c, f"Klaim merujuk {sub['type']} lain, bukan {sub['type']} {sub['id']} yang ditinjau.")
            continue
        if (c.figures or RP.search(c.text)) and (sub["type"], sub["id"]) not in cites:
            fail("rujukan_subjek", c, f"Angka disebut tanpa merujuk {sub['type']} {sub['id']} yang tersimpan.")
            continue
        if not g or (sub["type"], sub["id"]) not in cites:
            continue
        for key, val in c.figures.items():
            want = stored_number(sub["type"], g["raw"], key)
            if want is None or _dec(val) is None or _dec(val) != _dec(want):
                fail("angka_hitungan", c, f"Angka {key}={val} tidak sama dengan hitungan tersimpan"
                     + (f" ({want})." if want is not None else " (tidak ada atau tidak dihitung)."))
        if sub["type"] != "skenario":
            continue
        res, allowed = g["raw"]["result"], _numbers([g["raw"]["result"], g["raw"]["inputs"]], set())
        for m in RP.finditer(c.text):
            if _dec(m[1].replace(".", "")) not in allowed:
                fail("angka_teks", c, f"Angka {m[0]} tidak ada pada hitungan tersimpan skenario.", **fix)
        said = set(STATE.findall(c.text.lower()))
        if res["b_status"] and said - {res["b_status"]}:
            fail("level_laba", c, f"Teks menyebut {'/'.join(sorted(said))}, padahal laba B tersimpan {res['b']['profit']} "
                                  f"(status {res['b_status']}). Level laba dan perubahan laba dibedakan: laba bisa turun tetapi tetap untung.", **fix)
        d = _dec(res["profit_diff"])
        if d is not None and ((d < 0 and re.search(r"laba\s+(naik|meningkat|bertambah)", c.text.lower()))
                              or (d > 0 and re.search(r"laba\s+(turun|menurun|berkurang)", c.text.lower()))):
            fail("arah_laba", c, f"Arah perubahan laba salah: selisih tersimpan {res['profit_diff']} (B - A).", **fix)
    return out
