"""F14: plan gating (the backend is the source of truth) and Kemitraan mentor links.

Gratis  : 1 product, 3 personas, 10 chatbot questions per local day. Existing data stays readable; imports stay open
          (decision: a free user must be able to start with real data).
Pro     : unlimited products, review/sales analysis, stock planning, What-If saving, Ringkasan Harian, interpretations.
Kemitraan: Pro features plus a mentor account (consent-based progress reports of mentee businesses).
penguji_hackathon is the `tester` flag (5 personas) and does not change any other limit or feature.
There is no payment gateway: plans are set by `python -m sidekick.admin plan <email> gratis|pro|kemitraan`.
"""
import psycopg
from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field

PRO_PLANS = ("pro", "kemitraan")
FEATURES = {
    "analisis_ulasan": "Analisis ulasan", "prakiraan": "Prakiraan penjualan", "rencana": "Perencanaan stok",
    "skenario": "Simpan skenario What-If", "ringkasan_harian": "Ringkasan Harian", "tafsiran": "Tafsiran rekomendasi",
}


def entitlement(conn, business_id) -> dict:
    return conn.execute("SELECT plan, tester, persona_limit, product_limit, chat_daily_limit FROM entitlements WHERE business_id=%s",
                        (business_id,)).fetchone() or {"plan": "gratis", "tester": False, "persona_limit": 3,
                                                       "product_limit": 1, "chat_daily_limit": 10}


def is_pro(ent: dict) -> bool:
    return ent["plan"] in PRO_PLANS


def require_pro(conn, business_id, feature: str) -> None:
    """Call after the membership check, so another business gets 403 before it learns anything about our plan."""
    ent = entitlement(conn, business_id)
    if not is_pro(ent):
        raise HTTPException(402, {
            "message": f"{FEATURES[feature]} adalah fitur Pro. Paket Gratis tetap bisa mengimpor data, membaca hasil yang sudah ada, "
                       "menjalankan analisis persona untuk 1 produk, dan bertanya 10 kali per hari.",
            "code": "plan_required", "feature": feature, "plan": ent["plan"], "required": "pro"})


def features_out(ent: dict) -> dict:
    return {"pro": is_pro(ent), "kemitraan": ent["plan"] == "kemitraan", "tester": bool(ent["tester"])}


class InviteIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)


class AcceptIn(BaseModel):
    business_id: str


def _err(status, message, **extra):
    return HTTPException(status, {"message": message, **extra})


