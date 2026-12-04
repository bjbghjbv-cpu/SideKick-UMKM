"""F13 Ringkasan Harian: up to three priority actions for one business, read from results that are already stored.

Deterministic and model-free: Reporting/Critic reviewed the recommendations and interpretations when they were stored, and
the review themes, forecasts and plans are Python calculations. Nothing here is recomputed or written. Evidence that was
replaced by newer data is dropped through the same `current` flag `refs.resolve` gives the Critic (superseded rules).

shortcut: one plan per product (the newest current one, whatever its variant) and one action per source kind per product;
ranking is a fixed weight per kind. Upgrade to per-variant plans and learned ranking when owners have many variants.
"""
import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from .plans import require_pro
from . import feedback, opsdata as od, refs, sales, store  # noqa: F401

MAX_ACTIONS = 3
ORIGIN_ORDER = ["Data Aktual", "Simulasi AI", "Data Demo", "Asumsi pemilik"]
KINDS = ("rekomendasi", "ulasan", "prakiraan", "skenario")   # "rencana" retired in V1: the owner no longer enters stock
TARGET = {"rekomendasi": "rekomendasi", "ulasan": "ulasan", "prakiraan": "penjualan", "skenario": "simulasi"}
WEIGHT = {"rekomendasi": 80, "ulasan": 70, "skenario": 50, "prakiraan": 30}
STORED = "Hitungan tersimpan"       # a Python calculation: nothing for Reporting/Critic to interpret


def _unit(u: str | None) -> str:
    return re.sub(r"^per\s+", "", (u or "").strip())


_MEASURED = {"kg", "g", "gram", "l", "liter", "ml", "m", "meter", "cm"}


def qty(x, unit: str | None = None) -> str:
    """Quantity as Indonesian text: countable goods round to whole units, measured units keep a decimal comma ('31,76')."""
    d = _d(x)
    if d is None:
        return "" if x is None else str(x)
    if _unit(unit).lower() in _MEASURED:
        t = format(d.quantize(Decimal("0.01")).normalize(), "f")
        return t.replace(".", ",")
    return format(d.quantize(Decimal(1), rounding="ROUND_HALF_UP"), "f")


_BLN = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"]


def _tgl(iso) -> str:
    d = date.fromisoformat(str(iso))
    return f"{d.day} {_BLN[d.month - 1]} {d.year}"


def _d(x) -> Decimal | None:
    try:
        return Decimal(str(x))
    except (InvalidOperation, ValueError):
        return None


def _origins(*vals) -> list[str]:
    got = {v for x in vals for v in str(x or "").split(" / ")}
    return [o for o in ORIGIN_ORDER if o in got]


def _act(kind, subject_id, prod, ver, title, reason, origins, refs_, status, at) -> dict:
    return {"id": f"{kind}:{subject_id}", "kind": kind, "subject_id": str(subject_id), "product_id": str(prod["id"]),
            "product_name": ver["name"], "version_id": str(ver["id"]), "version_no": ver["version_no"], "title": title,
            "reason": reason, "origins": origins, "refs": [{"type": t, "id": str(i)} for t, i in refs_][:8],
            "target": TARGET[kind], "review": {"status": status}, "period": None, "decision": None,
            "_w": WEIGHT[kind], "_at": at}


def _verdict(conn, run_id) -> str | None:
    r = conn.execute("SELECT verdict FROM reviews WHERE rec_run_id=%s AND status='selesai' ORDER BY attempt DESC LIMIT 1",
                     (run_id,)).fetchone()
    return r and r["verdict"]


def _published(conn, col: str, subject_id):
    run = conn.execute(f"SELECT * FROM recommendation_runs WHERE {col}=%s AND status='diterbitkan' "
                       "ORDER BY created_at DESC, id DESC LIMIT 1", (subject_id,)).fetchone()
    rec = run and conn.execute("SELECT * FROM recommendations WHERE rec_run_id=%s AND stage='diterbitkan'", (run["id"],)).fetchone()
    return (run, rec) if rec else (None, None)


def _recommendation(conn, b, prod, ver):
    run = conn.execute("SELECT * FROM recommendation_runs WHERE version_id=%s AND status='diterbitkan' AND scenario_id IS NULL "
                       "AND plan_id IS NULL ORDER BY created_at DESC, id DESC LIMIT 1", (ver["id"],)).fetchone()
    rec = run and conn.execute("SELECT * FROM recommendations WHERE rec_run_id=%s AND stage='diterbitkan'", (run["id"],)).fetchone()
    verdict = rec and _verdict(conn, run["id"])
    if not rec or not verdict:
        return None
    cited = conn.execute("SELECT DISTINCT ref_type, ref_id FROM recommendation_refs WHERE recommendation_id=%s "
                         "ORDER BY ref_type, ref_id", (rec["id"],)).fetchall()
    got = [refs.resolve(conn, b, r["ref_type"], str(r["ref_id"])) for r in cited]
    # one replaced source (a retest, a newer criterion) makes the recommendation's basis stale: not shown
    if not got or any(g is None or not g["current"] for g in got):
        return None
    acts = rec["actions"] or []
    title = f"Tinjau rekomendasi: {acts[0]}" if acts and isinstance(acts[0], str) else f"Tinjau rekomendasi untuk {ver['name']}"
    return _act("rekomendasi", run["id"], prod, ver, title, rec["summary"], _origins(*(g["origin"] for g in got)),
                [(g["type"], g["id"]) for g in got], verdict, run["created_at"])


