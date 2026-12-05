"""Routes for T4a: F06 recommendation chain + consultation chat, F07 criteria / real tests / readiness / retest
comparison, F13 owner decisions (record only), and the open-any-ref endpoint."""
import hashlib
import logging
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Annotated

import psycopg
from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .plans import require_pro
from . import consult_facts, ops_review, refs, retrieval, store
from . import review_core as rc
from .config import Settings
from .providers import ProviderError, select_provider
from .review_graph import RecRunner
from .review_roles import ConsultInput, REF_TYPES, validate_consult
from .roles import ContractError

log = logging.getLogger("sidekick.review")


def _err(status: int, message: str, **extra) -> HTTPException:
    return HTTPException(status, {"message": message, **extra})


def _field(field: str, message: str) -> HTTPException:
    return HTTPException(422, {"errors": [{"field": field, "message": message}]})


class CriteriaIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    min_participants: int = Field(ge=1, le=100000)
    min_interested_share: Decimal = Field(ge=0, le=1, max_digits=4, decimal_places=3)
    note: str | None = Field(default=None, max_length=500)


class TestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    observed_on: date
    participants: int = Field(ge=1, le=1000000)
    interested: int = Field(ge=0, le=1000000)
    origin: str = Field(default="Data Aktual", pattern="^(Data Aktual|Simulasi AI|Data Demo)$")
    notes: str | None = Field(default=None, max_length=1000)
    hypothesis_id: str | None = None


class RecIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str | None = Field(default=None, max_length=1000)


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    note: str | None = Field(default=None, max_length=1000)
    rec_run_id: str | None = None


class MessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


def _uuid(x: str) -> str:
    try:
        return str(uuid.UUID(x))
    except ValueError:
        raise _err(404, "Data tidak ditemukan.") from None


