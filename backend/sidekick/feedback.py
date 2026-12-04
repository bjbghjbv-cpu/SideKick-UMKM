"""F09 Customer Feedback Agent: role contract, deterministic counting, hypothesis match, priorities, `tema` calculation.

The model only tags: which themes a review (by id) touches, how much it matters and why, and which stored
hypotheses the reviews support or question. Every count shown to the owner, to Reporting and to the Critic is
computed here from stored rows with themes.count_themes over UNIQUE reviews (once per theme per review), per
period and per giver role. A model can never change a count.
"""
import json
import re
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .roles import ContractError, _parse
from .themes import ReviewItem, count_themes

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Impact = Literal["tinggi", "sedang", "rendah", "tidak diketahui"]
Verdict = Literal["Didukung", "Dipertanyakan", "Bukti Belum Cukup"]
RANK = {"tidak diketahui": 0, "rendah": 1, "sedang": 2, "tinggi": 3}
BATCH = 40
MIN_EVIDENCE = 3   # judgment call (not in the PRD): fewer reviews than this on a hypothesis never read as support/doubt


class _Out(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ThemeTag(_Out):
    theme: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    impact: Impact = "tidak diketahui"
    reason: Text


class ReviewResult(_Out):
    review_id: str
    themes: list[ThemeTag] = Field(default=[], max_length=6)


class HypothesisResult(_Out):
    hypothesis_id: str
    verdict: Verdict
    supporting: list[str] = []
    contradicting: list[str] = []
    note: str | None = Field(default=None, max_length=500)


class FeedbackOutput(_Out):
    items: list[ReviewResult]
    hypotheses: list[HypothesisResult] = []
    context_request: str | None = Field(default=None, max_length=500)


class FeedbackInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: str = "feedback"
    version: dict[str, Any]
    reviews: list[dict[str, Any]]       # {review_id, role, date, text, reason_not_buying}: already masked
    hypotheses: list[dict[str, Any]]    # {hypothesis_id, statement}
    known_themes: list[str]


def norm_theme(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip().lower()).strip(" .,;:!")


def validate_feedback(raw, review_ids: set[str], hypothesis_ids: set[str]) -> FeedbackOutput:
    out = _parse(FeedbackOutput, raw)
    problems, seen = [], set()
    for it in out.items:
        if it.review_id not in review_ids:
            problems.append(f"review_id {it.review_id} tidak ada pada masukan")
        if it.review_id in seen:
            problems.append(f"review_id {it.review_id} muncul dua kali")
        seen.add(it.review_id)
    for h in out.hypotheses:
        if h.hypothesis_id not in hypothesis_ids:
            problems.append(f"hypothesis_id {h.hypothesis_id} tidak ada pada masukan")
        bad = [x for x in h.supporting + h.contradicting if x not in review_ids]
        if bad:
            problems.append(f"hipotesis {h.hypothesis_id} merujuk ulasan yang tidak ada: {bad[0]}")
        if set(h.supporting) & set(h.contradicting):
            problems.append(f"hipotesis {h.hypothesis_id}: ulasan yang sama tidak boleh mendukung sekaligus menyangkal")
    if problems:
        raise ContractError(problems)
    return out


def tighten(h: HypothesisResult) -> tuple[str, str | None]:
    """The verdict is the model's, but Python only ever lowers it."""
    n, c = len(h.supporting), len(h.contradicting)
    note = h.note
    if n + c < MIN_EVIDENCE:
        return "Bukti Belum Cukup", f"Hanya {n + c} ulasan relevan (minimal {MIN_EVIDENCE}). " + (note or "")
    if h.verdict == "Didukung" and c >= n:
        return "Dipertanyakan", f"{n} ulasan mendukung, {c} menyangkal. " + (note or "")
    if h.verdict == "Dipertanyakan" and n > c:
        return "Bukti Belum Cukup", f"{n} ulasan mendukung, {c} menyangkal: arah tidak jelas. " + (note or "")
    return h.verdict, note


# ---- what the agent sees -------------------------------------------------------------------------
def unanalysed(conn, product_id: str, limit: int | None = BATCH) -> list[dict]:
    return conn.execute(
        "SELECT r.* FROM customer_reviews r WHERE r.product_id=%s AND NOT EXISTS ("
        " SELECT 1 FROM review_analysis_items i JOIN review_analyses a ON a.id=i.analysis_id "
        " WHERE i.review_id=r.id AND a.status='selesai') ORDER BY r.reviewed_on, r.created_at, r.id LIMIT %s",
        (product_id, limit or 100000)).fetchall()


def build_input(conn, v: dict) -> FeedbackInput | None:
    from . import store
    rows = unanalysed(conn, v["product_id"])
    if not rows:
        return None
    hyps = conn.execute("SELECT id, statement FROM hypotheses WHERE version_id=%s ORDER BY created_at, id", (v["id"],)).fetchall()
    themes = [r["name"] for r in conn.execute("SELECT name FROM review_themes WHERE product_id=%s ORDER BY name", (v["product_id"],))]
    return FeedbackInput(
        version=store.version_in(v).model_dump(),
        reviews=[{"review_id": str(r["id"]), "role": r["role"], "date": str(r["reviewed_on"]), "text": r["body"],
                  "reason_not_buying": r["reason_not_buying"]} for r in rows],
        hypotheses=[{"hypothesis_id": str(h["id"]), "statement": h["statement"]} for h in hyps], known_themes=themes)


def data_revision(conn, product_id) -> int:
    r = conn.execute("SELECT revision FROM product_data_revisions WHERE product_id=%s", (product_id,)).fetchone()
    return r["revision"] if r else 0


def reviews_revision(conn, product_id) -> int:
    """Reviews are append-only, so their count is the revision of what themes are computed from. Sales imports and
    parameters move data_revision (forecasts, plans) but never this."""
    return conn.execute("SELECT count(*) AS n FROM customer_reviews WHERE product_id=%s", (product_id,)).fetchone()["n"]


def themes_stale(conn, product_id, calc_result: dict | None) -> bool:
    """The one staleness rule for review priorities (/themes, daily summary, Reporting check)."""
    return calc_result is None or (calc_result.get("data_revision") or 0) < reviews_revision(conn, product_id)


# ---- storing an analysis -------------------------------------------------------------------------
def record_failure(conn, v: dict, mode: str, provider, model, reason: str, usage, uid) -> str:
    return str(conn.execute(
        "INSERT INTO review_analyses (business_id, product_id, version_id, mode, provider, model, status, "
        "failure_reason, data_revision, usage, created_by) VALUES (%s,%s,%s,%s,%s,%s,'gagal',%s,%s,%s::jsonb,%s) RETURNING id",
        (v["business_id"], v["product_id"], v["id"], mode, provider, model, reason, reviews_revision(conn, v["product_id"]),
         json.dumps(usage) if usage else None, uid)).fetchone()["id"])


def apply(conn, v: dict, out: FeedbackOutput, *, mode: str, provider, model, usage, uid) -> dict:
    """Store one validated analysis (themes, assignments, hypothesis matches) and refresh the `tema` calculation."""
    b, p = v["business_id"], v["product_id"]
    unknown = sum(1 for it in out.items for t in it.themes if t.impact == "tidak diketahui")
    ask = out.context_request or (
        f"Dampak belum diketahui untuk {unknown} penandaan tema. Apa akibatnya bagi pelanggan (batal beli, retur, "
        "komplain berulang)? Tambahkan konteks pada ulasan atau alasan batal membeli." if unknown else None)
    aid = conn.execute(
        "INSERT INTO review_analyses (business_id, product_id, version_id, mode, provider, model, status, context_request, "
        "data_revision, usage, created_by) VALUES (%s,%s,%s,%s,%s,%s,'selesai',%s,%s,%s::jsonb,%s) RETURNING id",
        (b, p, v["id"], mode, provider, model, ask, reviews_revision(conn, p), json.dumps(usage) if usage else None,
         uid)).fetchone()["id"]
    tid: dict[str, str] = {}
    for it in out.items:
        conn.execute("INSERT INTO review_analysis_items (analysis_id, review_id, business_id) VALUES (%s,%s,%s)",
                     (aid, it.review_id, b))
        done = set()
        for t in it.themes:
            name = norm_theme(t.theme)
            if not name or name in done:  # once per theme per review
                continue
            done.add(name)
            if name not in tid:
                conn.execute("INSERT INTO review_themes (business_id, product_id, name) VALUES (%s,%s,%s) "
                             "ON CONFLICT (product_id, name) DO NOTHING", (b, p, name))
                tid[name] = conn.execute("SELECT id FROM review_themes WHERE product_id=%s AND name=%s", (p, name)).fetchone()["id"]
            conn.execute("INSERT INTO review_theme_assignments (business_id, analysis_id, review_id, theme_id, impact, reason) "
                         "VALUES (%s,%s,%s,%s,%s,%s)", (b, aid, it.review_id, tid[name], t.impact, t.reason))
    rev = reviews_revision(conn, p)
    for h in out.hypotheses:
        h = _aggregate(conn, h, aid)
        verdict, note = tighten(h)
        conn.execute("INSERT INTO hypothesis_matches (business_id, analysis_id, hypothesis_id, verdict, supporting, "
                     "contradicting, note, data_revision) VALUES (%s,%s,%s,%s,%s::uuid[],%s::uuid[],%s,%s)",
                     (b, aid, h.hypothesis_id, verdict, h.supporting, h.contradicting, (note or "").strip() or None, rev))
    calc = write_tema(conn, v)
    return {"analysis_id": str(aid), "covered": len(out.items), "context_request": ask, "calculation_id": calc}


def _aggregate(conn, h: HypothesisResult, aid) -> HypothesisResult:
    """Evidence of this batch plus that of earlier batches: a review counts through the LATEST analysis that covers it,
    so tighten() sees every analysed review, not only the newest 40."""
    sup, con = dict.fromkeys(h.supporting), dict.fromkeys(h.contradicting)
    for m in conn.execute(
            "SELECT m.supporting, m.contradicting, m.analysis_id FROM hypothesis_matches m WHERE m.hypothesis_id=%s "
            "ORDER BY m.created_at, m.id", (h.hypothesis_id,)).fetchall():
        for ids, into in ((m["supporting"], sup), (m["contradicting"], con)):
            for rid in ids:
                rid = str(rid)
                if rid in sup or rid in con:
                    continue   # this batch (or a later one) already decided it
                last = conn.execute(
                    "SELECT i.analysis_id FROM review_analysis_items i JOIN review_analyses a ON a.id=i.analysis_id "
                    "WHERE i.review_id=%s AND a.status='selesai' ORDER BY a.created_at DESC, a.id DESC LIMIT 1", (rid,)).fetchone()
                if last and last["analysis_id"] == m["analysis_id"]:
                    into[rid] = None
    return h.model_copy(update={"supporting": list(sup), "contradicting": list(con)})


# ---- counting (deterministic) ------------------------------------------------------------------
def _analysed_rows(conn, product_id) -> list[dict]:
    return conn.execute(
        "WITH latest AS (SELECT DISTINCT ON (i.review_id) i.review_id, i.analysis_id FROM review_analysis_items i "
        " JOIN review_analyses a ON a.id=i.analysis_id WHERE a.product_id=%s AND a.status='selesai' "
        " ORDER BY i.review_id, a.created_at DESC, a.id DESC) "
        "SELECT r.id, r.source, r.source_id, r.import_ref, r.role, r.reviewed_on, r.body, r.reason_not_buying, "
        " r.origin, t.name AS theme, x.impact, x.reason FROM customer_reviews r JOIN latest l ON l.review_id=r.id "
        " LEFT JOIN review_theme_assignments x ON x.analysis_id=l.analysis_id AND x.review_id=r.id "
        " LEFT JOIN review_themes t ON t.id=x.theme_id WHERE r.product_id=%s ORDER BY r.reviewed_on, r.id",
        (product_id, product_id)).fetchall()


def review_period(conn, product_id, today: date) -> tuple[date, date]:
    r = conn.execute("SELECT min(reviewed_on) AS a, max(reviewed_on) AS b FROM customer_reviews WHERE product_id=%s",
                     (product_id,)).fetchone()
    return (r["a"] or today, r["b"] or today)


def compute(conn, product_id: str, start: date, end: date) -> dict:
    rows = _analysed_rows(conn, product_id)
    per: dict = {}
    for r in rows:
        e = per.setdefault(r["id"], {"row": r, "themes": []})
        if r["theme"]:
            e["themes"].append((r["theme"], r["impact"], r["reason"]))
    items = [ReviewItem(source=e["row"]["source"], source_id=e["row"]["source_id"], import_ref=e["row"]["import_ref"],
                        role=e["row"]["role"], day=e["row"]["reviewed_on"], themes=[t for t, _, _ in e["themes"]],
                        quote=e["row"]["body"]) for e in per.values()]
    counts = count_themes(items, start, end)
    # impact and quotes per theme, over the same reviews the counts used
    imp: dict[str, Counter] = defaultdict(Counter)
    quotes: dict[str, list] = defaultdict(list)
    for e in per.values():
        r = e["row"]
        if not start <= r["reviewed_on"] <= end:
            continue
        for t, i, why in e["themes"]:
            imp[t][i] += 1
            quotes[t].append((RANK[i], r["reviewed_on"], str(r["id"]), r["body"] or r["reason_not_buying"] or "", r["role"], why))
    meta = {t["name"]: t for t in conn.execute("SELECT id, name, cost, cost_currency FROM review_themes WHERE product_id=%s", (product_id,))}
    pri = []
    for name, n in counts.totals.items():
        ic = imp[name]
        known = {k: c for k, c in ic.items() if k != "tidak diketahui"}
        level = max(known, key=lambda k: (known[k], RANK[k])) if known else "tidak diketahui"
        top = sorted(quotes[name], key=lambda q: (-q[0], q[1], q[2]))[:3]
        pri.append({"theme": name, "theme_id": str(meta[name]["id"]), "unique_reviews": n,
                    "share": round(n / counts.unique_total, 4) if counts.unique_total else 0.0,
                    "impact": level, "impact_counts": dict(ic), "impact_unknown": ic.get("tidak diketahui", 0),
                    "cost": None if meta[name]["cost"] is None else str(meta[name]["cost"]),
                    "cost_currency": meta[name]["cost_currency"],
                    "quotes": [{"review_id": q[2], "quote": q[3][:240], "date": str(q[1]), "role": q[4], "why": q[5]} for q in top]})
    pri.sort(key=lambda x: (-x["unique_reviews"], -RANK[x["impact"]], x["theme"]))
    total = conn.execute("SELECT count(*) AS n FROM customer_reviews WHERE product_id=%s AND reviewed_on BETWEEN %s AND %s",
                         (product_id, start, end)).fetchone()["n"]
    return {**json.loads(counts.model_dump_json()), "period": [str(start), str(end)],
            "reviews_in_period": total, "unanalysed_in_period": total - counts.unique_total, "priorities": pri,
            "unit": "ulasan unik; satu ulasan dihitung sekali per tema; ulasan bukan pelanggan"}


def critic_state(conn, version_id, theme: str) -> dict | None:
    """What the Critic Agent concluded about a 'keluhan utama' claim on this theme in the newest published chain.
    The claim is found in the DRAFT (a correction rewrites it to a plain claim); its fate is read from the published one."""
    run = conn.execute("SELECT id FROM recommendation_runs WHERE version_id=%s AND status='diterbitkan' "
                       "AND scenario_id IS NULL AND plan_id IS NULL ORDER BY created_at DESC, id DESC LIMIT 1", (version_id,)).fetchone()
    if not run:
        return None
    recs = {r["stage"]: r["claims"] for r in conn.execute(
        "SELECT stage, claims FROM recommendations WHERE rec_run_id=%s", (run["id"],))}
    revs = {r["attempt"]: r["verdict"] for r in conn.execute(
        "SELECT attempt, verdict FROM reviews WHERE rec_run_id=%s AND status='selesai'", (run["id"],))}
    final = {c["claim_id"]: c for c in recs.get("diterbitkan", [])}
    for c in recs.get("draf", []):
        if c.get("theme") and norm_theme(c["theme"]) == theme:
            f = final.get(c["claim_id"], {})
            return {"claim_id": c["claim_id"], "first_verdict": revs.get(1), "final_verdict": revs.get(max(revs)) if revs else None,
                    "corrected": bool(f.get("correction")), "lowered": bool(f.get("lowered")), "correction": f.get("correction"),
                    "published_text": f.get("text")}
    return None


def hypothesis_state(conn, version_id, rev: int) -> list[dict]:
    out = []
    for h in conn.execute("SELECT id, statement FROM hypotheses WHERE version_id=%s ORDER BY created_at, id", (version_id,)):
        m = conn.execute("SELECT * FROM hypothesis_matches WHERE hypothesis_id=%s ORDER BY created_at DESC, id DESC LIMIT 1",
                         (h["id"],)).fetchone()
        item = {"hypothesis_id": str(h["id"]), "statement": h["statement"], "verdict": None, "stale": None,
                "supporting": [], "contradicting": []}
        if m:
            def q(ids):
                return [{"review_id": str(r["id"]), "quote": (r["body"] or r["reason_not_buying"] or "")[:200]}
                        for r in conn.execute("SELECT id, body, reason_not_buying FROM customer_reviews WHERE id = ANY(%s::uuid[])",
                                              (ids,))]
            item.update(verdict=m["verdict"], note=m["note"], supporting=q(m["supporting"]), contradicting=q(m["contradicting"]),
                        stale=(m["data_revision"] or 0) < rev, matched_at=m["created_at"])
        out.append(item)
    return out


def write_tema(conn, v: dict) -> str | None:
    """Append the `tema` calculation (kept forever with its time; only the newest may be cited)."""
    from . import store
    from .review_core import jdump
    b, p = v["business_id"], v["product_id"]
    tz = conn.execute("SELECT timezone FROM businesses WHERE id=%s", (b,)).fetchone()["timezone"]
    start, end = review_period(conn, p, store.local_day(tz)[0])
    res = compute(conn, p, start, end)
    res["data_revision"] = reviews_revision(conn, p)
    demo = conn.execute("SELECT is_demo FROM businesses WHERE id=%s", (b,)).fetchone()["is_demo"]
    last = conn.execute("SELECT result FROM calculations WHERE version_id=%s AND kind='tema' AND run_id IS NULL "
                        "ORDER BY created_at DESC, id DESC LIMIT 1", (v["id"],)).fetchone()
    new = json.loads(jdump(res))
    if last and last["result"] == new:
        return None
    return str(conn.execute(
        "INSERT INTO calculations (business_id, product_id, version_id, run_id, kind, origin, result) "
        "VALUES (%s,%s,%s,NULL,'tema',%s,%s::jsonb) RETURNING id",
        (b, p, v["id"], "Data Demo" if demo else "Data Aktual", jdump(res))).fetchone()["id"])
