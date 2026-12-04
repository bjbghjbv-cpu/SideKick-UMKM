"""V2 routes: "Tanya Data Usaha" under /businesses/{b}/products/{p}/data-chat.

Order per question: access (every request) -> deterministic period/intent -> evidence built in Python, scoped by
business + product + period -> sentences with figures (backend) -> the model only explains, and Python validates it.
A failing model never takes the numbers away. Persona simulations are never evidence here.
"""
import hashlib
import json
import logging
import uuid
from datetime import date, timedelta
from decimal import Decimal

import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from typing import Annotated

from . import datachat as dc
from . import opsdata as od
from . import sales, store
from .config import Settings
from .providers import ProviderError, select_provider
from .roles import ContractError

log = logging.getLogger("sidekick.datachat")
MAX_QUOTES, MAX_ROWS = 5, 20


def _err(status: int, message: str, **extra) -> HTTPException:
    return HTTPException(status, {"message": message, **extra})


def _uuid(x: str) -> str:
    try:
        return str(uuid.UUID(x))
    except ValueError:
        raise _err(404, "Pesan tidak ditemukan.") from None


class PeriodIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    from_: date = Field(alias="from")
    to: date


class MessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    period: PeriodIn | None = None


def mount_datachat(app: FastAPI, *, pool, authed, require_member, product_path, lock, settings: Settings,
                   provider_overrides: dict | None = None):
    def pbase(ctx, b, p):
        product_path(ctx, b, p)     # membership (403) and product-in-business (404), on EVERY request
        return ctx.conn

    def rebind(ctx):
        ctx.conn.execute("SELECT set_config('app.user_id', %s, true)", (ctx.user_id,))

    def biz(c, b):
        return c.execute("SELECT b.is_demo, b.timezone, e.chat_daily_limit FROM businesses b JOIN entitlements e "
                         "ON e.business_id=b.id WHERE b.id=%s", (b,)).fetchone()

    def quota(c, b, info):
        day, reset = store.local_day(info["timezone"])
        row = c.execute("SELECT used FROM chat_usage WHERE business_id=%s AND usage_date=%s", (b, day)).fetchone()
        used, lim = (row["used"] if row else 0), info["chat_daily_limit"]
        return {"limit": lim, "used": used, "remaining": None if lim is None else max(lim - used, 0),
                "reset_at": reset.isoformat(), "timezone": info["timezone"]}

    # ---- evidence (all reads are scoped by business_id + product_id + period) -------------------------
    def days_of(c, p, a: date, z: date) -> list[sales.Day]:
        """Product-level calendar (all variants summed per day) with the V1 correction rule via od.COUNTED."""
        rows = [sales.Sale(day=r["sold_on"], units=r["units"], stockout=r["stockout"], zero_confirmed=r["zero_confirmed"])
                for r in c.execute(f"SELECT sold_on, units, stockout, zero_confirmed FROM transactions t WHERE product_id=%s "
                                   f"AND sold_on BETWEEN %s AND %s AND {od.COUNTED}", (p, a, z))]
        rows += [sales.Sale(day=r["d"], units=None, stockout=True) for r in c.execute(
            "SELECT (measured_at AT TIME ZONE 'UTC')::date AS d FROM stock_snapshots WHERE product_id=%s AND stockout "
            "AND (measured_at AT TIME ZONE 'UTC')::date BETWEEN %s AND %s", (p, a, z))]
        return sales.build_calendar(rows, a, z, variant_id="")

    def summary(cal: list[sales.Day], a: date, z: date) -> dict:
        S = sales.DayStatus
        rec = [x for x in cal if x.status != S.MISSING]
        return {"from": str(a), "to": str(z), "days": len(cal), "recorded_days": len(rec),
                "missing_days": len(cal) - len(rec), "zero_days": sum(x.status == S.ZERO for x in cal),
                "stockout_days": sum(x.status == S.STOCKOUT for x in cal),
                "complete": all(x.status in (S.SOLD, S.ZERO) for x in cal),
                "total": od.plain(sum((x.units or Decimal(0) for x in cal), Decimal(0))) if rec else None}

    def day_rows(cal):
        return [{"date": str(x.day), "status": x.status.value, "units": od.plain(x.units)} for x in cal]

    def sales_facts(c, p, a, z):
        cal = days_of(c, p, a, z)
        n = (z - a).days + 1
        pa, pz = a - timedelta(days=n), a - timedelta(days=1)
        pcal = days_of(c, p, pa, pz)
        s, q = summary(cal, a, z), summary(pcal, pa, pz)
        s["previous"], s["change_units"], s["change_pct"] = q, None, None
        if s["complete"] and q["complete"]:      # V1 rule: no change figure on gaps, no percent on a zero base
            ch = Decimal(s["total"]) - Decimal(q["total"])
            s["change_units"] = od.plain(ch)
            if Decimal(q["total"]) > 0:
                s["change_pct"] = str(round(ch / Decimal(q["total"]) * 100, 1))
        return s, cal, pcal

    def review_facts(c, b, p, a, z):
        rows = c.execute("SELECT id, reviewed_on, source, role, body, reason_not_buying FROM customer_reviews WHERE business_id=%s "
                         "AND product_id=%s AND reviewed_on BETWEEN %s AND %s ORDER BY reviewed_on DESC, created_at DESC, id",
                         (b, p, a, z)).fetchall()
        ids = [r["id"] for r in rows]
        done = c.execute("SELECT count(DISTINCT i.review_id) AS n FROM review_analysis_items i JOIN review_analyses an "
                         "ON an.id=i.analysis_id AND an.status='selesai' WHERE i.review_id = ANY(%s::uuid[])", (ids,)).fetchone()["n"]
        th = c.execute(
            "SELECT t.name, count(DISTINCT x.review_id) AS n FROM review_theme_assignments x JOIN review_themes t ON t.id=x.theme_id "
            "WHERE x.review_id = ANY(%s::uuid[]) AND x.analysis_id = (SELECT i.analysis_id FROM review_analysis_items i "
            "JOIN review_analyses an ON an.id=i.analysis_id WHERE i.review_id=x.review_id AND an.status='selesai' "
            "ORDER BY an.created_at DESC, an.id DESC LIMIT 1) GROUP BY t.name ORDER BY n DESC, t.name", (ids,)).fetchall()
        return {"count": len(rows), "analyzed": done, "themes": [{"theme": t["name"], "count": t["n"]} for t in th] if done else None}, rows

    def variant_facts(c, p, a, z):
        rows = c.execute(f"SELECT pv.name, sum(t.units) AS u FROM transactions t LEFT JOIN product_variants pv ON pv.id=t.product_variant_id "
                         f"WHERE t.product_id=%s AND t.sold_on BETWEEN %s AND %s AND {od.COUNTED} GROUP BY pv.name", (p, a, z)).fetchall()
        named = sorted(((r["name"], r["u"]) for r in rows if r["name"]), key=lambda x: (-x[1], x[0]))
        if named:
            un = next((r["u"] for r in rows if not r["name"]), None)
            return {"rows": [{"name": n, "units": od.plain(u)} for n, u in named], "unspecified": un and od.plain(un), "limit": None}
        ever = c.execute("SELECT 1 FROM transactions WHERE product_id=%s AND product_variant_id IS NOT NULL LIMIT 1", (p,)).fetchone()
        return {"rows": [], "unspecified": None,
                "limit": "Tidak ada penjualan per varian pada periode ini." if ever else dc.NO_VARIANT}

    def build(c, b, p, info, intent, period, today, unit_raw):
        """-> (facts, refs[with rows], quotes). `refs` carry their rows (snapshot); responses strip them."""
        # a forecast has not happened yet: never "Data Aktual" (demo business stays "Data Demo")
        unit, origin = dc.unit_label(unit_raw), "Data Demo" if info["is_demo"] else "Perkiraan" if intent == "prediksi" else "Data Aktual"
        facts = {"intent": intent, "origin": origin, "unit": unit}
        refs, quotes = [], []

        def ref(kind, label, per, rows, **x):
            refs.append({"n": len(refs) + 1, "id": f"r{len(refs) + 1}", "kind": kind, "label": label, "origin": origin,
                         "period": per, "rows": rows, **x})

        if intent == "prediksi":
            cal, _ = od.calendar(c, p, None)
            fc = sales.forecast_week(cal, unit_raw, today)
            vals = [{"date": str(d), "units": str(v)} for d, v in od.demand_values(fc)]
            facts["forecast"] = {"available": fc.available, "reason": fc.reason, "note": fc.note, "method": fc.method,
                                 "summary": fc.summary, "values": vals}
            if fc.available:
                sm = fc.summary["period"]
                facts["period"] = {"from": sm["from"], "to": sm["to"], "days": 7}
                ref("prediksi", f"Prediksi · {dc.fmt_range(sm['from'], sm['to'], today)}", sm, vals, basis=day_rows(cal[-30:]))
            else:
                facts["period"] = {"from": str(today + timedelta(days=1)), "to": str(today + timedelta(days=7)), "days": 7}
            return facts, refs, quotes
        a, z = period
        facts["period"] = {"from": str(a), "to": str(z), "days": (z - a).days + 1}
        per = {"from": str(a), "to": str(z)}
        if intent in ("ulasan", "kenapa"):
            facts["reviews"], rows = review_facts(c, b, p, a, z)
            if rows:
                shown = [{"id": str(r["id"]), "date": str(r["reviewed_on"]), "source": r["source"], "role": r["role"],
                          "text": r["body"], "reason_not_buying": r["reason_not_buying"]} for r in rows[:MAX_ROWS]]
                ref("ulasan", f"{len(rows)} ulasan pelanggan", per, shown, count=len(rows))
                quotes = [{"n": len(refs), "review_id": x["id"], "date": x["date"], "text": x["text"] or x["reason_not_buying"] or "",
                           **({"petunjuk": True} if intent == "kenapa" else {})}
                          for x in shown[:3 if intent == "kenapa" else MAX_QUOTES]]
        if intent == "varian":
            facts["variants"] = variant_facts(c, p, a, z)
            if facts["variants"]["rows"]:
                ref("varian", f"Penjualan per varian · {dc.fmt_range(a, z, today)}", per, facts["variants"]["rows"])
        if intent in ("total", "perbandingan", "lain", "kenapa"):
            s, cal, pcal = sales_facts(c, p, a, z)
            facts["sales"] = s
            ref("penjualan", f"Penjualan harian · {dc.fmt_range(a, z, today)}", per, day_rows(cal))
            if s["previous"]["recorded_days"]:
                q = s["previous"]
                ref("penjualan", f"Penjualan harian · {dc.fmt_range(q['from'], q['to'], today)}", {"from": q["from"], "to": q["to"]}, day_rows(pcal))
        return facts, refs, quotes

    # ---- model step -------------------------------------------------------------------------------
    def model_payload(question, facts, refs, quotes):
        data = {"intent": facts["intent"], "periode": {"dari": facts["period"]["from"], "sampai": facts["period"]["to"]},
                "satuan": facts["unit"], "asal": facts["origin"], "kalimat_angka": facts["sentences"],
                "fakta": {k: v for k, v in facts.items() if k in ("sales", "forecast", "variants", "reviews")},
                "bukti": [{"id": r["id"], "jenis": r["kind"], "label": r["label"]} for r in refs],
                "kutipan": [{"ref": f"r{q['n']}", "tanggal": q["date"], "teks": q["text"]} for q in quotes]}
        return dc.DataChatInput(pertanyaan=question, data=data)

    def explain_model(info, question, facts, refs, quotes):
        """-> ({"explanation","ref_ids","dropped","dropped_refs"}, None) or (None, technical reason for the log)."""
        provider, refusal = select_provider(settings, is_demo=info["is_demo"], requested=None, overrides=provider_overrides)
        if provider is None:
            return None, refusal or "provider tidak tersedia"
        try:
            res = provider.data_chat(model_payload(question, facts, refs, quotes))
            out = dc.parse_out(res.data)
        except ProviderError as e:
            return None, e.reason
        except ContractError as e:
            return None, "keluaran model ditolak: " + "; ".join(e.problems[:3])
        except Exception:
            log.exception("data chat model call failed unexpectedly")
            return None, "galat tak terduga"
        ids = {r["id"] for r in refs}
        keep = [i for i in dict.fromkeys(out.ref_ids) if i in ids]
        text, dropped = dc.validate_explanation(out.explanation, dc.build_allowed(facts),
                                                why=facts["intent"] == "kenapa")
        if not text:
            return None, f"semua kalimat penjelasan ditolak validasi ({dropped})"
        return {"explanation": text, "ref_ids": keep, "dropped": dropped, "dropped_refs": len(out.ref_ids) - len(keep)}, None

    # ---- output -----------------------------------------------------------------------------------
    def head(r):
        return {k: v for k, v in r.items() if k not in ("rows", "basis")} | {"rows_count": len(r["rows"])}

    QUOTA_DOWN = "Penjelasan AI belum tersedia: kuota hari ini habis"

    def reply_of(row, child=None):
        f, ai = row["facts"], None
        ai = (child and child["facts"].get("ai")) or f.get("ai")
        status = "ok" if ai else row["ai_status"]
        return {"message_id": str(row["id"]), "seq": row["seq"], "role": "assistant", "kind": "jawaban", "content": row["content"],
                "created_at": row["created_at"], "intent": f["intent"], "period": f.get("period") and {k: f["period"][k] for k in ("from", "to")},
                "origin": f["origin"], "label": f["origin"], "facts": {k: v for k, v in f.items() if k not in ("ai", "quotes", "quota_reset_at")},
                "refs": [head(r) for r in row["refs"]], "quotes": f.get("quotes", []), "empty": f.get("empty", False),
                "action": f.get("action"), "ai_status": status,
                "ai_message": (QUOTA_DOWN if f.get("quota_reset_at") else dc.AI_DOWN) if status == "gagal" else None,
                "reset_at": f.get("quota_reset_at") if status == "gagal" else None,
                "explanation": ai and ai["explanation"], "explanation_refs": ai and [int(i[1:]) for i in ai["ref_ids"]],
                "ai_dropped": (ai or {}).get("dropped", 0)}

    def insert(c, b, p, uid, **v):
        cols = ["business_id", "product_id", "created_by", *v]
        return c.execute(f"INSERT INTO data_chat_messages ({','.join(cols)}) VALUES ({','.join(['%s'] * len(cols))}) RETURNING *",
                         [b, p, uid, *[x for x in v.values()]]).fetchone()

    def J(o):
        return psycopg.types.json.Jsonb(o, dumps=lambda x: json.dumps(x, ensure_ascii=False, default=str))

    def replay(c, b, info, q, response):
        a = c.execute("SELECT * FROM data_chat_messages WHERE parent_id=%s AND kind='jawaban'", (q["id"],)).fetchone()
        ch = c.execute("SELECT * FROM data_chat_messages WHERE parent_id=%s AND kind='penjelasan'", (a["id"],)).fetchone()
        response.status_code = 200
        return {"replayed": True, "user_message": user_out(q), "reply": reply_of(a, ch), "quota": quota(c, b, info),
                "provider_called": False}

    def user_out(r):
        return {"message_id": str(r["id"]), "seq": r["seq"], "role": "user", "kind": "pertanyaan", "content": r["content"],
                "created_at": r["created_at"]}

    # ---- routes -----------------------------------------------------------------------------------
    base = "/businesses/{b}/products/{p}/data-chat"

    @app.get(base)
    def history(b: str, p: str, ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        rows = c.execute("SELECT * FROM data_chat_messages WHERE business_id=%s AND product_id=%s ORDER BY seq", (b, p)).fetchall()
        kids = {r["parent_id"]: r for r in rows if r["kind"] == "penjelasan"}   # newest wins (rows are ordered by seq)
        out = [user_out(r) if r["kind"] == "pertanyaan" else reply_of(r, kids.get(r["id"]))
               for r in rows if r["kind"] != "penjelasan"]
        return {"messages": out, "quota": quota(c, b, biz(c, b))}

    @app.post(base + "/messages", status_code=201)
    def ask(b: str, p: str, body: MessageIn, response: Response,
            idempotency_key: str | None = Header(None, max_length=100), ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        info = biz(c, b)
        cp = body.period and (body.period.from_, body.period.to)
        idem = hashlib.sha256(f"{p}|{body.message}|{cp}".encode()).hexdigest()
        if idempotency_key:      # replay: the stored pair, no model call, no second message, no second quota unit
            old = c.execute("SELECT * FROM data_chat_messages WHERE business_id=%s AND idempotency_key=%s", (b, idempotency_key)).fetchone()
            if old:
                if old["idempotency_hash"] != idem or str(old["product_id"]) != p:
                    raise _err(409, "Kunci ini sudah dipakai untuk pesan lain.", code="idempotency_mismatch")
                return replay(c, b, info, old, response)
        today = store.local_day(info["timezone"])[0]
        try:
            named = dc.parse_period(body.message, today)
            if cp:
                _ = dc._span(*cp)
        except dc.PeriodError as e:
            raise HTTPException(422, {"errors": [{"field": "message", "message": str(e)}], "message": str(e)}) from None
        intent = dc.classify(body.message)
        unit_raw = c.execute("SELECT unit FROM product_versions WHERE product_id=%s AND deleted_at IS NULL ORDER BY version_no DESC LIMIT 1",
                             (p,)).fetchone()["unit"]
        rng = od.data_range(c, p)
        empty = rng is None and intent != "ulasan"
        period = named or cp or ((rng[1] - timedelta(days=6), rng[1]) if rng else (today - timedelta(days=6), today))
        if empty:
            facts = {"intent": intent, "origin": "Data Demo" if info["is_demo"] else "Data Aktual", "unit": dc.unit_label(unit_raw),
                     "period": {"from": str(period[0]), "to": str(period[1]), "days": (period[1] - period[0]).days + 1},
                     "empty": True, "action": "unggah_penjualan"}
            refs, quotes = [], []
            facts["sentences"] = [dc.NO_SALES]
        else:
            facts, refs, quotes = build(c, b, p, info, intent, period, today, unit_raw)
            facts["sentences"] = dc.sentences(facts, today)
        if quotes:
            facts["quotes"] = quotes
        content = " ".join(facts["sentences"])
        ai, status, reserved, day = None, "tidak_perlu", False, store.local_day(info["timezone"])[0]
        if refs:
            ok, reset = store.reserve_chat(c, b, info["chat_daily_limit"], info["timezone"])
            if not ok:      # the numbers are still answered and stored; only the model explanation is withheld
                status = "gagal"
                facts["quota_reset_at"] = reset.isoformat()
            else:
                reserved = info["chat_daily_limit"] is not None
                c.commit()    # the reservation is durable and no connection is held during the model call
                ai, why = explain_model(info, body.message, facts, refs, quotes)
                rebind(ctx)
                status = "ok" if ai else "gagal"
                if not ai:
                    log.warning("data chat explanation failed (product %s): %s", p, why[:300])   # no message text, no keys
                    if reserved:
                        store.release_chat(c, b, info["timezone"], day)   # a failed model call never consumes quota
                        c.commit()
                        rebind(ctx)
                else:
                    facts["ai"] = ai
        try:
            q = insert(c, b, p, ctx.user_id, role="user", kind="pertanyaan", content=body.message, period_from=period[0],
                       period_to=period[1], idempotency_key=idempotency_key, idempotency_hash=idempotency_key and idem)
            a = insert(c, b, p, ctx.user_id, role="assistant", kind="jawaban", parent_id=q["id"], content=content,
                       period_from=period[0], period_to=period[1], facts=J(facts), refs=J(refs), ai_status=status)
        except Exception as e:
            c.rollback()
            rebind(ctx)
            twin = isinstance(e, psycopg.errors.UniqueViolation) and idempotency_key and c.execute(
                "SELECT * FROM data_chat_messages WHERE business_id=%s AND idempotency_key=%s", (b, idempotency_key)).fetchone()
            if reserved and ai:
                store.release_chat(c, b, info["timezone"], day)
                c.commit()
                rebind(ctx)
            if twin:
                return replay(c, b, info, twin, response)
            log.exception("storing the data chat turn failed")
            raise _err(500, "Jawaban tidak dapat disimpan. Coba lagi.") from None
        return {"replayed": False, "user_message": user_out(q), "reply": reply_of(a), "quota": quota(c, b, info),
                "provider_called": bool(refs)}

    def answer_row(c, b, p, mid):
        r = c.execute("SELECT * FROM data_chat_messages WHERE id=%s AND business_id=%s AND product_id=%s AND kind='jawaban'",
                      (_uuid(mid), b, p)).fetchone()
        if not r:
            raise _err(404, "Pesan tidak ditemukan.")
        return r

    @app.post(base + "/messages/{mid}/explain")
    def explain(b: str, p: str, mid: str, ctx=Depends(authed)):
        """Retry only the model part from the STORED facts and refs of this message: nothing is recomputed."""
        c = pbase(ctx, b, p)
        info = biz(c, b)
        a = answer_row(c, b, p, mid)
        kid = c.execute("SELECT * FROM data_chat_messages WHERE parent_id=%s AND kind='penjelasan'", (a["id"],)).fetchone()
        if kid or a["ai_status"] != "gagal":    # already explained, or this answer never needed the model
            return {"reply": reply_of(a, kid), "quota": quota(c, b, info), "provider_called": False}
        q = c.execute("SELECT content FROM data_chat_messages WHERE id=%s", (a["parent_id"],)).fetchone()
        facts, refs = a["facts"], a["refs"]
        ok, reset = store.reserve_chat(c, b, info["chat_daily_limit"], info["timezone"])   # a retry that works is one answered question
        if not ok:
            raise _err(429, "Batas pertanyaan hari ini sudah tercapai. Coba lagi setelah waktu reset.", code="chat_quota",
                       limit=info["chat_daily_limit"], reset_at=reset.isoformat(), timezone=info["timezone"])
        day = store.local_day(info["timezone"])[0]
        c.commit()
        ai, why = explain_model(info, q["content"], facts, refs, facts.get("quotes", []))
        rebind(ctx)
        kid = None
        if ai:
            try:
                kid = insert(c, b, p, ctx.user_id, role="assistant", kind="penjelasan", parent_id=a["id"], content=ai["explanation"],
                             facts=J({"ai": ai}), ai_status="ok")
            except psycopg.errors.UniqueViolation:     # a concurrent retry stored its explanation first
                c.rollback()
                rebind(ctx)
                kid = c.execute("SELECT * FROM data_chat_messages WHERE parent_id=%s AND kind='penjelasan'", (a["id"],)).fetchone()
                ai = None
        if not kid or not ai:
            if why:
                log.warning("data chat explain failed (product %s): %s", p, why[:300])
            if info["chat_daily_limit"] is not None:
                store.release_chat(c, b, info["timezone"], day)
            c.commit()
            rebind(ctx)
        return {"reply": reply_of(a, kid), "quota": quota(c, b, info), "provider_called": True}

    @app.get(base + "/messages/{mid}/refs/{n}")
    def open_ref(b: str, p: str, mid: str, n: int, ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        a = answer_row(c, b, p, mid)
        if not 1 <= n <= len(a["refs"]):
            raise _err(404, "Rujukan tidak ditemukan.")
        return {**a["refs"][n - 1], "message_id": str(a["id"]), "snapshot_at": a["created_at"],
                "note": "Salinan data saat pertanyaan dijawab; perubahan data setelahnya tidak mengubahnya."}
