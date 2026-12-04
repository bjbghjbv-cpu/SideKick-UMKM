"""FastAPI app: auth, business, product profile and versions (T1b: F01, F02, F14 access)."""
import hashlib
from contextlib import asynccontextmanager
import json
import os
import secrets
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from decimal import Decimal
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .analysis_api import mount_analysis
from .config import Settings
from .daily import mount_daily
from .datachat_api import mount_datachat
from .db import make_pool
from .ops_api import mount_ops
from .plans import features_out, mount_plans
from .pos_api import mount_pos
from .postrelease_api import mount_postrelease
from .review_api import mount_review
from .schemas import (DraftIn, LoginIn, ProductEditIn, ProductIn, RegisterIn,
                      ResetConfirmIn, ResetRequestIn, VersionPatchIn)

SESSION_DAYS = 30
RESET_MINUTES = 60
# plan -> (persona_limit, product_limit, chat_daily_limit); None = unlimited
PLANS = {"gratis": (3, 1, 10)}
LOGIN_MAX_FAILS, LOGIN_WINDOW = 5, 600

_ph = PasswordHasher()
_DUMMY_HASH = _ph.hash("dummy-password-for-timing")


def _h(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _canon(o):  # 45000 and 45000.00 are the same request
    return str(o.quantize(Decimal("0.01"))) if isinstance(o, Decimal) else o.value

def _err(status: int, message: str, **extra) -> HTTPException:
    return HTTPException(status, {"message": message, **extra})


@dataclass
class Ctx:
    conn: psycopg.Connection
    user_id: str


def create_app(database_url: str, cors_origins: list[str] | None = None,
               outbox_dir: Path | None = None, settings: Settings | None = None,
               provider_overrides: dict | None = None, pos_overrides: dict | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    # shortcut: login throttle lives in process memory; move to the DB/Redis with several workers.
    fails: dict[str, deque] = defaultdict(deque)

    pool = make_pool(database_url)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        pool.close()

    app = FastAPI(title="SIDEKICK API", version="0.1.0", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=cors_origins or [], allow_methods=["*"],
                       allow_headers=["Authorization", "Content-Type", "Idempotency-Key"])

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        msgs = {
            "missing": "Wajib diisi", "string_too_short": "Wajib diisi",
            "string_too_long": "Terlalu panjang", "greater_than_equal": "Tidak boleh negatif",
            "less_than_equal": "Nilai terlalu besar", "enum": "Pilihan tidak valid",
            "decimal_parsing": "Harus berupa angka", "decimal_type": "Harus berupa angka",
            "decimal_max_places": "Maksimal 2 angka desimal", "decimal_max_digits": "Angka terlalu besar",
            "bool_parsing": "Harus benar atau salah", "int_parsing": "Harus berupa bilangan bulat",
            "json_invalid": "Isi permintaan bukan JSON yang valid", "dict_type": "Harus berupa objek",
            "list_type": "Harus berupa daftar", "string_type": "Harus berupa teks",
        }
        errors = []
        for e in exc.errors():
            n = (e.get("ctx") or {}).get("min_length", 1)
            if e["type"] == "string_too_short" and n > 1:
                msg = f"Minimal {n} karakter"
            elif e["type"] == "value_error":
                msg = e["msg"].removeprefix("Value error, ")
            else:
                msg = msgs.get(e["type"], "Isian tidak valid")
            errors.append({"field": ".".join(str(x) for x in e["loc"][1:]) or "body", "message": msg})
        return JSONResponse({"errors": errors}, status_code=422)

    @app.exception_handler(HTTPException)
    async def _http(_: Request, exc: HTTPException):
        body = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
        return JSONResponse(body, status_code=exc.status_code, headers=exc.headers)

    # ---- auth plumbing -------------------------------------------------------------------
    def authed(authorization: str | None = Header(None)):
        scheme, _, token = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise _err(401, "Silakan masuk terlebih dahulu.")
        with pool.connection() as conn:
            row = conn.execute("SELECT user_id FROM sessions WHERE token_hash=%s AND expires_at>now()",
                               (_h(token),)).fetchone()
            if not row:
                raise _err(401, "Sesi berakhir. Silakan masuk kembali.")
            uid = str(row["user_id"])
            conn.execute("SELECT set_config('app.user_id', %s, true)", (uid,))
            yield Ctx(conn, uid)

    def require_member(ctx: Ctx, business_id: str) -> None:
        try:
            ok = ctx.conn.execute("SELECT 1 FROM business_members WHERE business_id=%s AND user_id=%s",
                                  (business_id, ctx.user_id)).fetchone()
        except psycopg.errors.InvalidTextRepresentation:
            ok = None
        if not ok:
            raise _err(403, "Anda tidak memiliki akses ke usaha ini.")

    def new_session(conn, uid: str) -> str:
        token = secrets.token_urlsafe(32)
        conn.execute("INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (%s,%s,%s)",
                     (_h(token), uid, datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)))
        return token

    # ---- serialisers ---------------------------------------------------------------------
    def business_out(conn, business_id: str) -> dict:
        row = conn.execute(
            """SELECT b.id AS business_id, b.name, b.is_demo, b.timezone, e.plan, e.tester, e.persona_limit, e.product_limit,
                      e.chat_daily_limit,
                      (SELECT count(*) FROM products p WHERE p.business_id=b.id AND p.deleted_at IS NULL) AS product_count
               FROM businesses b JOIN entitlements e ON e.business_id=b.id WHERE b.id=%s""",
            (business_id,)).fetchone()
        return {**row, "features": features_out(row)}

    def version_out(conn, v: dict) -> dict:
        vs = conn.execute("SELECT name, price, unit FROM variants WHERE version_id=%s ORDER BY position",
                          (v["id"],)).fetchall()
        return {
            "version_id": v["id"], "version_no": v["version_no"], "product_id": v["product_id"],
            "business_id": v["business_id"], "stage": v["stage"], "name": v["name"],
            "description": v["description"], "industry": v["industry"], "price": str(v["price"]),
            "currency": v["currency"], "unit": v["unit"], "target": v["target"], "region": v["region"],
            "variants": [{"name": x["name"], "price": None if x["price"] is None else str(x["price"]),
                          "unit": x["unit"]} for x in vs],
            "created_at": v["created_at"], "analysed": v["analysed_at"] is not None,
            "content_rev": v["content_rev"], "content_hash": v["content_hash"], "updated_at": v["updated_at"],
        }

    def product_out(conn, business_id: str, product_id: str) -> dict:
        vs = conn.execute("SELECT * FROM product_versions WHERE product_id=%s AND business_id=%s "
                          "AND deleted_at IS NULL ORDER BY version_no DESC", (product_id, business_id)).fetchall()
        if not vs:
            raise _err(404, "Produk tidak ditemukan.")
        return {"product_id": product_id, "business_id": business_id,
                "version_count": len(vs), "version_nos": sorted(v["version_no"] for v in vs),
                "next_version_no": conn.execute("SELECT max(version_no)+1 AS n FROM product_versions WHERE product_id=%s",
                                                (product_id,)).fetchone()["n"],
                "latest_version": version_out(conn, vs[0])}

    def insert_version(conn, uid, business_id, product_id, no, body: ProductIn):
        v = conn.execute(
            """INSERT INTO product_versions (business_id, product_id, version_no, stage, industry, name,
               description, price, currency, unit, target, region, created_by, content_hash)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'') RETURNING *""",
            (business_id, product_id, no, body.stage.value, body.industry.value, body.name,
             body.description, body.price, body.currency, body.unit, body.target, body.region or None, uid)).fetchone()
        for i, var in enumerate(body.variants):
            conn.execute("INSERT INTO variants (business_id, version_id, position, name, price, unit) "
                         "VALUES (%s,%s,%s,%s,%s,%s)", (business_id, v["id"], i, var.name, var.price, var.unit))
        # the hash covers the variants, so it is set once they exist
        conn.execute("UPDATE product_versions SET content_hash=version_content_hash(id) WHERE id=%s", (v["id"],))

    def lock(conn, key: str):
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (key,))

    # ---- routes: health, auth ------------------------------------------------------------
    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/auth/register", status_code=201)
    def register(body: RegisterIn):
        try:
            with pool.connection() as conn:
                uid = str(conn.execute(
                    "INSERT INTO users (email, owner_name, password_hash, consented_at) "
                    "VALUES (%s,%s,%s,now()) RETURNING id",
                    (body.email, body.owner_name, _ph.hash(body.password))).fetchone()["id"])
                conn.execute("SELECT set_config('app.user_id', %s, true)", (uid,))
                bid = str(conn.execute("INSERT INTO businesses (name, created_by) VALUES (%s,%s) RETURNING id",
                                       (body.business_name, uid)).fetchone()["id"])
                conn.execute("INSERT INTO business_members (business_id, user_id) VALUES (%s,%s)", (bid, uid))
                pl, pr, ch = PLANS["gratis"]
                conn.execute("INSERT INTO entitlements (business_id, plan, persona_limit, product_limit, "
                             "chat_daily_limit) VALUES (%s,'gratis',%s,%s,%s)", (bid, pl, pr, ch))
                token = new_session(conn, uid)
                return {"token": token, "user": {"user_id": uid, "email": body.email,
                                                 "owner_name": body.owner_name},
                        "businesses": [business_out(conn, bid)]}
        except psycopg.errors.UniqueViolation:
            raise HTTPException(409, {"message": "Email sudah terdaftar.",
                                      "errors": [{"field": "email", "message": "Email sudah terdaftar"}]})

    @app.post("/auth/login")
    def login(body: LoginIn, request: Request):
        email = body.email.strip().lower()
        key = f"{email}|{request.client.host if request.client else ''}"
        now = time.monotonic()
        q = fails[key]
        while q and now - q[0] > LOGIN_WINDOW:
            q.popleft()
        if len(q) >= LOGIN_MAX_FAILS:
            raise HTTPException(429, {"message": "Terlalu banyak percobaan masuk. Coba lagi beberapa menit lagi."},
                                headers={"Retry-After": str(int(LOGIN_WINDOW - (now - q[0])) + 1)})
        with pool.connection() as conn:
            u = conn.execute("SELECT id, email, owner_name, password_hash FROM users WHERE lower(email)=%s",
                             (email,)).fetchone()
            try:
                _ph.verify(u["password_hash"] if u else _DUMMY_HASH, body.password)
                ok = u is not None
            except VerifyMismatchError:
                ok = False
            if not ok:
                q.append(now)
                raise _err(401, "Email atau kata sandi salah.")
            fails.pop(key, None)
            uid = str(u["id"])
            conn.execute("SELECT set_config('app.user_id', %s, true)", (uid,))
            token = new_session(conn, uid)
            bs = conn.execute("SELECT business_id FROM business_members WHERE user_id=%s", (uid,)).fetchall()
            return {"token": token,
                    "user": {"user_id": uid, "email": u["email"], "owner_name": u["owner_name"]},
                    "businesses": [business_out(conn, str(b["business_id"])) for b in bs]}

    @app.post("/auth/logout", status_code=204)
    def logout(authorization: str | None = Header(None)):
        _, _, token = (authorization or "").partition(" ")
        with pool.connection() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash=%s", (_h(token),))
        return Response(status_code=204)

    @app.post("/auth/password-reset/request", status_code=202)
    def reset_request(body: ResetRequestIn):
        with pool.connection() as conn:
            u = conn.execute("SELECT id FROM users WHERE lower(email)=%s", (body.email,)).fetchone()
            if u:
                token = secrets.token_urlsafe(32)
                conn.execute("INSERT INTO password_resets (token_hash, user_id, expires_at) VALUES (%s,%s,%s)",
                             (_h(token), u["id"], datetime.now(timezone.utc) + timedelta(minutes=RESET_MINUTES)))
                if outbox_dir:  # dev only: there is no mail provider
                    outbox_dir.mkdir(parents=True, exist_ok=True)
                    with (outbox_dir / "password_resets.jsonl").open("a", encoding="utf-8") as f:
                        f.write(json.dumps({"email": body.email, "token": token,
                                            "at": datetime.now(timezone.utc).isoformat()}) + "\n")
        return {"message": "Jika email terdaftar, petunjuk pemulihan kata sandi telah dikirim."}

    @app.post("/auth/password-reset/confirm")
    def reset_confirm(body: ResetConfirmIn):
        with pool.connection() as conn:
            # atomic claim: a concurrent confirm blocks on the row lock, then matches zero rows
            r = conn.execute("UPDATE password_resets SET used_at=now() WHERE token_hash=%s AND used_at IS NULL "
                             "AND expires_at>now() RETURNING user_id", (_h(body.token),)).fetchone()
            if not r:
                raise _err(400, "Tautan pemulihan tidak valid atau sudah kedaluwarsa.")
            conn.execute("UPDATE users SET password_hash=%s WHERE id=%s", (_ph.hash(body.new_password), r["user_id"]))
            conn.execute("DELETE FROM sessions WHERE user_id=%s", (r["user_id"],))
        return {"message": "Kata sandi diperbarui. Silakan masuk."}

    @app.post("/auth/google", status_code=501)
    def google():
        raise _err(501, "Masuk dengan Google belum dikonfigurasi.", code="google_not_configured")

    # ---- routes: me, business ------------------------------------------------------------
    @app.get("/me")
    def me(ctx: Ctx = Depends(authed)):
        u = ctx.conn.execute("SELECT id, email, owner_name, notifications_enabled FROM users WHERE id=%s", (ctx.user_id,)).fetchone()
        bs = ctx.conn.execute("SELECT business_id FROM business_members WHERE user_id=%s", (ctx.user_id,)).fetchall()
        return {"user": {"user_id": str(u["id"]), "email": u["email"], "owner_name": u["owner_name"],
                         "notifications_enabled": u["notifications_enabled"]},
                "businesses": [business_out(ctx.conn, str(b["business_id"])) for b in bs]}

    @app.get("/businesses/{business_id}")
    def get_business(business_id: str, ctx: Ctx = Depends(authed)):
        require_member(ctx, business_id)
        return business_out(ctx.conn, business_id)

    # ---- routes: products ----------------------------------------------------------------
    @app.post("/businesses/{business_id}/products", status_code=201)
    def create_product(business_id: str, body: ProductIn, response: Response,
                       idempotency_key: str | None = Header(None, max_length=100),
                       ctx: Ctx = Depends(authed)):
        require_member(ctx, business_id)
        c = ctx.conn
        lock(c, business_id)  # serialises double clicks and the quota check per business
        body_hash = hashlib.sha256(json.dumps(body.model_dump(), sort_keys=True, default=_canon).encode()).hexdigest()
        if idempotency_key:
            old = c.execute("SELECT id, idempotency_hash FROM products WHERE business_id=%s AND idempotency_key=%s",
                            (business_id, idempotency_key)).fetchone()
            if old:
                if old["idempotency_hash"] not in (None, body_hash):
                    raise _err(409, "Produk sebelumnya dengan kunci ini sudah tersimpan dengan isian berbeda.",
                               code="idempotency_mismatch", product_id=str(old["id"]))
                response.status_code = 200
                return product_out(c, business_id, str(old["id"]))
        lim = c.execute("SELECT product_limit FROM entitlements WHERE business_id=%s", (business_id,)).fetchone()
        n = c.execute("SELECT count(*) AS n FROM products WHERE business_id=%s AND deleted_at IS NULL",
                      (business_id,)).fetchone()["n"]  # a deleted product frees its place (data is kept, unreadable)
        if lim and lim["product_limit"] is not None and n >= lim["product_limit"]:
            raise _err(403, f"Paket Gratis dibatasi {lim['product_limit']} produk. Revisi tidak dihitung "
                            "sebagai produk baru; tingkatkan paket untuk menambah produk.",
                       code="product_quota", limit=lim["product_limit"])
        pid = str(c.execute("INSERT INTO products (business_id, created_by, idempotency_key, idempotency_hash) "
                            "VALUES (%s,%s,%s,%s) RETURNING id",
                            (business_id, ctx.user_id, idempotency_key,
                             body_hash if idempotency_key else None)).fetchone()["id"])
        insert_version(c, ctx.user_id, business_id, pid, 1, body)
        c.execute("DELETE FROM product_drafts WHERE business_id=%s AND user_id=%s AND product_id IS NULL",
                  (business_id, ctx.user_id))
        return product_out(c, business_id, pid)

    @app.get("/businesses/{business_id}/products")
    def list_products(business_id: str, ctx: Ctx = Depends(authed)):
        require_member(ctx, business_id)
        ids = ctx.conn.execute("SELECT id FROM products WHERE business_id=%s AND deleted_at IS NULL ORDER BY created_at, id",
                               (business_id,)).fetchall()
        return {"products": [product_out(ctx.conn, business_id, str(i["id"])) for i in ids]}

    def product_path(ctx: Ctx, business_id: str, product_id: str) -> None:
        require_member(ctx, business_id)
        try:
            ok = ctx.conn.execute("SELECT 1 FROM products WHERE id=%s AND business_id=%s AND deleted_at IS NULL",
                                  (product_id, business_id)).fetchone()
        except psycopg.errors.InvalidTextRepresentation:
            ok = None
        if not ok:
            raise _err(404, "Produk tidak ditemukan.")

    @app.get("/businesses/{business_id}/products/{product_id}")
    def get_product(business_id: str, product_id: str, ctx: Ctx = Depends(authed)):
        product_path(ctx, business_id, product_id)
        return product_out(ctx.conn, business_id, product_id)

    @app.put("/businesses/{business_id}/products/{product_id}")
    def edit_product(business_id: str, product_id: str, body: ProductEditIn, ctx: Ctx = Depends(authed)):
        product_path(ctx, business_id, product_id)
        c = ctx.conn
        lock(c, product_id)
        latest = c.execute("SELECT max(version_no) AS n FROM product_versions WHERE product_id=%s AND deleted_at IS NULL",
                           (product_id,)).fetchone()["n"]
        if body.base_version != latest:
            raise _err(409, "Versi dasar sudah usang. Muat versi terbaru lalu ulangi perubahan.",
                       code="stale_version", latest_version_no=latest)
        nxt = c.execute("SELECT max(version_no)+1 AS n FROM product_versions WHERE product_id=%s",
                        (product_id,)).fetchone()["n"]  # numbers of deleted versions are never reused
        insert_version(c, ctx.user_id, business_id, product_id, nxt, body)
        # revision draft is consumed by the save itself (no second client request to fail)
        c.execute("DELETE FROM product_drafts WHERE business_id=%s AND user_id=%s AND product_id=%s",
                  (business_id, ctx.user_id, product_id))
        return product_out(c, business_id, product_id)

    @app.get("/businesses/{business_id}/products/{product_id}/versions")
    def list_versions(business_id: str, product_id: str, ctx: Ctx = Depends(authed)):
        product_path(ctx, business_id, product_id)
        vs = ctx.conn.execute("SELECT * FROM product_versions WHERE product_id=%s AND deleted_at IS NULL "
                              "ORDER BY version_no", (product_id,)).fetchall()
        return {"versions": [version_out(ctx.conn, v) for v in vs]}

    @app.get("/businesses/{business_id}/products/{product_id}/versions/{version_no}")
    def get_version(business_id: str, product_id: str, version_no: int, ctx: Ctx = Depends(authed)):
        product_path(ctx, business_id, product_id)
        v = ctx.conn.execute("SELECT * FROM product_versions WHERE product_id=%s AND version_no=%s "
                             "AND deleted_at IS NULL", (product_id, version_no)).fetchone()
        if not v:
            raise _err(404, "Versi tidak ditemukan.")
        return version_out(ctx.conn, v)

    # ---- routes: edit a version in place (R1) --------------------------------------------
    PATCH_COLS = ("name", "description", "industry", "price", "unit", "target", "region")

    @app.patch("/businesses/{business_id}/products/{product_id}/versions/{version_no}")
    def patch_version(business_id: str, product_id: str, version_no: int, body: VersionPatchIn,
                      ctx: Ctx = Depends(authed)):
        """Same id and number. No material change = no-op (nothing touched, no AI). A real change bumps content_rev and
        the content hash; results made for the old content stay readable but are no longer current (needs_retest)."""
        product_path(ctx, business_id, product_id)
        c = ctx.conn
        v = c.execute("SELECT * FROM product_versions WHERE product_id=%s AND version_no=%s AND deleted_at IS NULL",
                      (product_id, version_no)).fetchone()
        if not v:
            raise _err(404, "Versi tidak ditemukan.")
        lock(c, str(v["id"]))  # the same per-version lock a starting analysis takes
        v = c.execute("SELECT * FROM product_versions WHERE id=%s", (v["id"],)).fetchone()
        sent = body.model_dump(exclude_none=True)
        if "industry" in sent:
            sent["industry"] = sent["industry"].value
        if "region" in sent:
            sent["region"] = sent["region"] or None
        changes = {k: val for k, val in sent.items() if v[k] != val}
        if not changes:
            return version_out(c, v)
        cols = ", ".join(f"{k}=%s" for k in changes)
        c.execute(f"UPDATE product_versions SET {cols}, content_rev=content_rev+1, updated_at=now() WHERE id=%s",
                  (*changes.values(), v["id"]))
        v = c.execute("UPDATE product_versions SET content_hash=version_content_hash(id) WHERE id=%s RETURNING *",
                      (v["id"],)).fetchone()
        retire_stale_results(c, v)
        return version_out(c, v)

    def retire_stale_results(c, v):
        """Results of the old content stop being current (kept, readable); a still-running one is stopped so it can
        never finish into the new content. Going back to earlier content makes its finished run current again."""
        h, vid = v["content_hash"], v["id"]
        c.execute("UPDATE analysis_runs SET is_current=false WHERE version_id=%s AND is_current AND content_hash<>%s",
                  (vid, h))
        c.execute("UPDATE analysis_runs SET status='gagal', finished_at=now(), updated_at=now(), failure_reason=%s "
                  "WHERE version_id=%s AND status IN ('antre','berjalan') AND content_hash<>%s",
                  ("Dihentikan: isi versi diubah saat analisis berjalan. Uji ulang untuk isi yang sekarang.", vid, h))
        c.execute("UPDATE recommendation_runs SET status='gagal', hold_reason=%s, finished_at=now(), updated_at=now() "
                  "WHERE version_id=%s AND status IN ('berjalan','menunggu_pemilik') AND content_hash<>%s",
                  ("Dihentikan: isi versi diubah saat rekomendasi disusun. Susun ulang untuk isi yang sekarang.", vid, h))
        c.execute("UPDATE analysis_runs SET is_current=true WHERE id=(SELECT id FROM analysis_runs WHERE version_id=%s "
                  "AND content_hash=%s AND status IN ('selesai','sebagian') ORDER BY created_at DESC, id LIMIT 1) "
                  "AND NOT EXISTS (SELECT 1 FROM analysis_runs WHERE version_id=%s AND is_current)", (vid, h, vid))

    # ---- routes: delete (soft: the owner's data stays, it is only unreadable) ---------------
    def product_any(ctx: Ctx, business_id: str, product_id: str) -> dict:
        require_member(ctx, business_id)
        try:
            row = ctx.conn.execute("SELECT id, deleted_at FROM products WHERE id=%s AND business_id=%s",
                                   (product_id, business_id)).fetchone()
        except psycopg.errors.InvalidTextRepresentation:
            row = None
        if not row:
            raise _err(404, "Produk tidak ditemukan.")
        return row

    IMPACT_NOTE = ("Dihapus dari daftar dan tidak dapat dibuka lagi. Data terkait tetap tersimpan di server "
                   "tetapi tidak dibaca aplikasi.")

    def count(c, sql: str, *a) -> int:
        return c.execute(sql, a).fetchone()["n"]

    @app.get("/businesses/{business_id}/products/{product_id}/delete-impact")
    def product_delete_impact(business_id: str, product_id: str, ctx: Ctx = Depends(authed)):
        product_path(ctx, business_id, product_id)
        c = ctx.conn
        by = lambda t: count(c, f"SELECT count(*) AS n FROM {t} WHERE product_id=%s", product_id)  # noqa: E731
        return {"product_id": product_id, "soft_delete": True, "note": IMPACT_NOTE,
                "versions": count(c, "SELECT count(*) AS n FROM product_versions WHERE product_id=%s AND deleted_at IS NULL",
                                  product_id),
                "personas": by("personas"), "analysis_runs": by("analysis_runs"),
                "recommendation_runs": by("recommendation_runs"), "real_tests": by("real_tests"),
                "customer_reviews": by("customer_reviews"), "transactions": by("transactions"),
                "stock_snapshots": by("stock_snapshots"), "data_imports": by("data_imports"),
                "whatif_scenarios": by("whatif_scenarios"), "ops_plans": by("ops_plans")}

    @app.delete("/businesses/{business_id}/products/{product_id}", status_code=204)
    def delete_product(business_id: str, product_id: str, ctx: Ctx = Depends(authed)):
        row = product_any(ctx, business_id, product_id)
        if row["deleted_at"] is None:  # a repeat is a quiet 204
            lock(ctx.conn, product_id)
            ctx.conn.execute("UPDATE products SET deleted_at=now() WHERE id=%s AND business_id=%s AND deleted_at IS NULL",
                             (product_id, business_id))
        return Response(status_code=204)

    @app.get("/businesses/{business_id}/products/{product_id}/versions/{version_no}/delete-impact")
    def version_delete_impact(business_id: str, product_id: str, version_no: int, ctx: Ctx = Depends(authed)):
        product_path(ctx, business_id, product_id)
        c = ctx.conn
        v = c.execute("SELECT id FROM product_versions WHERE product_id=%s AND version_no=%s AND deleted_at IS NULL",
                      (product_id, version_no)).fetchone()
        if not v:
            raise _err(404, "Versi tidak ditemukan.")
        by = lambda t: count(c, f"SELECT count(*) AS n FROM {t} WHERE version_id=%s", v["id"])  # noqa: E731
        alive = count(c, "SELECT count(*) AS n FROM product_versions WHERE product_id=%s AND deleted_at IS NULL", product_id)
        return {"product_id": product_id, "version_no": version_no, "soft_delete": True, "is_last": alive <= 1,
                "note": IMPACT_NOTE + " Versi lain dan data produk (ulasan, transaksi, stok) tidak berubah.",
                "analysis_runs": by("analysis_runs"), "recommendation_runs": by("recommendation_runs"),
                "real_tests": by("real_tests"), "hypotheses": by("hypotheses"),
                "messages": count(c, "SELECT count(*) AS n FROM messages m JOIN conversations cv ON cv.id=m.conversation_id "
                                     "WHERE cv.version_id=%s", v["id"])}

    @app.delete("/businesses/{business_id}/products/{product_id}/versions/{version_no}", status_code=204)
    def delete_version(business_id: str, product_id: str, version_no: int, ctx: Ctx = Depends(authed)):
        product_path(ctx, business_id, product_id)
        c = ctx.conn
        lock(c, product_id)
        v = c.execute("SELECT id, deleted_at FROM product_versions WHERE product_id=%s AND version_no=%s",
                      (product_id, version_no)).fetchone()
        if not v:
            raise _err(404, "Versi tidak ditemukan.")
        if v["deleted_at"] is None:
            alive = count(c, "SELECT count(*) AS n FROM product_versions WHERE product_id=%s AND deleted_at IS NULL", product_id)
            if alive <= 1:
                raise _err(409, "Ini versi terakhir produk. Hapus produknya bila memang ingin menghapus semuanya.",
                           code="last_version")
            c.execute("UPDATE product_versions SET deleted_at=now() WHERE id=%s", (v["id"],))
        return Response(status_code=204)

    # ---- routes: drafts ------------------------------------------------------------------
    @app.put("/businesses/{business_id}/product-draft")
    def save_draft(business_id: str, body: DraftIn, product_id: str | None = None, ctx: Ctx = Depends(authed)):
        require_member(ctx, business_id)
        if len(json.dumps(body.data)) > 50_000:
            raise _err(413, "Draf terlalu besar.")
        c = ctx.conn
        if product_id:
            product_path(ctx, business_id, product_id)
            lock(c, product_id)  # same lock as edit_product: a late autosave waits for the save
            base = body.data.get("base_version")
            latest = c.execute("SELECT max(version_no) AS n FROM product_versions WHERE product_id=%s AND deleted_at IS NULL",
                               (product_id,)).fetchone()["n"]
            if isinstance(base, int) and base < latest:
                return {"saved": False, "reason": "stale_base"}
        else:
            lock(c, business_id)  # same lock as create_product
            k = body.data.get("idempotency_key")
            if k and c.execute("SELECT 1 FROM products WHERE business_id=%s AND idempotency_key=%s",
                               (business_id, str(k))).fetchone():
                return {"saved": False, "reason": "already_created"}
        c.execute(
            """INSERT INTO product_drafts (business_id, user_id, product_id, data) VALUES (%s,%s,%s,%s::jsonb)
               ON CONFLICT (business_id, user_id, coalesce(product_id, '00000000-0000-0000-0000-000000000000'::uuid))
               DO UPDATE SET data=EXCLUDED.data, updated_at=now()""",
            (business_id, ctx.user_id, product_id, json.dumps(body.data)))
        return {"saved": True}

    @app.get("/businesses/{business_id}/product-draft")
    def load_draft(business_id: str, product_id: str | None = None, ctx: Ctx = Depends(authed)):
        if product_id:
            product_path(ctx, business_id, product_id)
        else:
            require_member(ctx, business_id)
        r = ctx.conn.execute(
            "SELECT data, updated_at FROM product_drafts WHERE business_id=%s AND user_id=%s "
            "AND product_id IS NOT DISTINCT FROM %s", (business_id, ctx.user_id, product_id)).fetchone()
        return {"data": r["data"], "updated_at": r["updated_at"]} if r else {"data": None}

    mount_analysis(app, pool=pool, authed=authed, require_member=require_member, product_path=product_path,
                   lock=lock, settings=settings, provider_overrides=provider_overrides)
    mount_review(app, pool=pool, authed=authed, require_member=require_member, product_path=product_path,
                 lock=lock, settings=settings, provider_overrides=provider_overrides)
    mount_postrelease(app, pool=pool, authed=authed, require_member=require_member, product_path=product_path,
                      lock=lock, settings=settings, provider_overrides=provider_overrides)
    mount_pos(app, authed=authed, product_path=product_path, lock=lock, overrides=pos_overrides)
    mount_ops(app, pool=pool, authed=authed, require_member=require_member, product_path=product_path,
              lock=lock, settings=settings, provider_overrides=provider_overrides)
    mount_datachat(app, pool=pool, authed=authed, require_member=require_member, product_path=product_path,
                   lock=lock, settings=settings, provider_overrides=provider_overrides)
    mount_daily(app, authed=authed, require_member=require_member)
    mount_plans(app, authed=authed, require_member=require_member)
    return app


def app_from_env() -> FastAPI:
    """Entry point for `uvicorn --factory sidekick.app:app_from_env`."""
    origins = [o.strip() for o in os.environ.get("CORS_ORIGINS", "").split(",") if o.strip()]
    outbox = os.environ.get("DEV_OUTBOX_DIR")
    return create_app(os.environ["DATABASE_URL"], origins, Path(outbox) if outbox else None)
