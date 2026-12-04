"""Routes for T7c (F15): kasir source, sync with retry, reconciliation. Local adapter only; Gratis keeps imports open (T7b decision).

Membership is proved by `product_path` (RLS repeats it). The credential is written and read only here, never returned.
"""
import json
import time
import logging
from types import SimpleNamespace
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import ingest, opsdata as od, pos

log = logging.getLogger("sidekick.pos")
PREFIX_KIND = "csv_generik"


class PosIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["csv_generik"]
    label: str | None = Field(default=None, max_length=100)
    credential: str | None = Field(default=None, max_length=500)
    payload: str = Field(min_length=1, max_length=2_000_000)


def mount_pos(app: FastAPI, *, authed, product_path, lock, overrides: dict | None = None):
    ov = overrides or {}

    def source(c, p):
        return c.execute("SELECT * FROM pos_sources WHERE product_id=%s ORDER BY created_at DESC, id DESC LIMIT 1", (p,)).fetchone()

    def adapter_of(row):
        if "adapter" in ov:
            return ov["adapter"](row)
        return pos.CsvKasirAdapter(row["payload"], row["credential"])

    def need_source(c, p):
        row = source(c, p)
        if not row:
            raise HTTPException(404, {"message": "Sumber kasir belum dihubungkan."})
        return row

    def sync_out(r):
        return {"sync_id": str(r["id"]), "status": r["status"], "attempts": r["attempts"], "accepted": r["accepted"],
                "duplicate": r["duplicate"], "rejected": r["rejected"], "error": r["error"], "transient": r["transient"],
                "created_at": r["created_at"]}

    @app.put("/businesses/{b}/products/{p}/pos")
    def connect(b: str, p: str, body: PosIn, ctx=Depends(authed)):
        product_path(ctx, b, p)
        try:
            pos.CsvKasirAdapter(body.payload).fetch()      # refuse an export that can never sync
        except pos.PosError as e:
            raise HTTPException(422, {"errors": [{"field": "payload", "message": str(e)}], "message": str(e)}) from None
        ctx.conn.execute("INSERT INTO pos_sources (business_id, product_id, kind, label, credential, payload, created_by) "
                         "VALUES (%s,%s,%s,%s,%s,%s,%s)", (b, p, body.kind, body.label, body.credential, body.payload, ctx.user_id))
        return get_pos(b, p, ctx)

    @app.get("/businesses/{b}/products/{p}/pos")
    def get_pos(b: str, p: str, ctx=Depends(authed)):
        product_path(ctx, b, p)
        s = source(ctx.conn, p)
        if not s:
            return {"connected": False, "status_label": pos.STATUS_LABEL["csv_generik"], "source": None, "last_sync": None}
        last = ctx.conn.execute("SELECT * FROM pos_syncs WHERE source_id=%s ORDER BY created_at DESC, id DESC LIMIT 1", (s["id"],)).fetchone()
        return {"connected": True, "status_label": pos.STATUS_LABEL[s["kind"]],
                "source": {"source_id": str(s["id"]), "kind": s["kind"], "label": s["label"], "has_credential": bool(s["credential"]),
                           "created_at": s["created_at"]},
                "last_sync": last and sync_out(last)}

    @app.post("/businesses/{b}/products/{p}/pos/sync")
    def sync(b: str, p: str, ctx=Depends(authed)):
        """Idempotent: the same till ids are 'duplikat' the next time. A failure is recorded, not raised."""
        product_path(ctx, b, p)
        c = ctx.conn
        s = need_source(c, p)
        secret = s["credential"]
        acc = dup = rej = 0
        import_id = err = None
        transient = False
        try:
            records, attempts = pos.fetch_with_retry(adapter_of(s), sleep=ov.get("sleep", time.sleep))
            rows, rejects = pos.prepare(s["kind"], records)
            rej = len(rejects)
            if rows:
                res = app.state.run_import(ctx, b, p, "transaksi", SimpleNamespace(headers={"content-type": "application/json"}),
                                           json.dumps({"rows": rows}).encode(), "csv", True, till=True)
                acc, dup, rej, import_id = res["accepted"], res["duplicate"], rej + res["rejected"], res["import_id"]
            status = "berhasil" if not rej else ("sebagian" if acc + dup else "gagal")
            if status == "gagal":
                err = "Semua baris ditolak."
        except pos.PosError as e:
            attempts, status, transient, err = e.attempts, "gagal", e.transient, pos.redact(str(e), secret)[:500]
        except HTTPException as e:
            attempts, status = 1, "gagal"
            err = pos.redact(str((e.detail or {}).get("message", "Impor ditolak")), secret)[:500]
        r = c.execute("INSERT INTO pos_syncs (business_id, product_id, source_id, status, attempts, accepted, duplicate, rejected, "
                      "import_id, error, transient, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                      (b, p, s["id"], status, attempts, acc, dup, rej, import_id, err, transient, ctx.user_id)).fetchone()
        return sync_out(r)

    @app.get("/businesses/{b}/products/{p}/pos/syncs")
    def syncs(b: str, p: str, ctx=Depends(authed)):
        product_path(ctx, b, p)
        return {"syncs": [sync_out(r) for r in ctx.conn.execute(
            "SELECT * FROM pos_syncs WHERE product_id=%s ORDER BY created_at DESC, id DESC LIMIT 50", (p,))]}

    @app.get("/businesses/{b}/products/{p}/pos/reconciliation")
    def reconciliation(b: str, p: str, ctx=Depends(authed)):
        product_path(ctx, b, p)
        c = ctx.conn
        s = need_source(c, p)
        try:
            records, _ = pos.fetch_with_retry(adapter_of(s), sleep=ov.get("sleep", time.sleep))
        except pos.PosError as e:
            raise HTTPException(503, {"message": "Kasir tidak dapat dibaca: " + pos.redact(str(e), s["credential"])[:300]}) from None
        rows, rejects = pos.prepare(s["kind"], records)
        parsed = ingest.parse_rows("transaksi", ingest.read_table(_csv(rows), "csv"), app.state.ictx(c, b, p, "rekonsiliasi")) if rows else []
        stored = c.execute("SELECT external_id, sold_on, units, unit_price FROM transactions WHERE product_id=%s "
                           "AND till", (p,)).fetchall()
        out = pos.reconcile(parsed, stored, s["kind"])
        out["rejected_rows"] += len(rejects)
        out["status_label"] = pos.STATUS_LABEL[s["kind"]]
        out["superseded_days"] = [{"date": str(r["date"]), "rows": r["rows"], "units": od.plain(r["units"]),
                                   "note": "Digantikan sumber kasir"} for r in od.superseded_days(c, p)]
        return out


def _csv(rows: list[dict]) -> bytes:
    import csv
    import io
    head = list(dict.fromkeys(k for r in rows for k in r))
    o = io.StringIO()
    w = csv.DictWriter(o, fieldnames=head)
    w.writeheader()
    w.writerows(rows)
    return o.getvalue().encode("utf-8")