def mount_review(app: FastAPI, *, pool, authed, require_member, product_path, lock, settings: Settings,
                 provider_overrides: dict | None = None):
    def rebind(ctx):
        ctx.conn.execute("SELECT set_config('app.user_id', %s, true)", (ctx.user_id,))

    def version_row(ctx, b, p, n):
        product_path(ctx, b, p)
        v = ctx.conn.execute("SELECT * FROM product_versions WHERE product_id=%s AND version_no=%s "
                                "AND deleted_at IS NULL", (p, n)).fetchone()
        if not v:
            raise _err(404, "Versi tidak ditemukan.")
        return v

    def biz(ctx, b):
        return ctx.conn.execute("SELECT b.is_demo, b.timezone, e.chat_daily_limit FROM businesses b JOIN entitlements e "
                                "ON e.business_id=b.id WHERE b.id=%s", (b,)).fetchone()

    def vbase(b, p, n):
        return f"/businesses/{b}/products/{p}/versions/{n}"

    # ---- open any ref ------------------------------------------------------------------------
    @app.get("/businesses/{b}/refs/{ref_type}/{ref_id}")
    def open_ref(b: str, ref_type: str, ref_id: str, ctx=Depends(authed)):
        require_member(ctx, b)
        if ref_type not in refs.OPEN_TYPES:
            raise _err(404, "Jenis rujukan tidak dikenal.")
        g = refs.resolve(ctx.conn, b, ref_type, ref_id)
        if not g:
            raise _err(404, "Rujukan tidak ditemukan.")
        return refs.public(g)

    # ---- F07: owner criteria, real tests, readiness ------------------------------------------
    @app.post("/businesses/{b}/products/{p}/versions/{n}/criteria", status_code=201)
    def add_criteria(b: str, p: str, n: int, body: CriteriaIn, ctx=Depends(authed)):
        v = version_row(ctx, b, p, n)
        row = ctx.conn.execute(
            "INSERT INTO owner_criteria (business_id, product_id, version_id, min_participants, min_interested_share, "
            "note, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id, recorded_at",
            (b, p, v["id"], body.min_participants, body.min_interested_share, body.note, ctx.user_id)).fetchone()
        return {"criteria_id": str(row["id"]), "version_id": str(v["id"]), "recorded_at": row["recorded_at"],
                "min_participants": body.min_participants, "min_interested_share": str(body.min_interested_share),
                "readiness": rc.evaluate_readiness(ctx.conn, v, "kriteria baru")}

    @app.get("/businesses/{b}/products/{p}/versions/{n}/criteria")
    def list_criteria(b: str, p: str, n: int, ctx=Depends(authed)):
        v = version_row(ctx, b, p, n)
        rows = ctx.conn.execute("SELECT * FROM owner_criteria WHERE version_id=%s ORDER BY recorded_at DESC, id",
                                (v["id"],)).fetchall()
        return {"criteria": [{"criteria_id": str(r["id"]), "recorded_at": r["recorded_at"],
                              "min_participants": r["min_participants"],
                              "min_interested_share": str(r["min_interested_share"]), "note": r["note"],
                              "current": i == 0} for i, r in enumerate(rows)]}

    @app.post("/businesses/{b}/products/{p}/versions/{n}/real-tests", status_code=201)
    def add_test(b: str, p: str, n: int, body: TestIn, ctx=Depends(authed)):
        v = version_row(ctx, b, p, n)
        info = biz(ctx, b)
        if body.interested > body.participants:
            raise _field("interested", "Peserta yang tertarik tidak boleh melebihi jumlah peserta")
        if body.observed_on > store.local_day(info["timezone"])[0]:
            raise _field("observed_on", "Tanggal pengamatan tidak boleh di masa depan")
        if info["is_demo"] and body.origin != "Data Demo":
            raise _field("origin", "Uji pada usaha demo selalu Data Demo")
        if body.origin == "Data Demo" and not info["is_demo"]:
            raise _field("origin", "Data Demo hanya untuk usaha demo")
        hid = _uuid(body.hypothesis_id) if body.hypothesis_id else None
        try:
            row = ctx.conn.execute(
                "INSERT INTO real_tests (business_id, product_id, version_id, origin, observed_on, participants, "
                "interested, notes, hypothesis_id, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                "RETURNING id, recorded_at", (b, p, v["id"], body.origin, body.observed_on, body.participants,
                                              body.interested, body.notes, hid, ctx.user_id)).fetchone()
        except (psycopg.errors.RaiseException, psycopg.errors.ForeignKeyViolation, psycopg.errors.CheckViolation) as e:
            raise _field("body", str(e).split("\n")[0]) from None  # DB backstop of the checks above
        return {"test_id": str(row["id"]), "version_id": str(v["id"]), "origin": body.origin,
                "recorded_at": row["recorded_at"], "participants": body.participants, "interested": body.interested,
                "readiness": rc.evaluate_readiness(ctx.conn, v, "uji pasar baru")}

    @app.get("/businesses/{b}/products/{p}/versions/{n}/real-tests")
    def list_tests(b: str, p: str, n: int, ctx=Depends(authed)):
        v = version_row(ctx, b, p, n)
        rows = ctx.conn.execute("SELECT * FROM real_tests WHERE version_id=%s ORDER BY recorded_at, id", (v["id"],)).fetchall()
        return {"tests": [{"test_id": str(r["id"]), "origin": r["origin"], "observed_on": r["observed_on"],
                           "recorded_at": r["recorded_at"], "participants": r["participants"],
                           "interested": r["interested"], "notes": r["notes"],
                           **{k: x for k, x in store.stale_info(r["content_hash"], v["content_hash"]).items()
                              if k != "content_hash"}} for r in rows]}

    @app.get("/businesses/{b}/products/{p}/versions/{n}/readiness")
    def readiness(b: str, p: str, n: int, ctx=Depends(authed)):
        v = version_row(ctx, b, p, n)
        return rc.evaluate_readiness(ctx.conn, v, "pembacaan")

    @app.get("/businesses/{b}/products/{p}/versions/{n}/action-plan")
    def action_plan(b: str, p: str, n: int, ctx=Depends(authed)):
        return rc.action_plan(ctx.conn, version_row(ctx, b, p, n))

    @app.get("/businesses/{b}/products/{p}/versions/{n}/readiness/history")
    def readiness_history(b: str, p: str, n: int, ctx=Depends(authed)):
        v = version_row(ctx, b, p, n)
        rows = ctx.conn.execute("SELECT * FROM readiness_assessments WHERE version_id=%s ORDER BY assessed_at DESC, id",
                                (v["id"],)).fetchall()
        return {"assessments": [{k: (str(r[k]) if k == "id" else r[k]) for k in (
            "id", "status", "computed_status", "model_opinion", "reasons", "missing", "trigger", "previous_status",
            "downgrade_reason", "assessed_at")} for r in rows]}

    # ---- F07: retest comparison --------------------------------------------------------------
    @app.get("/businesses/{b}/products/{p}/compare")
    def compare(b: str, p: str, from_version: int, to_version: int, ctx=Depends(authed)):
        a = version_row(ctx, b, p, from_version)
        z = version_row(ctx, b, p, to_version)
        return rc.compare_versions(ctx.conn, p, a, z)

    # ---- F06: recommendation chain -----------------------------------------------------------
    rec_out = rc.rec_out

    @app.post("/businesses/{b}/products/{p}/versions/{n}/recommendations", status_code=202)
    def start_rec(b: str, p: str, n: int, body: RecIn, bg: BackgroundTasks, response: Response,
                  idempotency_key: str | None = Header(None, max_length=100), ctx=Depends(authed)):
        v = version_row(ctx, b, p, n)
        c, vid = ctx.conn, str(v["id"])
        lock(c, "rec:" + vid)
        idem = hashlib.sha256(f"{vid}|{body.question or ''}".encode()).hexdigest()
        if idempotency_key:
            old = c.execute("SELECT * FROM recommendation_runs WHERE business_id=%s AND idempotency_key=%s",
                            (b, idempotency_key)).fetchone()
            if old:
                if old["idempotency_hash"] != idem:
                    raise _err(409, "Kunci ini sudah dipakai untuk permintaan lain.", code="idempotency_mismatch")
                response.status_code = 200
                return rec_out(c, old)
        rc.close_stale(c, vid)  # a worker that died no longer blocks the version
        act = rc.active_run(c, vid)
        if act:
            response.status_code = 200  # double click: the same chain
            return rec_out(c, act, notice="Rekomendasi untuk versi ini sedang diproses." if act["mode"] != "personal"
                           else "Ada rekomendasi pribadi yang menunggu pemeriksaan lewat sidekick.personal.")
        arun = rc.current_run(c, v["id"])
        if not arun or arun["status"] not in ("selesai", "sebagian"):
            old = store.latest_run(c, v["id"])
            if old and old["content_hash"] != v["content_hash"] and not rc.actual_evidence(c, v):
                raise _err(409, "Isi versi diubah setelah analisis terakhir; hasil lama tidak berlaku untuk isi "
                                "sekarang. Uji ulang analisis persona dan pesaing dahulu.", code="retest_required")
            if not rc.actual_evidence(c, v):
                raise _err(409, "Jalankan analisis persona dan pesaing untuk versi ini sampai selesai terlebih dahulu.",
                           code="analysis_required")
            arun = None   # a sold product with stored reviews or sales: the chain runs on that evidence alone
        if arun and arun["mode"] == "personal":
            raise _err(409, "Analisis versi ini memakai mode pribadi; susun rekomendasi lewat sidekick.personal "
                            "(peran reporting dan critic).", code="personal_mode")
        info = biz(ctx, b)
        asked = arun["mode"] if arun else None
        provider, refusal = select_provider(settings, is_demo=info["is_demo"], requested=asked,
                                            overrides=provider_overrides)
        if provider is None:  # honest failure; owner input (criteria, tests, question) stays stored
            run = rc.create_run(c, v, mode=asked or "live", provider=None, model=None, question=body.question,
                                uid=ctx.user_id, key=idempotency_key, idem=idem, status="gagal", hold=refusal)
            return rec_out(c, run)
        rc.make_calculations(c, v, arun)
        run = rc.create_run(c, v, mode=provider.mode, provider=provider.provider, model=provider.model,
                            question=body.question, uid=ctx.user_id, key=idempotency_key, idem=idem)
        out = rec_out(c, run)
        c.commit()
        bg.add_task(RecRunner(pool, ctx.user_id, str(run["id"]), provider).execute)
        return out

    @app.get("/businesses/{b}/products/{p}/versions/{n}/recommendation-run")
    def latest_rec(b: str, p: str, n: int, ctx=Depends(authed)):
        v = version_row(ctx, b, p, n)
        rc.close_stale(ctx.conn, v["id"])  # heal on read: a dead worker must not show "berjalan" forever
        run = ctx.conn.execute(f"SELECT * FROM recommendation_runs WHERE version_id=%s AND {ops_review.NOT_OPS} "
                               "ORDER BY created_at DESC, id DESC LIMIT 1", (v["id"],)).fetchone()
        if not run:
            raise _err(404, "Belum ada rekomendasi untuk versi ini.", code="no_run")
        out = rec_out(ctx.conn, run)
        # a later failed/held attempt must not hide a recommendation that was published before it
        pub = run if run["status"] == "diterbitkan" else ctx.conn.execute(
            f"SELECT * FROM recommendation_runs WHERE version_id=%s AND status='diterbitkan' AND {ops_review.NOT_OPS} "
            "ORDER BY created_at DESC, id DESC LIMIT 1", (v["id"],)).fetchone()
        out["latest_published"] = pub and rec_out(ctx.conn, pub)
        return out

    @app.get("/businesses/{b}/products/{p}/versions/{n}/recommendation-runs")
    def list_rec(b: str, p: str, n: int, ctx=Depends(authed)):
        v = version_row(ctx, b, p, n)
        rc.close_stale(ctx.conn, v["id"])
        rows = ctx.conn.execute(f"SELECT * FROM recommendation_runs WHERE version_id=%s AND {ops_review.NOT_OPS} "
                                "ORDER BY created_at DESC, id DESC", (v["id"],)).fetchall()
        return {"runs": [rec_out(ctx.conn, r) for r in rows]}

    @app.get("/businesses/{b}/recommendation-runs/{rid}")
    def get_rec(b: str, rid: str, ctx=Depends(authed)):
        require_member(ctx, b)
        ctx.conn.execute("UPDATE recommendation_runs SET status='gagal', hold_reason='Proses berhenti sebelum selesai; mulai ulang "
                         "untuk mencoba lagi.', finished_at=now(), updated_at=now() WHERE id=%s AND business_id=%s AND status='berjalan' "
                         "AND updated_at < now() - make_interval(secs => %s)", (_uuid(rid), b, rc.STALE_REC))
        r = ctx.conn.execute("SELECT * FROM recommendation_runs WHERE id=%s AND business_id=%s AND product_id IN "
                             "(SELECT id FROM products WHERE deleted_at IS NULL)", (_uuid(rid), b)).fetchone()
        if not r:
            raise _err(404, "Rekomendasi tidak ditemukan.")
        return rec_out(ctx.conn, r)

    # ---- T6a-4: interpretation of a stored What-If scenario or plan (F11, F12) ---------------------
    SUBJECT = {"skenario": ("whatif_scenarios", "scenario_id", "Skenario"), "rencana": ("ops_plans", "plan_id", "Rencana")}

    def ops_subject(ctx, b, p, kind, sid):
        product_path(ctx, b, p)
        table, col, label = SUBJECT[kind]
        row = ctx.conn.execute(f"SELECT * FROM {table} WHERE id=%s AND product_id=%s", (_uuid(sid), p)).fetchone()
        if not row:
            raise _err(404, f"{label} tidak ditemukan.")
        v = ctx.conn.execute("SELECT * FROM product_versions WHERE id=%s", (row["version_id"],)).fetchone()
        return row, v, col, label

    def start_ops(b, p, kind, sid, body, bg, response, ctx):
        product_path(ctx, b, p)
        require_pro(ctx.conn, b, "tafsiran")
        row, v, col, label = ops_subject(ctx, b, p, kind, sid)
        c, sid = ctx.conn, str(row["id"])
        got = refs.resolve(c, b, kind, sid)
        if not got["current"]:
            raise _err(409, f"{label} ini sudah digantikan (dihitung ulang atau data berubah); tafsirkan yang terbaru.",
                       code="subject_stale")
        lock(c, "rec:" + str(v["id"]))
        rc.close_stale(c, v["id"])
        act = rc.active_run(c, v["id"], **{col: sid})
        if act:
            response.status_code = 200
            return rec_out(c, act, notice="Tafsiran untuk hasil ini sedang diproses." if act["mode"] != "personal"
                           else "Ada tafsiran pribadi yang menunggu pemeriksaan lewat sidekick.personal.")
        info = biz(ctx, b)
        q = ops_review.insufficient(kind, got["raw"])
        if q:  # nothing to interpret: ask for the data, call no model, publish no number
            run = rc.create_run(c, v, mode="fixture" if info["is_demo"] else "live", provider=None, model=None,
                                question=body.question, uid=ctx.user_id, **{col: sid})
            rc.set_run(c, run, "perlu_data", "Bukti belum cukup untuk menafsirkan hasil ini.", q)
            return rec_out(c, c.execute("SELECT * FROM recommendation_runs WHERE id=%s", (run["id"],)).fetchone())
        provider, refusal = select_provider(settings, is_demo=info["is_demo"], requested=None, overrides=provider_overrides)
        if provider is None:
            run = rc.create_run(c, v, mode="live", provider=None, model=None, question=body.question, uid=ctx.user_id,
                                status="gagal", hold=refusal, **{col: sid})
            return rec_out(c, run)
        run = rc.create_run(c, v, mode=provider.mode, provider=provider.provider, model=provider.model,
                            question=body.question, uid=ctx.user_id, **{col: sid})
        out = rec_out(c, run)
        c.commit()
        bg.add_task(RecRunner(pool, ctx.user_id, str(run["id"]), provider).execute)
        return out

    def latest_ops(b, p, kind, sid, ctx):
        row, v, col, label = ops_subject(ctx, b, p, kind, sid)
        run = ctx.conn.execute(f"SELECT * FROM recommendation_runs WHERE {col}=%s ORDER BY created_at DESC, id DESC LIMIT 1",
                               (row["id"],)).fetchone()
        if not run:
            raise _err(404, f"Belum ada tafsiran untuk {label.lower()} ini.", code="no_run")
        out = rec_out(ctx.conn, run)
        pub = run if run["status"] == "diterbitkan" else ctx.conn.execute(
            f"SELECT * FROM recommendation_runs WHERE {col}=%s AND status='diterbitkan' ORDER BY created_at DESC, id DESC LIMIT 1",
            (row["id"],)).fetchone()
        out["latest_published"] = pub and rec_out(ctx.conn, pub)
        return out

    @app.post("/businesses/{b}/products/{p}/ops/scenarios/{sid}/interpretation", status_code=202)
    def start_scenario_interp(b: str, p: str, sid: str, body: RecIn, bg: BackgroundTasks, response: Response, ctx=Depends(authed)):
        return start_ops(b, p, "skenario", sid, body, bg, response, ctx)

    @app.post("/businesses/{b}/products/{p}/ops/plans/{sid}/interpretation", status_code=202)
    def start_plan_interp(b: str, p: str, sid: str, body: RecIn, bg: BackgroundTasks, response: Response, ctx=Depends(authed)):
        return start_ops(b, p, "rencana", sid, body, bg, response, ctx)

    @app.get("/businesses/{b}/products/{p}/ops/scenarios/{sid}/interpretation")
    def get_scenario_interp(b: str, p: str, sid: str, ctx=Depends(authed)):
        return latest_ops(b, p, "skenario", sid, ctx)

    @app.get("/businesses/{b}/products/{p}/ops/plans/{sid}/interpretation")
    def get_plan_interp(b: str, p: str, sid: str, ctx=Depends(authed)):
        return latest_ops(b, p, "rencana", sid, ctx)

    # ---- F13: owner decision (record only) ---------------------------------------------------
    @app.post("/businesses/{b}/products/{p}/versions/{n}/decisions", status_code=201)
    def add_decision(b: str, p: str, n: int, body: DecisionIn, response: Response,
                     idempotency_key: str | None = Header(None, max_length=100), ctx=Depends(authed)):
        v = version_row(ctx, b, p, n)
        h = hashlib.sha256(f"{v['id']}|{body.rec_run_id}|{body.action}|{body.note or ''}".encode()).hexdigest()
        if idempotency_key:
            old = ctx.conn.execute("SELECT * FROM decisions WHERE business_id=%s AND idempotency_key=%s", (b, idempotency_key)).fetchone()
            if old:
                if old["idempotency_hash"] != h:
                    raise _err(409, "Kunci ini sudah dipakai untuk keputusan lain.", code="idempotency_mismatch")
                response.status_code = 200
                return {"decision_id": str(old["id"]), "version_id": str(old["version_id"]), "rec_run_id": old["rec_run_id"] and str(old["rec_run_id"]),
                        "action": old["action"], "note": old["note"], "created_at": old["created_at"]}
        rid = None
        if body.rec_run_id:
            rid = _uuid(body.rec_run_id)
            if not ctx.conn.execute("SELECT 1 FROM recommendation_runs WHERE id=%s AND version_id=%s", (rid, v["id"])).fetchone():
                raise _field("rec_run_id", "Rekomendasi bukan milik versi ini")
        row = ctx.conn.execute("INSERT INTO decisions (business_id, product_id, version_id, rec_run_id, action, note, "
                               "decided_by, idempotency_key, idempotency_hash) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id, created_at",
                               (b, p, v["id"], rid, body.action, body.note, ctx.user_id, idempotency_key,
                                idempotency_key and h)).fetchone()
        # a decision never changes readiness, the price or the version: nothing else is written here
        return {"decision_id": str(row["id"]), "version_id": str(v["id"]), "rec_run_id": rid, "action": body.action,
                "note": body.note, "created_at": row["created_at"]}

    @app.get("/businesses/{b}/products/{p}/versions/{n}/decisions")
    def list_decisions(b: str, p: str, n: int, ctx=Depends(authed)):
        v = version_row(ctx, b, p, n)
        rows = ctx.conn.execute("SELECT * FROM decisions WHERE version_id=%s ORDER BY created_at, id", (v["id"],)).fetchall()
        return {"decisions": [{"decision_id": str(r["id"]), "rec_run_id": r["rec_run_id"] and str(r["rec_run_id"]),
                               "action": r["action"], "note": r["note"], "created_at": r["created_at"]} for r in rows]}

    # ---- F06: Chatbot Konsultasi Bisnis ------------------------------------------------------
    def conv(c, b, p, vid):
        c.execute("INSERT INTO conversations (business_id, product_id, version_id, mode, persona_id) "
                  "VALUES (%s,%s,%s,'konsultasi',NULL) ON CONFLICT (product_id, version_id, mode, persona_id) "
                  "DO NOTHING", (b, p, vid))
        return c.execute("SELECT * FROM conversations WHERE product_id=%s AND version_id=%s AND mode='konsultasi'",
                         (p, vid)).fetchone()

    def msgs_out(c, conv_row, vh):
        rows = [] if not conv_row else c.execute(
            "SELECT id, seq, role, content, refs, origin, created_at, content_hash, meta FROM messages "
            "WHERE conversation_id=%s ORDER BY seq", (conv_row["id"],)).fetchall()
        return [{"message_id": str(m["id"]), "seq": m["seq"], "role": m["role"], "content": m["content"],
                 "refs": m["refs"], "origin": m["origin"], "created_at": m["created_at"],
                 "label": (m["origin"] or "Simulasi AI") if m["role"] == "konsultan" else None,   # the AI's interpretation
                 **(m["meta"] or {}), "needs_retest": m["content_hash"] != vh} for m in rows]

    def quota(ctx, b, info):
        day, reset = store.local_day(info["timezone"])
        row = ctx.conn.execute("SELECT used FROM chat_usage WHERE business_id=%s AND usage_date=%s", (b, day)).fetchone()
        used, lim = (row["used"] if row else 0), info["chat_daily_limit"]
        return {"limit": lim, "used": used, "remaining": None if lim is None else max(lim - used, 0),
                "reset_at": reset.isoformat(), "timezone": info["timezone"]}

    @app.get("/businesses/{b}/products/{p}/versions/{n}/consultation")
    def get_consultation(b: str, p: str, n: int, ctx=Depends(authed)):
        v = version_row(ctx, b, p, n)
        cv = ctx.conn.execute("SELECT * FROM conversations WHERE product_id=%s AND version_id=%s AND mode='konsultasi'",
                              (p, v["id"])).fetchone()
        return {"conversation_id": cv and str(cv["id"]), "version_id": str(v["id"]), "mode": "konsultasi",
                "messages": msgs_out(ctx.conn, cv, v["content_hash"])}

    def store_turn(ctx, b, cv, owner_text, answer, refs_out, usage=None, origin=None, key=None, idem=None, meta=None):
        c = ctx.conn
        lock(c, str(cv["id"]))
        seq = c.execute("SELECT coalesce(max(seq),0)+1 AS s FROM messages WHERE conversation_id=%s", (cv["id"],)).fetchone()["s"]
        m1 = c.execute("INSERT INTO messages (business_id, conversation_id, seq, role, content, idempotency_key, idempotency_hash) "
                       "VALUES (%s,%s,%s,'owner',%s,%s,%s) RETURNING id", (b, cv["id"], seq, owner_text, key, idem)).fetchone()
        m2 = c.execute("INSERT INTO messages (business_id, conversation_id, seq, role, content, refs, usage, origin, meta) "
                       "VALUES (%s,%s,%s,'konsultan',%s,%s::jsonb,%s::jsonb,%s,%s::jsonb) RETURNING id",
                       (b, cv["id"], seq + 1, answer, rc.jdump(refs_out), usage and rc.jdump(usage), origin,
                        meta and rc.jdump(meta))).fetchone()
        return str(m1["id"]), seq, str(m2["id"]), seq + 1

    def reply_of(row, extra=None):
        """The reply as the API returns it, rebuilt from a stored konsultan message (used by replay)."""
        meta = row["meta"] or {}
        return {"message_id": str(row["id"]), "seq": row["seq"], "role": "konsultan", "content": row["content"],
                "refs": row["refs"], "insufficient": meta.get("insufficient", False), "question": meta.get("question"),
                "origin": row["origin"], "label": row["origin"] or "Simulasi AI", "facts": meta.get("facts", []),
                "corrections": meta.get("corrections", []), "dropped_refs": meta.get("dropped_refs", 0), **(extra or {})}

    @app.post("/businesses/{b}/products/{p}/versions/{n}/consultation/messages", status_code=201)
    def consult(b: str, p: str, n: int, body: MessageIn, response: Response,
                idempotency_key: str | None = Header(None, max_length=100), ctx=Depends(authed)):
        v = version_row(ctx, b, p, n)
        c, info = ctx.conn, biz(ctx, b)
        idem = hashlib.sha256(f"{v['id']}|{body.message}".encode()).hexdigest()
        if idempotency_key:  # replay: the stored reply, no model call, no second message, no second quota unit
            old = c.execute("SELECT m.* FROM messages m WHERE m.business_id=%s AND m.idempotency_key=%s",
                            (b, idempotency_key)).fetchone()
            if old:
                if old["idempotency_hash"] != idem:
                    raise _err(409, "Kunci ini sudah dipakai untuk pesan lain.", code="idempotency_mismatch")
                rep = c.execute("SELECT * FROM messages WHERE conversation_id=%s AND seq=%s", (old["conversation_id"], old["seq"] + 1)).fetchone()
                response.status_code = 200
                return {"conversation_id": str(old["conversation_id"]), "replayed": True,
                        "user_message": {"message_id": str(old["id"]), "seq": old["seq"]}, "reply": reply_of(rep),
                        "quota": quota(ctx, b, info), "provider_called": False}
        arun = rc.current_run(c, v["id"])
        cv = conv(c, b, p, v["id"])
        retrieval.sync(c, v)
        ev = retrieval.search(c, v, body.message)
        ops_ev = any(e["ref_type"] in retrieval.OPS_TYPES for e in ev)   # scenarios, forecasts and plans need no persona analysis
        if not ev or not (arun or ops_ev):  # nothing to answer from: a specific question, no model call, no quota
            q = ("Jalankan analisis persona dan pesaing untuk versi ini terlebih dahulu. Siapa calon pembeli utama "
                 "yang ingin Anda uji?") if not arun else \
                "Bukti apa yang sudah Anda miliki untuk versi ini, misalnya hasil uji dengan calon pembeli?"
            text = "Belum ada bukti tersimpan yang dapat dipakai untuk menjawab. " + q
            ids = store_turn(ctx, b, cv, body.message, text, [], key=idempotency_key, idem=idem,
                             meta={"insufficient": True, "question": q})
            return {"conversation_id": str(cv["id"]), "reply": {"message_id": ids[2], "seq": ids[3], "role": "konsultan",
                    "content": text, "refs": [], "facts": [], "corrections": [], "dropped_refs": 0, "label": "Simulasi AI",
                    "insufficient": True, "question": q}, "user_message": {"message_id": ids[0], "seq": ids[1]},
                    "quota": quota(ctx, b, info), "provider_called": False}
        if arun and arun["mode"] == "personal":
            raise _err(409, "Analisis ini memakai mode pribadi; konsultasi lewat API tidak tersedia.", code="personal_mode")
        provider, refusal = select_provider(settings, is_demo=info["is_demo"], requested=arun and arun["mode"],
                                            overrides=provider_overrides)
        if provider is None:
            raise _err(409, refusal, code="provider_unavailable")
        ok, reset = store.reserve_chat(c, b, info["chat_daily_limit"], info["timezone"])
        if not ok:
            raise _err(429, "Batas pertanyaan hari ini sudah tercapai. Coba lagi setelah waktu reset.",
                       code="chat_quota", limit=info["chat_daily_limit"], reset_at=reset.isoformat(),
                       timezone=info["timezone"])
        day = store.local_day(info["timezone"])[0]
        history = [{"role": m["role"], "content": m["content"]} for m in msgs_out(c, cv, v["content_hash"])
                   if not m["needs_retest"]]  # only what was said about THIS content is context
        evidence = []
        for e in ev:
            g = refs.resolve(c, b, e["ref_type"], e["ref_id"])
            if g:
                evidence.append({"type": e["ref_type"], "id": e["ref_id"], "origin": e["origin"] or g["origin"],
                                 "polarity": e["polarity"], "text": g["text"]})
        ready = rc.evaluate_readiness(c, v, "konsultasi", persist=False)
        facts = consult_facts.backend_facts(c, v)
        inp = ConsultInput(version=store.version_in(v).model_dump(), question=body.message, history=history,
                           evidence=evidence, backend_facts=facts,
                           readiness={"status": ready["status"], "missing": ready["missing"]})
        c.commit()  # reservation + conversation durable; no connection held during the model call
        err, out, res = None, None, None
        try:
            res = provider.consult(inp)
            out = validate_consult(res.data, str(v["id"]))
        except ProviderError as e:
            err = e.reason
        except ContractError as e:
            err = "Jawaban tidak memenuhi kontrak dan ditolak: " + "; ".join(e.problems[:3])
        except Exception:
            log.exception("consult call failed unexpectedly")
            err = "Galat tak terduga pada layanan AI."
        rebind(ctx)

        def refuse(reason):
            log.warning("consultation failed (version %s): %s", v["id"], reason[:300])   # no message text, no keys
            if info["chat_daily_limit"] is not None:
                store.release_chat(c, b, info["timezone"], day)  # a failed call never consumes quota
            c.commit()
            return _err(502, reason + " Pesan Anda tidak terkirim dan kuota tidak terpakai.", code="provider_failed")
        if out is None:
            raise refuse(err)
        # refs: the model only names ids. Invalid ones (missing, other business/product/version, superseded, failed) are
        # dropped; the shown text is always the ORIGINAL text, never the model's quote.
        refs_out, dropped, seen = [], 0, set()
        for r in out.refs:
            if refs.validate_refs(c, b, str(v["product_id"]), str(v["id"]), [r]):
                dropped += 1
                continue
            g = refs.resolve(c, b, r.type, r.id)
            if (r.type, g["id"]) in seen:
                continue
            seen.add((r.type, g["id"]))
            refs_out.append({"type": r.type, "id": g["id"], "quote": g["text"][:400], "text": g["text"],
                             "origin": g["origin"], "label": g["label"]})
        insufficient, question, answer = out.insufficient, out.question, out.answer
        if not refs_out and not insufficient:   # no supported claim: say which data is needed instead of a refusal
            insufficient = True
            question = (ready["missing"][0] if ready["missing"] else
                        "Bukti apa yang sudah Anda miliki untuk versi ini, misalnya hasil uji dengan calon pembeli?")
            answer = ("Jawaban model tidak dapat ditampilkan karena tidak ada bukti tersimpan yang mendukungnya. "
                      "Belum cukup data untuk menjawab pertanyaan ini.")
        corrections = [] if not refs_out and insufficient and not out.insufficient else \
            consult_facts.check_answer(answer, facts, [e["text"] for e in evidence])
        content = consult_facts.apply(answer, corrections) + consult_facts.note(corrections, dropped)
        meta = {"model_answer": answer, "facts": facts, "corrections": corrections, "dropped_refs": dropped, "insufficient": insufficient,
                "question": question}
        origin = "Data Demo" if provider.mode == "fixture" else None
        try:
            ids = store_turn(ctx, b, cv, body.message, content + (f"\n\nPertanyaan: {question}" if insufficient else ""),
                             refs_out, res.usage, origin, key=idempotency_key, idem=idem, meta=meta)
        except Exception as e:
            c.rollback()
            rebind(ctx)
            if isinstance(e, psycopg.errors.UniqueViolation) and idempotency_key:   # a concurrent twin stored it first
                twin = c.execute("SELECT * FROM messages WHERE business_id=%s AND idempotency_key=%s", (b, idempotency_key)).fetchone()
                if twin:
                    if info["chat_daily_limit"] is not None:
                        store.release_chat(c, b, info["timezone"], day)
                    c.commit()
                    rep = c.execute("SELECT * FROM messages WHERE conversation_id=%s AND seq=%s", (twin["conversation_id"], twin["seq"] + 1)).fetchone()
                    response.status_code = 200
                    return {"conversation_id": str(twin["conversation_id"]), "replayed": True,
                            "user_message": {"message_id": str(twin["id"]), "seq": twin["seq"]}, "reply": reply_of(rep),
                            "quota": quota(ctx, b, info), "provider_called": False}
            log.exception("storing the consultation turn failed")
            raise refuse("Jawaban tidak dapat disimpan.") from None
        return {"conversation_id": str(cv["id"]), "user_message": {"message_id": ids[0], "seq": ids[1]},
                "reply": {"message_id": ids[2], "seq": ids[3], "role": "konsultan", "content": content,
                          "refs": refs_out, "insufficient": insufficient, "question": question, "origin": origin,
                          "label": origin or "Simulasi AI", "facts": facts, "corrections": corrections, "dropped_refs": dropped},
                "retrieved": [{"type": e["type"], "id": e["id"], "polarity": e["polarity"]} for e in evidence],
                "quota": quota(ctx, b, info), "provider_called": True}