def _themes(conn, prod, ver):
    p = prod["id"]
    calc = conn.execute("SELECT id, created_at, origin, result FROM calculations WHERE version_id=%s AND kind='tema' AND run_id IS NULL "
                        "ORDER BY created_at DESC, id DESC LIMIT 1", (ver["id"],)).fetchone()
    if not calc or feedback.themes_stale(conn, p, calc["result"]) or not calc["result"].get("priorities"):
        return None
    res, top = calc["result"], calc["result"]["priorities"][0]
    quoted = [("ulasan", q["review_id"]) for q in top.get("quotes", [])]
    cs = feedback.critic_state(conn, ver["id"], top["theme"])
    status = f"Ditinjau Critic: {cs['final_verdict']}" if cs and cs.get("final_verdict") else STORED
    a, z = res["period"]
    reason = (f"{top['unique_reviews']} dari {res['unique_total']} ulasan unik menyebut \"{top['theme']}\" "
              f"(dampak: {top['impact']}), periode {_tgl(a)} sampai {_tgl(z)}.")
    act = _act("ulasan", calc["id"], prod, ver, f"Perbaiki keluhan \"{top['theme']}\"", reason, _origins(calc["origin"]),
               [("hitungan", calc["id"]), *quoted], status, calc["created_at"])
    act["period"] = {"start": a, "end": z}
    act["_w"] += 10 if top["impact"] == "tinggi" else 0
    return act


def _forecast(conn, b, prod, ver, today: date):
    """Only a spike hint (sales.summarize) is an action; the owner no longer enters stock, so there is no production or
    purchase plan here. It cites the newest current stored forecast; without one, or without a hint, there is no action."""
    for row in conn.execute("SELECT id, product_variant_id FROM sales_forecasts WHERE product_id=%s ORDER BY created_at DESC, id DESC",
                            (prod["id"],)).fetchall():
        g = refs.resolve(conn, b, "prakiraan", str(row["id"]))
        if not g or not g["current"]:
            continue
        cal, _ = od.calendar(conn, prod["id"], row["product_variant_id"] and str(row["product_variant_id"]))
        f = sales.forecast_week(cal, ver["unit"], today) if cal else None
        s = f and f.summary
        if not s or not s["suggestion"]:
            return None
        u = _unit(ver["unit"]) or ver["unit"]
        reason = (f"Prediksi 7 hari {qty(s['total'], u)} {u} ({_tgl(s['period']['from'])}–{_tgl(s['period']['to'])}); puncak {s['peak']['weekday']} "
                  f"{_tgl(s['peak']['date'])}; data sampai {_tgl(s['last_sale_date'])}, metode {f.method}.")
        return _act("prakiraan", row["id"], prod, ver, s["suggestion"], reason, _origins(g["origin"]),
                    [("prakiraan", row["id"])], STORED, g["date"])
    return None


def _scenario(conn, b, prod, ver):
    for row in conn.execute("SELECT s.id FROM whatif_scenarios s WHERE s.product_id=%s AND NOT EXISTS "
                            "(SELECT 1 FROM whatif_scenarios c WHERE c.parent_id=s.id) ORDER BY s.created_at DESC, s.id DESC",
                            (prod["id"],)).fetchall():
        g = refs.resolve(conn, b, "skenario", str(row["id"]))
        run, rec = _published(conn, "scenario_id", row["id"])
        verdict = run and _verdict(conn, run["id"])
        if not g or not g["current"] or not verdict:
            continue
        claims = rec["claims"] or []
        reason = claims[0]["text"] if claims and claims[0].get("text") else rec["summary"]
        return _act("skenario", row["id"], prod, ver, f"Tinjau skenario harga {ver['name']}", reason, ["Asumsi pemilik"],
                    [("skenario", row["id"])], verdict, g["date"])
    return None


def _local_date(ts: datetime, tz: str) -> date:
    return ts.astimezone(ZoneInfo(tz)).date()


