"""Routes for F03-F05, F14: analysis runs, competitors, reactions, interviews, hypotheses, evidence, chat quota."""
import hashlib
import logging
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Annotated

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from . import competitors as cp, pricing, store
from .config import Settings
from .pipeline import Runner
from .providers import ProviderError, select_provider
from .roles import (ChatTurn, ContractError, InterviewInput, validate_interview)

log = logging.getLogger("sidekick.analysis")
STALE_AFTER = timedelta(minutes=10)  # a worker that died mid-run does not block the version forever


def _err(status: int, message: str, **extra) -> HTTPException:
    return HTTPException(status, {"message": message, **extra})


class StartIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    phase: str = "riset_simulasi"
    mode: str | None = Field(default=None, pattern="^(live|fixture)$")  # None = automatic


class RetryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    persona_id: str | None = None


class MessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # whitespace-only is empty: refuse it here, before any quota is reserved or model called
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class HypothesisIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    statement: str = Field(min_length=1, max_length=2000)
    message_ids: list[str] = Field(min_length=1, max_length=20)


def _uuid(x: str) -> str:
    try:
        return str(uuid.UUID(x))
    except ValueError:
        raise _err(404, "Data tidak ditemukan.") from None


def mount_analysis(app: FastAPI, *, pool, authed, require_member, product_path, lock,
                   settings: Settings, provider_overrides: dict | None = None):
    def rebind(ctx):  # after a commit the transaction-local acting user is gone
        ctx.conn.execute("SELECT set_config('app.user_id', %s, true)", (ctx.user_id,))

    def version_row(ctx, b, p, n):
        product_path(ctx, b, p)
        v = ctx.conn.execute("SELECT * FROM product_versions WHERE product_id=%s AND version_no=%s AND deleted_at IS NULL",
                             (p, n)).fetchone()
        if not v:
            raise _err(404, "Versi tidak ditemukan.")
        return v

    def biz(ctx, b):
        return ctx.conn.execute(
            "SELECT b.is_demo, b.timezone, e.persona_limit, e.chat_daily_limit, e.plan FROM businesses b "
            "JOIN entitlements e ON e.business_id=b.id WHERE b.id=%s", (b,)).fetchone()

    def current_run(ctx, version_id):
        """The only run whose results are valid for the version's content right now."""
        return ctx.conn.execute("SELECT * FROM analysis_runs WHERE version_id=%s AND is_current",
                                (version_id,)).fetchone()

    def heal(ctx, run):
        """A worker that died (timeout, restart) leaves 'berjalan' behind: close it on READ so the owner can retry."""
        if not run or run["status"] not in ("antre", "berjalan") or not run["is_current"] or run["mode"] == "personal"                 or datetime.now(timezone.utc) - run["updated_at"] <= STALE_AFTER:
            return run
        c = ctx.conn
        try:
            run = store.lock_run(c, run["id"])
        except store.Superseded:
            return c.execute("SELECT * FROM analysis_runs WHERE id=%s", (run["id"],)).fetchone()
        if run["status"] in ("antre", "berjalan") and datetime.now(timezone.utc) - run["updated_at"] > STALE_AFTER:
            store.record_step(c, run, "sistem", "gagal", "Proses analisis berhenti sebelum selesai (server terputus atau melewati "
                              "batas waktu). Coba lagi; hanya langkah yang gagal diulang.")
            store.recompute(c, run, c.execute("SELECT persona_limit FROM entitlements WHERE business_id=%s",
                                              (run["business_id"],)).fetchone()["persona_limit"])
            run = c.execute("SELECT * FROM analysis_runs WHERE id=%s", (run["id"],)).fetchone()
        return run

    def stale_of(run, v) -> dict:
        """needs_retest + reason + the input the result was made from (old results stay readable)."""
        if not run:
            return {"needs_retest": False, "needs_retest_reason": None, "content_hash": v["content_hash"],
                    "input_snapshot": None}
        return {**store.stale_info(run["content_hash"], v["content_hash"]), "input_snapshot": run["input_snapshot"]}

    def launch(bg: BackgroundTasks, ctx, run_id, provider, persona_id=None):
        r = Runner(pool, ctx.user_id, str(run_id), provider, settings.max_offers)
        bg.add_task(r.retry_persona, persona_id) if persona_id else bg.add_task(r.execute)

    # ---- start / get / retry -------------------------------------------------------------
    @app.post("/businesses/{b}/products/{p}/versions/{n}/analysis-runs", status_code=202)
    def start_analysis(b: str, p: str, n: int, body: StartIn, bg: BackgroundTasks, response: Response,
                       idempotency_key: str | None = Header(None, max_length=100), ctx=Depends(authed)):
        v = version_row(ctx, b, p, n)
        if body.phase != store.PHASE:
            raise _err(422, "Fase tidak dikenal.", code="bad_phase")
        c, vid = ctx.conn, str(v["id"])
        lock(c, vid)  # serialises double clicks per version
        info = biz(ctx, b)
        provider, refusal = select_provider(settings, is_demo=info["is_demo"], requested=body.mode,
                                            overrides=provider_overrides)
        if body.mode == "fixture" and provider is None:
            raise _err(409, refusal, code="fixture_not_allowed")
        idem = hashlib.sha256(f"{vid}|{body.phase}|{body.mode}".encode()).hexdigest()
        if idempotency_key:
            old = c.execute("SELECT * FROM analysis_runs WHERE business_id=%s AND idempotency_key=%s",
                            (b, idempotency_key)).fetchone()
            if old:
                if old["idempotency_hash"] != idem:
                    raise _err(409, "Kunci ini sudah dipakai untuk analisis lain.", code="idempotency_mismatch")
                response.status_code = 200
                return store.run_out(c, old)
        cur = current_run(ctx, vid)
        notice = None
        if cur and cur["status"] != "gagal":
            if provider is None:  # never trade good results for a failed run
                response.status_code = 200
                return store.run_out(c, cur, notice=refusal)
            if body.mode is None and cur["mode"] != provider.mode:
                response.status_code = 200  # only an explicit mode switch replaces results of another mode
                return store.run_out(c, cur)
        if provider:
            clash = store.origin_clash(c, p, provider.persona_origin)
            if clash:
                raise _err(409, clash, code="cohort_origin_mismatch")
        key = store.cache_key(vid, v["content_hash"], provider.mode if provider else (body.mode or "live"),
                              provider.model if provider else None, provider.config_rev if provider else "-",
                              info["persona_limit"])
        resume = False
        if cur:
            stale = cur["status"] in ("antre", "berjalan") and \
                datetime.now(timezone.utc) - cur["updated_at"] > STALE_AFTER
            if cur["cache_key"] == key:
                if cur["status"] in ("gagal", "sebagian") or stale:
                    resume = provider is not None and cur["mode"] != "personal"
                if not resume:
                    response.status_code = 200  # identical input: reuse (double click, repeat)
                    return store.run_out(c, cur)
        if resume:
            steps = [s for s in cur["steps"] if s["step"] != "sistem"]
            c.execute("UPDATE analysis_runs SET status='berjalan', steps=%s::jsonb, failure_reason=NULL, "
                      "updated_at=now() WHERE id=%s", (store.json.dumps(steps), cur["id"]))
            run = c.execute("SELECT * FROM analysis_runs WHERE id=%s", (cur["id"],)).fetchone()
        else:
            if cur:
                c.execute("UPDATE analysis_runs SET is_current=false WHERE id=%s", (cur["id"],))
            run = c.execute(
                "INSERT INTO analysis_runs (business_id, product_id, version_id, phase, idempotency_key, "
                "idempotency_hash, cache_key, status, mode, provider, model, config_rev, total_steps, created_by) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                (b, p, vid, body.phase, idempotency_key, idem, key, "antre" if provider else "gagal",
                 provider.mode if provider else (body.mode or "live"), provider and provider.provider,
                 provider and provider.model, provider and provider.config_rev, 2 + info["persona_limit"],
                 ctx.user_id)).fetchone()
            if provider:
                store.mark_analysed(c, vid)  # the version is immutable from the first real analysis
            else:  # actionable failure; nothing invented, version stays editable
                store.record_step(c, run, "layanan", "gagal", refusal)
                c.execute("UPDATE analysis_runs SET failure_reason=%s, finished_at=now() WHERE id=%s",
                          (refusal, run["id"]))
                run = c.execute("SELECT * FROM analysis_runs WHERE id=%s", (run["id"],)).fetchone()
        out = store.run_out(c, run, notice=notice)
        c.commit()  # the worker must see the committed run
        if provider:
            launch(bg, ctx, run["id"], provider)
        return out

    def run_or_404(ctx, b, run_id):
        require_member(ctx, b)
        r = ctx.conn.execute("SELECT * FROM analysis_runs WHERE id=%s AND business_id=%s AND product_id IN "
                             "(SELECT id FROM products WHERE deleted_at IS NULL)", (_uuid(run_id), b)).fetchone()
        if not r:
            raise _err(404, "Analisis tidak ditemukan.")
        return r

    @app.get("/businesses/{b}/analysis-runs/{run_id}")
    def get_run(b: str, run_id: str, ctx=Depends(authed)):
        return store.run_out(ctx.conn, heal(ctx, run_or_404(ctx, b, run_id)))

    @app.get("/businesses/{b}/products/{p}/versions/{n}/analysis-run")
    def get_version_run(b: str, p: str, n: int, ctx=Depends(authed)):
        v = version_row(ctx, b, p, n)
        r = heal(ctx, store.latest_run(ctx.conn, v["id"]))
        if not r:
            raise _err(404, "Belum ada analisis untuk versi ini.", code="no_run")
        return store.run_out(ctx.conn, r)

    @app.post("/businesses/{b}/analysis-runs/{run_id}/retry", status_code=202)
    def retry(b: str, run_id: str, body: RetryIn, bg: BackgroundTasks, ctx=Depends(authed)):
        run = run_or_404(ctx, b, run_id)
        c = ctx.conn
        if run["mode"] == "personal":
            raise _err(409, "Analisis pribadi tidak dijalankan ulang oleh server; impor hasil lewat "
                            "sidekick.personal.", code="personal_mode")
        if not run["is_current"]:
            raise _err(409, "Analisis ini sudah digantikan oleh yang lebih baru.", code="superseded")
        info = biz(ctx, b)
        provider, refusal = select_provider(settings, is_demo=info["is_demo"], requested=run["mode"],
                                            overrides=provider_overrides)
        if provider is None:
            raise _err(409, refusal, code="provider_unavailable")
        lock(c, str(run["version_id"]))
        if body.persona_id:
            pid = _uuid(body.persona_id)
            rx = c.execute("SELECT status FROM persona_reactions WHERE run_id=%s AND persona_id=%s",
                           (run["id"], pid)).fetchone()
            if not rx or rx["status"] != "gagal":
                raise _err(409, "Persona ini tidak dalam keadaan gagal.", code="nothing_to_retry")
        steps = [s for s in run["steps"] if s["step"] != "sistem"]
        got = c.execute("UPDATE analysis_runs SET status='berjalan', steps=%s::jsonb, updated_at=now() WHERE id=%s "
                        "AND status IN ('sebagian','gagal') RETURNING *", (store.json.dumps(steps), run["id"])
                        ).fetchone()
        if not got:  # already running (double click) or nothing failed
            return store.run_out(c, run)
        out = store.run_out(c, got)
        c.commit()
        launch(bg, ctx, run["id"], provider, body.persona_id and _uuid(body.persona_id))
        return out

    @app.post("/businesses/{b}/analysis-runs/{run_id}/expand-research", status_code=202)
    def expand_research(b: str, run_id: str, bg: BackgroundTasks, ctx=Depends(authed)):
        """U1: nothing verified in the owner's area -> repeat the RESEARCH step only, on the surrounding city/regency.
        Only an empty result can be widened, so no stored card (or evidence another result cites) is replaced."""
        run = run_or_404(ctx, b, run_id)
        c = ctx.conn
        if run["mode"] == "personal":
            raise _err(409, "Analisis pribadi tidak dijalankan ulang oleh server.", code="personal_mode")
        if not run["is_current"]:
            raise _err(409, "Analisis ini sudah digantikan oleh yang lebih baru.", code="superseded")
        info = run["research"] or {}
        v = c.execute("SELECT * FROM product_versions WHERE id=%s", (run["version_id"],)).fetchone()
        local = v["industry"] != "Software/SaaS" and bool((v["region"] or "").strip())
        if not (local and info.get("status") == "none_verified" and info.get("scope") != "wide"
                and not store.competitors(c, run["id"])):
            raise _err(409, "Tidak ada hasil kosong yang bisa diperluas pada analisis ini.", code="nothing_to_expand")
        provider, refusal = select_provider(settings, is_demo=biz(ctx, b)["is_demo"], requested=run["mode"],
                                            overrides=provider_overrides)
        if provider is None:
            raise _err(409, refusal, code="provider_unavailable")
        lock(c, str(run["version_id"]))
        steps = [x for x in run["steps"] if x["step"] not in ("sistem", store.STEP_RESEARCH)]
        got = c.execute("UPDATE analysis_runs SET status='berjalan', steps=%s::jsonb, research=%s::jsonb, updated_at=now() "
                        "WHERE id=%s AND status IN ('selesai','sebagian') RETURNING *",
                        (store.json.dumps(steps), store.json.dumps({**info, "scope": "wide"}, ensure_ascii=False),
                         run["id"])).fetchone()
        if not got:
            return store.run_out(c, run)
        out = store.run_out(c, got)
        c.commit()
        launch(bg, ctx, run["id"], provider)
        return out

    def pick_run(ctx, v, run_id):
        """Current run by default; an older run of this version only when asked for explicitly."""
        if not run_id:
            return store.latest_run(ctx.conn, v["id"])  # the current run, else the newest (flagged needs_retest)
        r = ctx.conn.execute("SELECT * FROM analysis_runs WHERE id=%s AND version_id=%s",
                             (_uuid(run_id), v["id"])).fetchone()
        if not r:
            raise _err(404, "Analisis tidak ditemukan untuk versi ini.")
        return r

    # ---- competitors (F03) ---------------------------------------------------------------
    @app.get("/businesses/{b}/products/{p}/versions/{n}/competitors")
    def competitors(b: str, p: str, n: int, run_id: str | None = None, ctx=Depends(authed)):
        v = version_row(ctx, b, p, n)
        run = pick_run(ctx, v, run_id)
        rows = store.competitors(ctx.conn, run["id"]) if run else []
        origins = {str(r["id"]): r["origin"] for r in ctx.conn.execute(
            "SELECT id, origin FROM evidence WHERE run_id=%s", (run["id"],))} if run else {}
        verif = store.verification_of(run["mode"]) if run else {}
        own = pricing.parse_unit(v["unit"])
        target = own[1] if own else v["unit"]
        priced = [r for r in rows if r["price"] is not None]  # no proven price: never enters the range
        cmp = pricing.compare([cp.to_offer(r["name"], r["price"], r["currency"], r["size"], r["unit"])
                               for r in priced], target, v["currency"]) if priced else None
        by_id = {id(r): no for r, no in zip(priced, cmp.offers)} if cmp else {}
        own_norm = pricing.normalize(v["price"], own[0], own[1]) if own else None
        local = v["industry"] != "Software/SaaS" and bool((v["region"] or "").strip())
        items = []
        for r in rows:
            no = by_id.get(id(r))
            sc = cp.scope_of(r["kind"], r["region_match"], local)
            items.append({
                "scope": sc, "scope_label": cp.SCOPE_LABEL[sc],
                "evidence_id": str(r["evidence_id"]), "name": r["name"], "url": r["url"],
                "business_name": r["business_name"] or r["name"], "product_name": r["product_name"], "kind": r["kind"],
                "relevance_reason": r["relevance_reason"], "urls": r["urls"] or [r["url"]],
                "accessed_at": r["accessed_at"], "checked_at": r["accessed_at"], "benefit": r["benefit"],
                "origin": origins.get(str(r["evidence_id"])), **verif,
                "origin_price": None if r["price"] is None else str(r["price"]),
                "price_label": cp.NO_PRICE if r["price"] is None else None, "currency": r["currency"],
                "size": None if r["size"] is None else str(r["size"]), "unit": r["unit"],
                "claims": r["claims"] or [], "location": r["location"], "region_match": r["region_match"], "note": r["note"],
                "normalized_price": None if not no or no.price_per_base is None else str(no.price_per_base.quantize(Decimal("0.01"))),
                "normalized_unit": no and no.base_unit, "included": bool(no and no.included),
                "exclusion_reason": cp.NO_PRICE if r["price"] is None else (no and no.reason)})
        step = next((s for s in (run["steps"] if run else []) if s["step"] == store.STEP_RESEARCH), None)
        info = (run and run["research"]) or {}
        if info.get("status"):
            status = info["status"]
        elif rows:
            status = "found"
        elif step:  # runs before F03-a (anthropic/personal): the cause of a failure was not recorded
            status = "failed" if step["status"] == "gagal" else "none_verified"
        else:
            status = None
        message = info.get("message") or (step and step["status"] == "gagal" and step["detail"]) or (
            "Belum menemukan pesaing yang dapat diverifikasi." if status == "none_verified" else None)
        runnable = bool(run and run["mode"] != "personal" and run["is_current"] and run["status"] in ("selesai", "sebagian"))
        search = info.get("search") or {"area": (v["region"] or "").strip() or None if local else None,
                                        "category": cp.category_of(store.version_in(v)), "scope": info.get("scope") or "area",
                                        "target": v["target"]}
        return {
            "version_id": str(v["id"]), "run_id": run and str(run["id"]), "run_status": run and run["status"],
            "is_current": run and run["is_current"], **stale_of(run, v), "offers": items,
            "search": search, "diag": info.get("diag") or {},
            "can_expand": bool(runnable and local and status == "none_verified" and not rows
                               and search.get("scope") != "wide"),
            "research_status": status, "research_message": message,
            "suggestion": info.get("suggestion") or ("Perjelas kategori produk dan lokasi (atau segmen pembeli) pada profil "
                                                    "produk, lalu ulangi riset." if status == "none_verified" else None),
            "rejected": info.get("rejected") or [], "queries": info.get("queries") or [], "critic": info.get("critic"),
            "summary": cp.position_summary(v["price"], v["unit"], v["currency"], cp.rows_as_cards(rows, local)) if rows else None,
            "product": {"price": str(v["price"]), "unit": v["unit"], "currency": v["currency"], "region": v["region"],
                        "normalized_price": own_norm and str(own_norm[0].quantize(Decimal("0.01"))),
                        "normalized_unit": own_norm and own_norm[1]},
            "comparison": cmp and {"low": cmp.low and str(cmp.low.quantize(Decimal("0.01"))),
                                   "high": cmp.high and str(cmp.high.quantize(Decimal("0.01"))),
                                   "indicative": cmp.indicative, "note": cmp.note},
            "limits": step and step["detail"],
            "research_failed": bool(step and step["status"] == "gagal"),
            "can_retry": bool(run and run["mode"] != "personal" and run["status"] in ("sebagian", "gagal")),
        }

    # ---- reactions (F04) -----------------------------------------------------------------
    @app.get("/businesses/{b}/products/{p}/versions/{n}/reactions")
    def reactions(b: str, p: str, n: int, run_id: str | None = None, ctx=Depends(authed)):
        v = version_row(ctx, b, p, n)
        run = pick_run(ctx, v, run_id)
        have = {str(r["persona_id"]): r for r in store.reactions_of(ctx.conn, run["id"])} if run else {}
        items = []
        for pe in store.personas_of(ctx.conn, p):
            r = have.get(str(pe["id"]))
            items.append({
                "persona_id": str(pe["id"]), "position": pe["position"], "profile": pe["profile"],
                "state": "menunggu" if not r else ("gagal" if r["status"] == "gagal" else "selesai"),
                "attitude": r and r["attitude"], "reason": r and r["reason"], "quote": r and r["quote"],
                "assumption": r and r["assumption"], "evidence_ids": [str(e) for e in (r["evidence_ids"] if r else [])],
                "origin": r and r["origin"], "failure_reason": r and r["failure_reason"]})
        done = [i for i in items if i["state"] == "selesai"]
        counts = {k: sum(1 for i in done if i["attitude"] == k) for k in ("Tertarik", "Ragu", "Menolak")}
        return {"version_id": str(v["id"]), "run_id": run and str(run["id"]), "run_status": run and run["status"],
                "is_current": run and run["is_current"], **stale_of(run, v), "counts": {**counts, "gagal": sum(1 for i in items if i["state"] == "gagal"),
                           "menunggu": sum(1 for i in items if i["state"] == "menunggu"),
                           "total_persona": len(items)},
                "origins": sorted({i["origin"] for i in done}), "personas": items,
                "can_retry": bool(run and run["mode"] != "personal" and run["status"] in ("sebagian", "gagal"))}

    # ---- interview (F05) and quota (F14) --------------------------------------------------
    def quota_out(ctx, b, info):
        day, reset = store.local_day(info["timezone"])
        row = ctx.conn.execute("SELECT used FROM chat_usage WHERE business_id=%s AND usage_date=%s",
                               (b, day)).fetchone()
        used, lim = (row["used"] if row else 0), info["chat_daily_limit"]
        return {"limit": lim, "used": used, "remaining": None if lim is None else max(lim - used, 0),
                "reset_at": reset.isoformat(), "timezone": info["timezone"]}

    @app.get("/businesses/{b}/chat-quota")
    def chat_quota(b: str, ctx=Depends(authed)):
        require_member(ctx, b)
        return quota_out(ctx, b, biz(ctx, b))

    def persona_row(ctx, v, persona_id):
        pe = ctx.conn.execute("SELECT * FROM personas WHERE id=%s AND product_id=%s",
                              (_uuid(persona_id), v["product_id"])).fetchone()
        if not pe:
            raise _err(404, "Persona tidak ditemukan pada produk ini.")
        return pe

    def conversation_out(ctx, v, pe):
        conv = ctx.conn.execute("SELECT * FROM conversations WHERE product_id=%s AND version_id=%s AND "
                                "mode='persona' AND persona_id=%s", (v["product_id"], v["id"], pe["id"])).fetchone()
        msgs = [] if not conv else ctx.conn.execute(
            "SELECT id, seq, role, content, evidence_ids, origin, created_at, content_hash FROM messages "
            "WHERE conversation_id=%s ORDER BY seq", (conv["id"],)).fetchall()
        return {"conversation_id": conv and str(conv["id"]), "persona_id": str(pe["id"]),
                "version_id": str(v["id"]), "mode": "persona",
                "messages": [{"message_id": str(m["id"]), "seq": m["seq"], "role": m["role"], "content": m["content"],
                              "evidence_ids": [str(e) for e in m["evidence_ids"]], "origin": m["origin"],
                              "created_at": m["created_at"],
                              **{k: x for k, x in store.stale_info(m["content_hash"], v["content_hash"]).items()
                                 if k != "content_hash"}} for m in msgs]}

    @app.get("/businesses/{b}/products/{p}/versions/{n}/personas/{persona_id}/interview")
    def get_interview(b: str, p: str, n: int, persona_id: str, ctx=Depends(authed)):
        v = version_row(ctx, b, p, n)
        return conversation_out(ctx, v, persona_row(ctx, v, persona_id))

    @app.post("/businesses/{b}/products/{p}/versions/{n}/personas/{persona_id}/interview/messages", status_code=201)
    def send_interview(b: str, p: str, n: int, persona_id: str, body: MessageIn, ctx=Depends(authed)):
        v = version_row(ctx, b, p, n)
        pe = persona_row(ctx, v, persona_id)
        c, info = ctx.conn, biz(ctx, b)
        run = current_run(ctx, v["id"])  # the persona speaks from the CURRENT run's reaction and evidence only
        rx = run and store.reaction_ok(c, run["id"], pe["id"])
        if not rx:
            old = store.latest_run(c, v["id"])
            if old and old["content_hash"] != v["content_hash"]:
                raise _err(409, "Isi versi diubah setelah analisis terakhir; tanggapan persona yang lama tidak berlaku "
                                "untuk isi sekarang. Uji ulang dahulu.", code="retest_required")
            raise _err(409, "Tanggapan awal persona ini belum tersedia. Jalankan analisis terlebih dahulu.",
                       code="reaction_required")
        if run["mode"] == "personal":
            raise _err(409, "Analisis ini memakai mode pribadi. Wawancara dijalankan lewat sidekick.personal.",
                       code="personal_mode")
        provider, refusal = select_provider(settings, is_demo=info["is_demo"], requested=run["mode"],
                                            overrides=provider_overrides)
        if provider is None:
            raise _err(409, refusal, code="provider_unavailable")
        # quota first, in its own committed transaction, strictly before the model call
        ok, reset = store.reserve_chat(c, b, info["chat_daily_limit"], info["timezone"])
        if not ok:
            raise _err(429, "Batas pertanyaan hari ini sudah tercapai. Coba lagi setelah waktu reset.",
                       code="chat_quota", limit=info["chat_daily_limit"], reset_at=reset.isoformat(),
                       timezone=info["timezone"])
        day = store.local_day(info["timezone"])[0]
        conv = store.get_conversation(c, b, p, v["id"], pe["id"])
        history = [ChatTurn(role=m["role"], content=m["content"]) for m in c.execute(
            "SELECT role, content FROM messages WHERE conversation_id=%s AND content_hash=%s ORDER BY seq",
            (conv["id"], v["content_hash"]))]  # only what was said about THIS content is context
        inp = InterviewInput(
            version=store.version_in(v), persona=store.persona_ref(c, pe),
            initial_reaction={"attitude": rx["attitude"], "reason": rx["reason"], "quote": rx["quote"]},
            competitors=store.competitor_refs(c, run["id"]), history=history, message=body.message)
        cohort_ids = {str(x["id"]) for x in store.personas_of(c, p)}
        valid_ev = store.valid_evidence_ids(c, run["id"])
        c.commit()  # reservation + conversation are durable; no connection held during the model call
        err, out, res = None, None, None
        try:
            res = provider.interview(inp)
            out = validate_interview(res.data, expected_persona=str(pe["id"]), cohort_ids=cohort_ids,
                                     valid_evidence=valid_ev)
        except ProviderError as e:
            err = e.reason
        except ContractError as e:
            err = "Jawaban persona tidak memenuhi kontrak dan ditolak: " + "; ".join(e.problems[:3])
        except Exception:  # anything else must not keep the unit either
            log.exception("interview call failed unexpectedly")
            err = "Galat tak terduga pada layanan AI."
        rebind(ctx)

        def refuse(reason):
            if info["chat_daily_limit"] is not None:
                store.release_chat(c, b, info["timezone"], day)  # a failed call never consumes quota
            c.commit()
            return _err(502, reason + " Pesan Anda tidak terkirim dan kuota tidak terpakai.", code="provider_failed")
        if out is None:
            raise refuse(err)
        try:
            lock(c, str(conv["id"]))
            seq = c.execute("SELECT coalesce(max(seq),0)+1 AS s FROM messages WHERE conversation_id=%s",
                            (conv["id"],)).fetchone()["s"]
            m1 = c.execute("INSERT INTO messages (business_id, conversation_id, seq, role, content, run_id) "
                           "VALUES (%s,%s,%s,'owner',%s,%s) RETURNING id, created_at",
                           (b, conv["id"], seq, body.message, run["id"])).fetchone()
            m2 = c.execute("INSERT INTO messages (business_id, conversation_id, seq, role, content, evidence_ids, origin, "
                           "usage, run_id) VALUES (%s,%s,%s,'persona',%s,%s::uuid[],%s,%s::jsonb,%s) "
                           "RETURNING id, created_at",
                           (b, conv["id"], seq + 1, out.reply, out.evidence_ids, provider.persona_origin,
                            res.usage and store.json.dumps(res.usage), run["id"])).fetchone()
        except Exception:
            log.exception("storing the interview turn failed")
            c.rollback()
            rebind(ctx)
            raise refuse("Jawaban tidak dapat disimpan.") from None
        return {"conversation_id": str(conv["id"]), "persona_id": str(pe["id"]),
                "user_message": {"message_id": str(m1["id"]), "seq": seq, "role": "owner", "content": body.message},
                "reply": {"message_id": str(m2["id"]), "seq": seq + 1, "role": "persona", "content": out.reply,
                          "evidence_ids": out.evidence_ids, "origin": provider.persona_origin,
                          "provider": provider.provider, "model": (res.usage or {}).get("model") or provider.model},
                "quota": quota_out(ctx, b, info)}

    # ---- hypotheses (F05) ----------------------------------------------------------------
    @app.post("/businesses/{b}/products/{p}/versions/{n}/hypotheses", status_code=201)
    def save_hypothesis(b: str, p: str, n: int, body: HypothesisIn, ctx=Depends(authed)):
        v = version_row(ctx, b, p, n)
        c = ctx.conn
        run = current_run(ctx, v["id"])
        ids = list(dict.fromkeys(_uuid(m) for m in body.message_ids))
        found = c.execute(
            "SELECT m.id, cv.persona_id FROM messages m JOIN conversations cv ON cv.id=m.conversation_id "
            "WHERE m.id = ANY(%s::uuid[]) AND cv.version_id=%s AND cv.business_id=%s", (ids, v["id"], b)).fetchall()
        if len(found) != len(ids) or not run:
            raise _err(422, "Sebagian pesan tidak ditemukan pada versi produk ini.", code="bad_messages")
        personas = {str(f["persona_id"]) for f in found if f["persona_id"]}
        h = c.execute("INSERT INTO hypotheses (business_id, product_id, version_id, run_id, persona_id, statement, created_by) "
                      "VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id, created_at",
                      (b, p, v["id"], run["id"], next(iter(personas)) if len(personas) == 1 else None, body.statement,
                       ctx.user_id)).fetchone()
        for m in ids:
            c.execute("INSERT INTO hypothesis_messages (hypothesis_id, message_id, business_id) VALUES (%s,%s,%s)",
                      (h["id"], m, b))
        return {"hypothesis_id": str(h["id"]), "version_id": str(v["id"]), "run_id": str(run["id"]),
                "statement": body.statement,
                "message_ids": ids, "created_at": h["created_at"]}

    @app.get("/businesses/{b}/products/{p}/versions/{n}/hypotheses")
    def list_hypotheses(b: str, p: str, n: int, ctx=Depends(authed)):
        v = version_row(ctx, b, p, n)
        hs = ctx.conn.execute("SELECT * FROM hypotheses WHERE version_id=%s ORDER BY created_at", (v["id"],)).fetchall()
        out = []
        for h in hs:
            ms = ctx.conn.execute("SELECT m.id, m.content, m.origin FROM hypothesis_messages hm JOIN messages m "
                                  "ON m.id=hm.message_id WHERE hm.hypothesis_id=%s ORDER BY m.created_at", (h["id"],)).fetchall()
            out.append({"hypothesis_id": str(h["id"]), "run_id": str(h["run_id"]), "statement": h["statement"], "persona_id": h["persona_id"] and str(h["persona_id"]),
                        "created_at": h["created_at"],
                        "supporting_messages": [{"message_id": str(m["id"]), "content": m["content"], "origin": m["origin"]} for m in ms]})
        return {"hypotheses": out}

    # ---- evidence ------------------------------------------------------------------------
    @app.get("/businesses/{b}/evidence/{evidence_id}")
    def open_evidence(b: str, evidence_id: str, ctx=Depends(authed)):
        require_member(ctx, b)
        e = ctx.conn.execute("SELECT * FROM evidence WHERE id=%s AND business_id=%s AND product_id IN "
                             "(SELECT id FROM products WHERE deleted_at IS NULL)", (_uuid(evidence_id), b)).fetchone()
        if not e:
            raise _err(404, "Bukti tidak ditemukan.")
        mode = ctx.conn.execute("SELECT mode FROM analysis_runs WHERE id=%s", (e["run_id"],)).fetchone()["mode"]
        return {"evidence_id": str(e["id"]), "run_id": str(e["run_id"]), **store.verification_of(mode),
                "origin": e["origin"], "kind": e["kind"], "source_ref": e["source_ref"],
                "observed_at": e["observed_at"], "product_id": str(e["product_id"]), "version_id": str(e["version_id"]),
                "period_start": e["period_start"], "period_end": e["period_end"], "snippet": e["snippet"]}