def mount_plans(app, *, authed, require_member):
    def mentor_business(ctx):
        """The caller's Kemitraan business, or 402."""
        row = ctx.conn.execute(
            "SELECT e.business_id FROM entitlements e JOIN business_members m ON m.business_id=e.business_id "
            "WHERE m.user_id=%s AND e.plan='kemitraan' ORDER BY e.updated_at LIMIT 1", (ctx.user_id,)).fetchone()
        if not row:
            raise HTTPException(402, {"message": "Akun pendamping memerlukan paket Kemitraan.", "code": "plan_required",
                                      "required": "kemitraan"})
        return row["business_id"]

    def link_out(r, side):
        out = {"id": str(r["id"]), "status": r["status"], "created_at": r["created_at"], "decided_at": r["decided_at"]}
        if side == "mentor":
            out["invited_email"] = r["invited_email"]
            out["business_name"] = r.get("mentee_name")
        else:
            out["partner_name"] = r.get("partner_name")
            out["mentee_business_id"] = r["mentee_business_id"] and str(r["mentee_business_id"])
        return out

    # ---- mentor side -------------------------------------------------------------------------
    @app.post("/partner/invitations", status_code=201)
    def invite(body: InviteIn, ctx=Depends(authed)):
        pb = mentor_business(ctx)
        email = body.email.strip().lower()
        if "@" not in email or " " in email:
            raise HTTPException(422, {"message": "Email tidak valid.", "errors": [{"field": "email", "message": "Email tidak valid"}]})
        try:
            r = ctx.conn.execute("INSERT INTO partner_links (partner_user_id, partner_business_id, invited_email) VALUES (%s,%s,%s) RETURNING *",
                                 (ctx.user_id, pb, email)).fetchone()
        except psycopg.errors.UniqueViolation:
            raise _err(409, "Undangan atau izin untuk email ini sudah ada.", code="invite_exists") from None
        # same answer whether or not the email has an account: the mentor learns nothing about who is registered
        return link_out(r, "mentor")

    @app.get("/partner/invitations")
    def mentor_links(ctx=Depends(authed)):
        mentor_business(ctx)
        rows = ctx.conn.execute(
            "SELECT l.*, (SELECT name FROM businesses WHERE id=l.mentee_business_id) AS mentee_name FROM partner_links l "
            "WHERE l.partner_user_id=%s ORDER BY l.created_at DESC", (ctx.user_id,)).fetchall()
        return {"invitations": [link_out(r, "mentor") for r in rows]}

    @app.post("/partner/invitations/{lid}/revoke")
    def mentor_revoke(lid: str, ctx=Depends(authed)):
        r = ctx.conn.execute("UPDATE partner_links SET status='dicabut', decided_at=now() WHERE id=%s::uuid AND partner_user_id=%s "
                             "AND status IN ('diundang','aktif') RETURNING *", (_uuid(lid), ctx.user_id)).fetchone()
        if not r:
            raise _err(404, "Undangan tidak ditemukan.")
        return link_out(r, "mentor")

    @app.get("/partner/mentees")
    def mentees(ctx=Depends(authed)):
        mentor_business(ctx)
        rows = ctx.conn.execute(
            "SELECT l.id FROM partner_links l WHERE l.partner_user_id=%s AND l.status='aktif' ORDER BY l.decided_at", (ctx.user_id,)).fetchall()
        out = []
        for r in rows:
            rep = ctx.conn.execute("SELECT partner_report(%s) AS r", (r["id"],)).fetchone()["r"]
            if rep:
                out.append({"link_id": str(r["id"]), **rep})
        return {"mentees": out, "note": "Hanya ringkasan jumlah dan status. Teks ulasan dan data pelanggan tidak dibagikan."}

    # ---- owner side --------------------------------------------------------------------------
    @app.get("/me/partner-invitations")
    def my_invitations(ctx=Depends(authed)):
        rows = ctx.conn.execute(
            "SELECT l.*, (SELECT owner_name FROM users WHERE id=l.partner_user_id) AS partner_name FROM partner_links l "
            "WHERE l.status='diundang' AND l.invited_email=(SELECT app_email()) ORDER BY l.created_at DESC").fetchall()
        return {"invitations": [link_out(r, "owner") for r in rows]}

    @app.post("/me/partner-invitations/{lid}/decline")
    def decline(lid: str, ctx=Depends(authed)):
        r = ctx.conn.execute("UPDATE partner_links SET status='ditolak', decided_at=now() WHERE id=%s::uuid AND status='diundang' "
                             "AND invited_email=(SELECT app_email()) RETURNING *", (_uuid(lid),)).fetchone()
        if not r:
            raise _err(404, "Undangan tidak ditemukan.")
        return link_out(r, "owner")

    @app.post("/businesses/{b}/partners/{lid}/accept")
    def accept(b: str, lid: str, ctx=Depends(authed)):
        require_member(ctx, b)
        r = ctx.conn.execute("UPDATE partner_links SET status='aktif', mentee_business_id=%s::uuid, decided_at=now() WHERE id=%s::uuid "
                             "AND status='diundang' AND invited_email=(SELECT app_email()) AND partner_business_id<>%s::uuid RETURNING *",
                             (b, _uuid(lid), b)).fetchone()
        if not r:
            raise _err(404, "Undangan tidak ditemukan.")
        return link_out(r, "owner")

    @app.get("/businesses/{b}/partners")
    def partners(b: str, ctx=Depends(authed)):
        require_member(ctx, b)
        rows = ctx.conn.execute("SELECT l.*, (SELECT owner_name FROM users WHERE id=l.partner_user_id) AS partner_name FROM partner_links l "
                                "WHERE l.mentee_business_id=%s AND l.status='aktif' ORDER BY l.decided_at", (b,)).fetchall()
        return {"partners": [link_out(r, "owner") for r in rows]}

    @app.post("/businesses/{b}/partners/{lid}/revoke")
    def owner_revoke(b: str, lid: str, ctx=Depends(authed)):
        require_member(ctx, b)
        r = ctx.conn.execute("UPDATE partner_links SET status='dicabut', decided_at=now() WHERE id=%s::uuid AND mentee_business_id=%s::uuid "
                             "AND status='aktif' RETURNING *", (_uuid(lid), b)).fetchone()
        if not r:
            raise _err(404, "Izin tidak ditemukan.")
        return link_out(r, "owner")


def _uuid(v: str) -> str:
    import uuid
    try:
        return str(uuid.UUID(v))
    except ValueError:
        raise _err(404, "Tidak ditemukan.") from None