def candidates(conn, business_id: str, today: date | None = None) -> dict:
    """Every supported action (ranked, uncapped) plus the business context. `today` defaults to the business's local day."""
    b = str(business_id)
    biz = conn.execute("SELECT name, timezone FROM businesses WHERE id=%s", (b,)).fetchone()
    today = today or store.local_day(biz["timezone"])[0]
    prods = conn.execute("SELECT id FROM products WHERE business_id=%s AND deleted_at IS NULL ORDER BY created_at, id", (b,)).fetchall()
    found = []
    for prod in prods:
        ver = conn.execute("SELECT * FROM product_versions WHERE product_id=%s AND deleted_at IS NULL ORDER BY version_no DESC LIMIT 1", (prod["id"],)).fetchone()
        if not ver:
            continue
        found += [x for x in (_recommendation(conn, b, prod, ver), _themes(conn, prod, ver), _scenario(conn, b, prod, ver),
                              _forecast(conn, b, prod, ver, today)) if x]
    latest = {r["action_key"]: r for r in conn.execute(
        "SELECT DISTINCT ON (action_key) * FROM daily_action_decisions WHERE business_id=%s AND action_key = ANY(%s) "
        "ORDER BY action_key, created_at DESC, id DESC", (b, [x["id"] for x in found])).fetchall()}
    for x in found:
        d = latest.get(x["id"])
        if d and d["decision"] == "ditunda" and _local_date(d["created_at"], biz["timezone"]) < today:
            d = None             # postponed yesterday: open again today
        x["decision"] = d and {"decision": d["decision"], "note": d["note"], "decided_at": d["created_at"]}
    found.sort(key=lambda x: (x["decision"] is not None, -x["_w"], -x["_at"].timestamp() if x["_at"] else 0, x["id"]))
    return {"actions": found, "products": len(prods), "date": today, "timezone": biz["timezone"], "business_name": biz["name"]}


def build(conn, business_id: str, today: date | None = None) -> dict:
    c = candidates(conn, business_id, today)
    acts = [{k: v for k, v in x.items() if not k.startswith("_")} for x in c["actions"][:MAX_ACTIONS]]
    nxt = None
    if not acts:
        nxt = ({"target": "produk", "text": "Tambahkan produk pertama Anda untuk mulai menguji."} if not c["products"] else
               {"target": "ulasan", "text": "Belum ada hasil tersimpan yang bisa dijadikan tindakan. Impor ulasan atau data penjualan, "
                                           "atau jalankan analisis persona; ringkasan terisi setelah hasilnya tersimpan."})
    return {"date": str(c["date"]), "timezone": c["timezone"], "count": len(acts), "empty": not acts, "next": nxt, "actions": acts}


# ---- routes ------------------------------------------------------------------------------------------------
import hashlib  # noqa: E402

from fastapi import Depends, FastAPI, Header, HTTPException, Response  # noqa: E402
from pydantic import BaseModel, ConfigDict, Field  # noqa: E402


def _err(status: int, message: str, **extra) -> HTTPException:
    return HTTPException(status, {"message": message, **extra})


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: str = Field(pattern="^(diterima|ditunda|ditolak)$")
    note: str | None = Field(default=None, max_length=500)


class PrefsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    notifications_enabled: bool


def _decision_out(r: dict) -> dict:
    return {"decision_id": str(r["id"]), "action_id": r["action_key"], "product_id": str(r["product_id"]),
            "version_id": r["version_id"] and str(r["version_id"]), "decision": r["decision"], "note": r["note"],
            "created_at": r["created_at"]}


def mount_daily(app: FastAPI, *, authed, require_member, **_):
    @app.get("/businesses/{b}/daily-summary")
    def daily_summary(b: str, ctx=Depends(authed)):
        require_member(ctx, b)
        require_pro(ctx.conn, b, "ringkasan_harian")
        return build(ctx.conn, b)

    @app.post("/businesses/{b}/daily-actions/{action_id}/decision", status_code=201)
    def decide(b: str, action_id: str, body: DecisionIn, response: Response,
               idempotency_key: str | None = Header(None, max_length=100), ctx=Depends(authed)):
        require_member(ctx, b)
        require_pro(ctx.conn, b, "ringkasan_harian")
        c = ctx.conn
        h = hashlib.sha256(f"{b}|{action_id}|{body.decision}|{body.note or ''}".encode()).hexdigest()
        if idempotency_key:
            old = c.execute("SELECT * FROM daily_action_decisions WHERE business_id=%s AND idempotency_key=%s",
                            (b, idempotency_key)).fetchone()
            if old:
                if old["idempotency_hash"] != h:
                    raise _err(409, "Kunci ini sudah dipakai untuk keputusan lain.", code="idempotency_mismatch")
                response.status_code = 200
                return _decision_out(old)
        # the product and version come from the stored subject of an action that is shown today, never from the client
        act = next((x for x in candidates(c, b)["actions"] if x["id"] == action_id), None)
        if not act:
            raise _err(404, "Tindakan tidak ditemukan atau sudah tidak berlaku.")
        row = c.execute(
            "INSERT INTO daily_action_decisions (business_id, product_id, version_id, action_key, kind, subject_id, decision, note, "
            "idempotency_key, idempotency_hash, decided_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
            (b, act["product_id"], act["version_id"], act["id"], act["kind"], act["subject_id"], body.decision, body.note,
             idempotency_key, idempotency_key and h, ctx.user_id)).fetchone()
        return _decision_out(row)

    @app.put("/me/preferences")
    def set_prefs(body: PrefsIn, ctx=Depends(authed)):
        ctx.conn.execute("UPDATE users SET notifications_enabled=%s WHERE id=%s", (body.notifications_enabled, ctx.user_id))
        return {"notifications_enabled": body.notifications_enabled}
