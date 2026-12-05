"""Routes for T5a: F08 release record + imports (manual/CSV/Excel), F09 reviews, themes and the public review form.

Every authenticated route first proves business membership (and RLS repeats it). The public form is the only
unauthenticated surface: a token can submit one review to one product; it cannot read anything (see 0010).
"""
import hashlib
import html
import json
import logging
import re
import secrets
import time
from collections import defaultdict, deque
from datetime import date
from difflib import SequenceMatcher
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from .plans import require_pro
from psycopg.types.json import Jsonb

from . import dataset, feedback, ingest, mapping as mp, opsdata as od, store
from .config import Settings
from .providers import ProviderError, select_provider
from .roles import ContractError

log = logging.getLogger("sidekick.postrelease")
FORM_MAX_BYTES = 8192
FORM_PRUNE_AT = 1000         # entries in the limiter table before expired ones are dropped
FORM_PER_IP = (5, 60)        # 5 posts per 60 s per IP and link; the database also caps 30 per link per 10 min


def _err(status: int, message: str, **extra) -> HTTPException:
    return HTTPException(status, {"message": message, **extra})


def _field(field: str, message: str) -> HTTPException:
    return HTTPException(422, {"errors": [{"field": field, "message": message}], "message": message})


class ReleaseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version_no: int = Field(ge=1)


class ManualIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rows: list[dict] = Field(min_length=1, max_length=ingest.MAX_ROWS)


class LinkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str | None = Field(default=None, max_length=100)


class ThemeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cost: float | None = Field(default=None, ge=0, le=1e13)
    cost_currency: str | None = Field(default="IDR", max_length=3)


def _h(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def mount_postrelease(app: FastAPI, *, pool, authed, require_member, product_path, lock, settings: Settings,
                      provider_overrides: dict | None = None):
    hits: dict[tuple, deque] = defaultdict(deque)   # shortcut: per process (each worker counts alone, so N workers allow N times the rate); the database caps 30/10 min per link anyway

    async def raw_body(request: Request) -> bytes:
        n = 0
        chunks = []
        async for c in request.stream():
            n += len(c)
            if n > ingest.MAX_BYTES + 1024:
                raise _err(413, f"Berkas terlalu besar (maksimal {ingest.MAX_BYTES // 1_000_000} MB).")
            chunks.append(c)
        return b"".join(chunks)

    def pbase(ctx, b, p):
        product_path(ctx, b, p)
        return ctx.conn

    def versions(c, p):
        return c.execute("SELECT * FROM product_versions WHERE product_id=%s AND deleted_at IS NULL ORDER BY version_no", (p,)).fetchall()

    def tz_of(c, b):
        return c.execute("SELECT timezone, is_demo FROM businesses WHERE id=%s", (b,)).fetchone()

    def release_of(c, p):
        return c.execute("SELECT r.*, v.version_no FROM product_releases r JOIN product_versions v ON v.id=r.version_id "
                         "WHERE r.product_id=%s ORDER BY r.created_at DESC, r.id DESC LIMIT 1", (p,)).fetchone()

    # ---- F08: release record and per-source status ----------------------------------------------
    @app.get("/businesses/{b}/products/{p}/release")
    def get_release(b: str, p: str, ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        r = release_of(c, p)
        return {"product_id": p, "released": r is not None,
                "release": r and {"version_no": r["version_no"], "version_id": str(r["version_id"]),
                                  "released_on": r["released_on"], "how": r["how"]}}

    @app.post("/businesses/{b}/products/{p}/release")
    def mark_release(b: str, p: str, body: ReleaseIn, ctx=Depends(authed)):
        """Mark which version is being sold. Same product id; hypotheses, tests and conversations stay as they are."""
        c = pbase(ctx, b, p)
        lock(c, "release:" + p)
        v = c.execute("SELECT * FROM product_versions WHERE product_id=%s AND version_no=%s AND deleted_at IS NULL", (p, body.version_no)).fetchone()
        if not v:
            raise _err(404, "Versi tidak ditemukan.")
        cur = release_of(c, p)
        if not cur or str(cur["version_id"]) != str(v["id"]):
            day = store.local_day(tz_of(c, b)["timezone"])[0]
            c.execute("INSERT INTO product_releases (business_id, product_id, version_id, released_on, how, created_by) "
                      "VALUES (%s,%s,%s,%s,'ditandai',%s)", (b, p, v["id"], day, ctx.user_id))
        return get_release(b, p, ctx)

    def source_status(c, p):
        rv = c.execute("SELECT count(*) AS n, min(reviewed_on) AS a, max(reviewed_on) AS z FROM customer_reviews WHERE product_id=%s", (p,)).fetchone()
        un = len(feedback.unanalysed(c, p, None))
        tx = c.execute(f"SELECT count(*) AS n, min(sold_on) AS a, max(sold_on) AS z, count(DISTINCT sold_on) AS d "
                       f"FROM transactions t WHERE product_id=%s AND {od.COUNTED}", (p,)).fetchone()
        st = c.execute("SELECT (SELECT count(*) FROM stock_snapshots WHERE product_id=%s) AS s, "
                       "(SELECT count(*) FROM confirmed_supply WHERE product_id=%s) AS u, "
                       "(SELECT count(*) FROM usage_metrics WHERE product_id=%s) AS m", (p, p, p)).fetchone()

        def st_(n):
            return "ada" if n else "belum ada"
        return {"ulasan": {"status": st_(rv["n"]), "count": rv["n"], "analysed": rv["n"] - un, "unanalysed": un,
                           "first": rv["a"], "last": rv["z"]},
                "transaksi": {"status": st_(tx["n"]), "count": tx["n"], "days_with_sales": tx["d"], "first": tx["a"], "last": tx["z"]},
                "stok": {"status": st_(st["s"]), "count": st["s"]},
                "pasokan": {"status": st_(st["u"]), "count": st["u"]},
                "pemakaian": {"status": st_(st["m"]), "count": st["m"]}}

    @app.get("/businesses/{b}/products/{p}/sources")
    def sources(b: str, p: str, ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        r = release_of(c, p)
        return {"product_id": p, "data_revision": feedback.data_revision(c, p), "sources": source_status(c, p),
                "release": r and {"version_no": r["version_no"], "released_on": r["released_on"], "how": r["how"]},
                "note": "Ulasan saja, penjualan saja, atau keduanya cukup untuk mulai; status tiap sumber berdiri sendiri."}

    # ---- F08: import ----------------------------------------------------------------------------
    def kind_ok(kind: str) -> str:
        if kind not in ("transaksi", "ulasan", "stok", "pasokan", "pemakaian"):
            raise _field("kind", "Jenis impor harus transaksi, ulasan, stok, pasokan, atau pemakaian.")
        return kind

    @app.get("/businesses/{b}/products/{p}/import-template")
    def template(b: str, p: str, kind: str = "transaksi", format: str = "csv", ctx=Depends(authed)):
        pbase(ctx, b, p)
        kind_ok(kind)
        if format not in ("csv", "xlsx"):
            raise _field("format", "Format harus csv atau xlsx.")
        data, mt = ingest.template(kind, format)
        return Response(data, media_type=mt, headers={"Content-Disposition": f'attachment; filename="contoh-{kind}.{format}"'})

    def ictx(c, b, p, fh: str) -> ingest.Ctx:
        vs = versions(c, p)
        latest = vs[-1]
        pv = {r["key"]: str(r["id"]) for r in c.execute("SELECT key, id FROM product_variants WHERE product_id=%s", (p,))}
        vu = {ingest._norm_unit(r["unit"]) for r in c.execute(
            "SELECT DISTINCT x.unit FROM variants x JOIN product_versions v ON v.id=x.version_id WHERE v.product_id=%s AND x.unit IS NOT NULL", (p,))}
        return ingest.Ctx(today=store.local_day(tz_of(c, b)["timezone"])[0], unit=latest["unit"], variants=pv,
                          variant_units=vu, versions={v["version_no"]: str(v["id"]) for v in vs}, file_hash=fh)

    def to_table(request: Request, body: bytes, fmt: str):
        """(table, file_hash, source, file_name) from a raw file body or a JSON {rows:[...]} manual entry."""
        if (request.headers.get("content-type") or "").startswith("application/json"):
            try:
                rows = ManualIn.model_validate(json.loads(body or b"{}")).rows
            except Exception:
                raise _field("rows", "Isi permintaan harus berupa {\"rows\": [{...}]} dengan 1 sampai "
                                     f"{ingest.MAX_ROWS} baris.") from None
            head: list[str] = []
            for r in rows:
                for k in r:
                    if ingest._hdr(k) and ingest._hdr(k) not in head:
                        head.append(ingest._hdr(k))
            table = [(0, {"__header__": head})] + [
                (i, {ingest._hdr(k): v for k, v in r.items()}) for i, r in enumerate(rows, start=2)]
            fh = ingest.file_hash(json.dumps(rows, sort_keys=True, ensure_ascii=False, default=str).encode())
            return table, fh, "manual", None
        if fmt not in ("csv", "xlsx"):
            raise _field("format", "Format harus csv atau xlsx.")
        table = ingest.read_table(body, fmt)
        return table, ingest.file_hash(body), fmt, (request.query_params.get("filename") or "")[:200] or None

    def run_import(ctx, b, p, kind, request, body, fmt, confirm: bool, till: bool = False, mapping: str | None = None):
        c = pbase(ctx, b, p)
        kind_ok(kind)
        raws, used_map = {}, None
        try:
            table, fh, source, fname = to_table(request, body, fmt)
            if mapping:
                used_map = parse_mapping(kind, mapping, table)
                raws = mp.raw_values(table, used_map)
                table = mp.apply(kind, table, used_map)
            if confirm:
                lock(c, "import:" + p)  # two confirms of one product are serialised; the second sees the first's rows
            rows = ingest.parse_rows(kind, table, ictx(c, b, p, fh))
        except (ingest.IngestError, mp.MappingError) as e:
            raise HTTPException(422, {"message": str(e), "errors": [{"field": "berkas", "message": str(e)}]}) from None
        ingest.mark_existing(c, p, kind, rows)
        out = {"kind": kind, "file_hash": fh, **ingest.summary(rows)}
        if used_map is not None:
            out["mapping"] = used_map
        if not confirm:
            out["written"] = False
            return out
        info = tz_of(c, b)
        origin = "Data Demo" if info["is_demo"] else "Data Aktual"
        acc = sum(r.status == "diterima" for r in rows)
        rev = c.execute("SELECT bump_data_revision(%s,%s) AS r", (p, b)).fetchone()["r"] if acc else feedback.data_revision(c, p)
        imp = c.execute("INSERT INTO data_imports (business_id, product_id, kind, source, file_name, file_hash, origin, "
                        "accepted, duplicate, rejected, data_revision, created_by, mapping, delimiter) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                        "RETURNING id", (b, p, kind, source, fname, fh, origin, acc, out["duplicate"], out["rejected"], rev,
                                         ctx.user_id, Jsonb(used_map) if used_map is not None else None,
                                         table[0][1].get("__delim__"))).fetchone()["id"]
        versions_by_no = {v["version_no"]: v["id"] for v in versions(c, p)}
        # batched (pipeline round trips): one statement per kind, same ON CONFLICT DO NOTHING + product lock as before
        ins, batch = None, []
        for r in rows:
            if r.status != "diterima":
                continue
            x = r.rec
            if kind == "transaksi":
                ins = ("INSERT INTO transactions (business_id, product_id, product_variant_id, import_id, row_no, sold_on, units, unit, "
                       "unit_price, external_id, dedupe_key, stockout, zero_confirmed, origin, till, replaces_day) VALUES "
                       "(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (product_id, dedupe_key) DO NOTHING")
                batch.append((b, p, x["variant_id"], imp, r.no, x["sold_on"], x["units"], x["unit"], x["unit_price"], x["external_id"],
                              r.key, x["stockout"], x["zero_confirmed"], origin, till, x["replaces"]))
            elif kind == "stok":
                ins = ("INSERT INTO stock_snapshots (business_id, product_id, product_variant_id, import_id, measured_at, quantity, unit, "
                       "stockout, dedupe_key, origin) VALUES (%s,%s,%s,%s,(%s::date::timestamp AT TIME ZONE 'UTC'),%s,%s,%s,%s,%s) "
                       "ON CONFLICT (product_id, dedupe_key) DO NOTHING")
                batch.append((b, p, x["variant_id"], imp, x["measured_on"], x["quantity"], x["unit"], x["stockout"], r.key, origin))
            elif kind == "pasokan":
                ins = ("INSERT INTO confirmed_supply (business_id, product_id, product_variant_id, import_id, arrives_at, quantity, unit, "
                       "zero_confirmed, dedupe_key, origin) VALUES (%s,%s,%s,%s,(%s::date::timestamp AT TIME ZONE 'UTC'),%s,%s,%s,%s,%s) "
                       "ON CONFLICT (product_id, dedupe_key) DO NOTHING")
                batch.append((b, p, x["variant_id"], imp, x["arrives_on"], x["quantity"], x["unit"], x["zero_confirmed"], r.key, origin))
            elif kind == "pemakaian":
                ins = ("INSERT INTO usage_metrics (business_id, product_id, product_variant_id, import_id, measured_on, peak_usage, capacity, "
                       "usage_unit, capacity_unit, dedupe_key, origin) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                       "ON CONFLICT (product_id, dedupe_key) DO NOTHING")
                batch.append((b, p, x["variant_id"], imp, x["measured_on"], x["peak_usage"], x["capacity"], x["usage_unit"],
                              x["capacity_unit"], r.key, origin))
            else:
                ins = ("INSERT INTO customer_reviews (business_id, product_id, version_id, source, source_id, import_ref, role, "
                       "reviewed_on, body, reason_not_buying, origin, import_id, row_ref) VALUES "
                       "(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING")
                batch.append((b, p, versions_by_no.get(x["version_no"]), x["source"], x["source_id"], x["import_ref"], x["role"],
                              x["reviewed_on"], x["body"], x["reason"], origin, imp, f"{imp}#{r.no}"))
        with c.cursor() as cur:
            cur.executemany("INSERT INTO import_rows (business_id, import_id, row_no, status, reason, raw) VALUES (%s,%s,%s,%s,%s,%s)",
                            [(b, imp, r.no, r.status, r.reason, Jsonb(raws[r.no]) if r.no in raws else None) for r in rows])
            if batch:
                cur.executemany(ins, batch)
                if cur.rowcount != len(batch):  # cannot happen under the product lock; never write a count that is wrong
                    raise RuntimeError("impor bersaing terdeteksi")
        out.update(written=True, import_id=str(imp), data_revision=rev)
        return out

    app.state.run_import, app.state.ictx = run_import, ictx   # reused by the kasir sync (pos_api)

    @app.post("/businesses/{b}/products/{p}/imports/preview")
    def preview(b: str, p: str, request: Request, kind: str = "transaksi", format: str = "csv", mapping: str | None = None,
                body: bytes = Depends(raw_body), ctx=Depends(authed)):
        return run_import(ctx, b, p, kind, request, body, format, False, mapping=mapping)

    @app.post("/businesses/{b}/products/{p}/imports/confirm")
    def confirm(b: str, p: str, request: Request, kind: str = "transaksi", format: str = "csv", mapping: str | None = None,
                body: bytes = Depends(raw_body), ctx=Depends(authed)):
        return run_import(ctx, b, p, kind, request, body, format, True, mapping=mapping)

    # ---- S2: read an arbitrary file, suggest uses and column meanings, dataset analysis -------------
    def parse_mapping(kind, text, table):
        try:
            m = json.loads(text)
        except ValueError:
            raise mp.MappingError("Pemetaan kolom tidak dapat dibaca.") from None
        return mp.check(kind, m, table[0][1]["__header__"])

    def read_file(request, body):
        try:
            return ingest.read_table(body, "csv")
        except ingest.IngestError as e:
            raise HTTPException(422, {"message": str(e), "errors": [{"field": "berkas", "message": str(e)}]}) from None

    def product_card(c, p):
        v = versions(c, p)[-1]
        return {"product_id": p, "name": v["name"], "price": float(v["price"]), "unit": v["unit"], "version_no": v["version_no"]}

    def ai_read(c, b, table, prof, keys):
        """(status, message, (use, mapping) | None): the model reads headers + <=20 sample rows + profile; cells are data."""
        provider, refusal = provider_for(tz_of(c, b))
        if provider is None:
            return "tidak_tersedia", "Pembacaan otomatis oleh AI belum aktif; pilih kegunaan dan arti kolom secara manual.", None
        inp = mp.ColumnsInput(headers=[k for k in keys], sample_rows=mp.sample_rows(table), profile=prof, roles=mp.ROLES)
        try:
            res = provider.columns(inp)
            got = mp.validate_ai(res.data, keys)
        except NotImplementedError:
            return "tidak_tersedia", "Pembacaan AI hanya tersedia pada layanan langsung; pilih kegunaan dan kolom secara manual.", None
        except ProviderError as e:
            return "gagal", e.reason + " Pilih kegunaan dan kolom secara manual.", None
        except Exception:
            log.exception("column reading failed unexpectedly")
            return "gagal", "Pembacaan AI gagal. Pilih kegunaan dan kolom secara manual.", None
        if got is None:
            return "gagal", "Jawaban AI tidak dapat dipakai dan diabaikan. Pilih kegunaan dan kolom secara manual.", None
        return "dipakai", "AI membantu membaca kolom; periksa lalu koreksi bila perlu.", got

    @app.post("/businesses/{b}/products/{p}/imports/analyze")
    def analyze_file(b: str, p: str, request: Request, filename: str | None = None, body: bytes = Depends(raw_body),
                     ctx=Depends(authed)):
        """Read the file: delimiter, columns + profile, what it can be used for and a suggested mapping per use. Writes nothing."""
        c = pbase(ctx, b, p)
        table = read_file(request, body)
        head = table[0][1]
        keys = head["__header__"]
        prof = mp.profile(table)
        uses = {}
        for kind in mp.ROLES:
            s = mp.suggest(kind, keys)
            ok, why = mp.use_verdict(kind, s)
            uses[kind] = {"label": mp.USE_LABEL[kind], "ok": ok, "reason": why, "mapping": s["mapping"],
                          "sources": {k: "sinonim" for k in s["mapping"]}, "ambiguous": s["ambiguous"],
                          "roles": [{"id": r, "label": mp.role_label(kind, r)} for r in mp.ROLES[kind]]}
        ai = {"status": "tidak_dipakai", "message": None}
        if not any(u["ok"] for u in uses.values()):
            st, msg, got = ai_read(c, b, table, prof, keys)
            ai = {"status": st, "message": msg}
            if got:
                kind, m = got
                u = uses[kind]
                taken = set(u["mapping"].values()) | {a["role"] for a in u["ambiguous"]}
                for k, r in m.items():
                    if k not in u["mapping"] and r not in taken:
                        u["mapping"][k], u["sources"][k] = r, "ai"
                        taken.add(r)
                s = {"mapping": u["mapping"], "ambiguous": u["ambiguous"],
                     "missing": [r for r in mp._REQUIRED[kind] if r not in u["mapping"].values()
                                 and r not in {a["role"] for a in u["ambiguous"]}]}
                u["ok"], u["reason"] = mp.use_verdict(kind, s)
                uses[kind] = {**u, "ai_suggested": True}
        order = ["ulasan", "stok", "transaksi", "dataset"]
        stok_specific = {k for k, r in uses["stok"]["mapping"].items() if r == "jumlah" and mp.norm(k) in mp.STOK_SPECIFIC}
        rec = next((k for k in order if uses[k]["ok"] and (k != "stok" or stok_specific)
                    and (k != "dataset" or not (uses["transaksi"]["ok"] or uses["ulasan"]["ok"]))), None)
        if rec is None and uses["stok"]["ok"] and not uses["transaksi"]["ok"]:
            rec = "stok"
        nprod = c.execute("SELECT count(*) AS n FROM products WHERE business_id=%s AND deleted_at IS NULL", (b,)).fetchone()["n"]
        biz = c.execute("SELECT name FROM businesses WHERE id=%s", (b,)).fetchone()["name"]
        return {"file_name": (filename or "")[:200] or None, "delimiter": mp.DELIMITER_NAME.get(head.get("__delim__"), "koma"),
                "total_rows": len(table) - 1, "columns": prof, "sample_rows": mp.sample_rows(table, 5), "uses": uses,
                "recommended": rec, "ai": ai, "product": {**product_card(c, p), "business": biz, "products_in_business": nprod}}

    def dataset_table(request, body, mapping):
        table = read_file(request, body)
        keys = table[0][1]["__header__"]
        try:
            m = parse_mapping("dataset", mapping, table) if mapping else mp.suggest("dataset", keys)["mapping"]
        except mp.MappingError as e:
            raise HTTPException(422, {"message": str(e), "errors": [{"field": "berkas", "message": str(e)}]}) from None
        if "harga" not in m.values():
            raise HTTPException(422, {"message": "Kolom harga belum dipetakan; dataset usaha butuh minimal kolom harga.",
                                      "errors": [{"field": "berkas", "message": "Kolom harga belum dipetakan"}]})
        good, bad = dataset.parse_rows(mp.apply("dataset", table, m))
        if not good:
            raise HTTPException(422, {"message": "Tidak ada baris dataset yang valid." + (f" Contoh: baris {bad[0]['row']}: {bad[0]['reason']}" if bad else ""),
                                      "errors": [{"field": "berkas", "message": "Tidak ada baris valid"}]})
        return table, m, good, bad

    def dataset_out(table, m, good, bad, product, extra):
        return {"delimiter": mp.DELIMITER_NAME.get(table[0][1].get("__delim__"), "koma"), "mapping": m,
                "valid": len(good), "rejected": len(bad), "rejected_rows": bad[:50], "transactions_created": 0,
                "analysis": dataset.analyse(good, product), **extra}

    @app.post("/businesses/{b}/datasets/preview")
    def dataset_preview(b: str, request: Request, mapping: str | None = None, product_id: str | None = None,
                        filename: str | None = None, body: bytes = Depends(raw_body), ctx=Depends(authed)):
        require_member(ctx, b)
        table, m, good, bad = dataset_table(request, body, mapping)
        prod = None
        if product_id:
            pbase(ctx, b, product_id)
            prod = product_card(ctx.conn, product_id)
        fh = ingest.file_hash(body)
        dup = ctx.conn.execute("SELECT id FROM business_datasets WHERE business_id=%s AND file_hash=%s", (b, fh)).fetchone()
        return dataset_out(table, m, good, bad, prod, {"file_name": (filename or "")[:200] or None, "written": False,
                                                       "already_saved": bool(dup)})

    @app.post("/businesses/{b}/datasets/confirm")
    def dataset_confirm(b: str, request: Request, mapping: str | None = None, product_id: str | None = None,
                        filename: str | None = None, body: bytes = Depends(raw_body), ctx=Depends(authed)):
        require_member(ctx, b)
        table, m, good, bad = dataset_table(request, body, mapping)
        c = ctx.conn
        prod = None
        if product_id:
            pbase(ctx, b, product_id)
            prod = product_card(c, product_id)
        fh = ingest.file_hash(body)
        lock(c, "dataset:" + b)
        dup = c.execute("SELECT id FROM business_datasets WHERE business_id=%s AND file_hash=%s", (b, fh)).fetchone()
        out = dataset_out(table, m, good, bad, prod, {"file_name": (filename or "")[:200] or None, "written": True})
        if dup:  # same file again: nothing is written twice
            return {**out, "already_saved": True, "dataset_id": str(dup["id"])}
        origin = "Data Demo" if tz_of(c, b)["is_demo"] else "Data Aktual"
        raws = mp.raw_values(table, m)
        did = c.execute("INSERT INTO business_datasets (business_id, file_name, file_hash, delimiter, mapping, row_count, rejected, "
                        "origin, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                        (b, out["file_name"], fh, table[0][1].get("__delim__"), Jsonb(m), len(good),
                         Jsonb(bad[:dataset.MAX_REJECTED_KEPT]), origin, ctx.user_id)).fetchone()["id"]
        with c.cursor() as cur:
            cur.executemany("INSERT INTO dataset_rows (business_id, dataset_id, row_no, raw) VALUES (%s,%s,%s,%s)",
                            [(b, did, r["row"], Jsonb(raws[r["row"]])) for r in good])
        return {**out, "already_saved": False, "dataset_id": str(did), "origin": origin}

    @app.get("/businesses/{b}/datasets")
    def list_datasets(b: str, ctx=Depends(authed)):
        require_member(ctx, b)
        return {"datasets": [{"dataset_id": str(r["id"]), "file_name": r["file_name"], "row_count": r["row_count"],
                              "origin": r["origin"], "created_at": r["created_at"]}
                             for r in ctx.conn.execute("SELECT * FROM business_datasets WHERE business_id=%s ORDER BY created_at DESC, id", (b,))]}

    @app.get("/businesses/{b}/datasets/{d}")
    def get_dataset(b: str, d: str, product_id: str | None = None, ctx=Depends(authed)):
        require_member(ctx, b)
        c = ctx.conn
        try:
            r = c.execute("SELECT * FROM business_datasets WHERE id=%s AND business_id=%s", (d, b)).fetchone()
        except Exception:
            r = None
        if not r:
            raise _err(404, "Dataset tidak ditemukan.")
        prod = None
        if product_id:
            pbase(ctx, b, product_id)
            prod = product_card(c, product_id)
        rows = dataset.rows_from_db(c.execute("SELECT row_no, raw FROM dataset_rows WHERE dataset_id=%s ORDER BY row_no", (d,)))
        return {"dataset_id": d, "file_name": r["file_name"], "origin": r["origin"], "created_at": r["created_at"],
                "mapping": r["mapping"], "valid": r["row_count"], "rejected": len(r["rejected"]), "transactions_created": 0,
                "analysis": dataset.analyse(rows, prod)}


    @app.get("/businesses/{b}/products/{p}/imports")
    def list_imports(b: str, p: str, ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        return {"imports": [{"import_id": str(r["id"]), "kind": r["kind"], "source": r["source"], "file_name": r["file_name"],
                             "origin": r["origin"], "accepted": r["accepted"], "duplicate": r["duplicate"],
                             "rejected": r["rejected"], "created_at": r["created_at"]}
                            for r in c.execute("SELECT * FROM data_imports WHERE product_id=%s ORDER BY created_at DESC, id", (p,))]}

    @app.get("/businesses/{b}/products/{p}/imports/{i}")
    def get_import(b: str, p: str, i: str, ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        try:
            r = c.execute("SELECT * FROM data_imports WHERE id=%s AND product_id=%s", (i, p)).fetchone()
        except Exception:
            r = None
        if not r:
            raise _err(404, "Impor tidak ditemukan.")
        return {"import_id": i, "kind": r["kind"], "accepted": r["accepted"], "duplicate": r["duplicate"], "rejected": r["rejected"],
                "rows": [{"row": x["row_no"], "status": x["status"], "reason": x["reason"]}
                         for x in c.execute("SELECT row_no, status, reason FROM import_rows WHERE import_id=%s ORDER BY row_no", (i,))]}

    # ---- F09: reviews ---------------------------------------------------------------------------
    @app.get("/businesses/{b}/products/{p}/reviews")
    def list_reviews(b: str, p: str, start: date | None = None, end: date | None = None, role: str | None = None,
                     theme: str | None = None, limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
                     ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        q = ("SELECT r.*, v.version_no, (SELECT a.id FROM review_analysis_items i JOIN review_analyses a ON a.id=i.analysis_id "
             " WHERE i.review_id=r.id AND a.status='selesai' ORDER BY a.created_at DESC, a.id DESC LIMIT 1) AS aid "
             "FROM customer_reviews r LEFT JOIN product_versions v ON v.id=r.version_id WHERE r.product_id=%s")
        args: list = [p]
        for cond, val in (("r.reviewed_on >= %s", start), ("r.reviewed_on <= %s", end), ("r.role = %s", role)):
            if val is not None:
                q += " AND " + cond
                args.append(val)
        rows = c.execute(q + " ORDER BY r.reviewed_on DESC, r.id LIMIT 5000", args).fetchall()
        out = []
        for r in rows:
            themes = [] if not r["aid"] else [{"theme": t["name"], "impact": t["impact"], "reason": t["reason"]} for t in c.execute(
                "SELECT t.name, x.impact, x.reason FROM review_theme_assignments x JOIN review_themes t ON t.id=x.theme_id "
                "WHERE x.analysis_id=%s AND x.review_id=%s ORDER BY t.name", (r["aid"], r["id"]))]
            if theme and norm(theme) not in {t["theme"] for t in themes}:
                continue
            out.append({"review_id": str(r["id"]), "source": r["source"], "role": r["role"], "date": r["reviewed_on"],
                        "text": r["body"], "reason_not_buying": r["reason_not_buying"], "origin": r["origin"],
                        "version_no": r["version_no"], "row_ref": r["row_ref"], "analysed": r["aid"] is not None,
                        "themes": themes, "ref": {"type": "ulasan", "id": str(r["id"])}})
        return {"total": len(out), "reviews": out[offset:offset + limit],
                "howto": None if out else "Belum ada ulasan. Tambah manual atau unggah CSV/Excel di Hubungkan Data."}

    def norm(s):
        return feedback.norm_theme(s)

    @app.get("/businesses/{b}/products/{p}/reviews/similar")
    def similar(b: str, p: str, ctx=Depends(authed)):
        """Similar texts under DIFFERENT ids are not merged: they are listed so the owner can look."""
        c = pbase(ctx, b, p)
        rs = c.execute("SELECT id, source, source_id, import_ref, body, reviewed_on FROM customer_reviews WHERE product_id=%s "
                       "AND length(btrim(body)) >= 15 ORDER BY reviewed_on, id LIMIT 300", (p,)).fetchall()
        flat = [(r, re.sub(r"\W+", " ", r["body"].lower()).strip()) for r in rs]
        pairs = []
        for i in range(len(flat)):
            for j in range(i + 1, len(flat)):
                (a, ta), (z, tz) = flat[i], flat[j]
                sim = 1.0 if ta == tz else SequenceMatcher(None, ta, tz).ratio()
                if sim >= 0.9:
                    pairs.append({"similarity": round(sim, 3), "a": {"review_id": str(a["id"]), "source": a["source"], "text": a["body"], "date": a["reviewed_on"]},
                                  "b": {"review_id": str(z["id"]), "source": z["source"], "text": z["body"], "date": z["reviewed_on"]}})
        return {"pairs": pairs, "note": "Tidak digabung otomatis: dua pembeli berbeda bisa menulis hal yang sama."}

    def target_version(c, p, n):
        vs = versions(c, p)
        if n is None:
            return vs[-1]
        for v in vs:
            if v["version_no"] == n:
                return v
        raise _err(404, "Versi tidak ditemukan.")

    def provider_for(info):
        return select_provider(settings, is_demo=info["is_demo"], requested=None, overrides=provider_overrides)

    @app.post("/businesses/{b}/products/{p}/reviews/analyze")
    def analyze(b: str, p: str, version_no: int | None = None, ctx=Depends(authed)):
        """Customer Feedback Agent over reviews that have no analysis yet (newest-first batches of 40)."""
        c = pbase(ctx, b, p)
        require_pro(c, b, "analisis_ulasan")
        lock(c, "feedback:" + p)
        v = target_version(c, p, version_no)
        inp = feedback.build_input(c, v)
        if inp is None:
            feedback.write_tema(c, v)  # nothing to analyse, but a tema older than the reviews is recomputed (Python only)
            return {"status": "tidak_ada", "message": "Semua ulasan sudah dianalisis (atau belum ada ulasan)."}
        info = tz_of(c, b)
        provider, refusal = provider_for(info)
        if provider is None:
            raise _err(503, refusal, code="provider_unavailable")  # honest state: reviews stay visible, nothing is invented
        mode = provider.mode
        rid = {r["review_id"] for r in inp.reviews}
        hid = {h["hypothesis_id"] for h in inp.hypotheses}
        c.commit()  # the model call runs without the product lock; it is taken again to store the result
        res = out = None
        failure: tuple[str, str, dict] | None = None
        try:
            res = provider.feedback(inp)
            out = feedback.validate_feedback(res.data, rid, hid)
        except ProviderError as e:
            failure = (e.reason, "provider_failed", {"retryable": e.retryable})
        except ContractError as e:
            failure = ("Keluaran model tidak sesuai kontrak dan tidak disimpan: " + "; ".join(e.problems[:3]), "contract_error", {})
        except Exception:
            log.exception("feedback call failed unexpectedly")
            failure = ("Galat tak terduga pada layanan AI; ulasan tetap tersimpan.", "provider_failed", {"retryable": True})
        c.execute("SELECT set_config('app.user_id', %s, true)", (ctx.user_id,))
        lock(c, "feedback:" + p)
        if failure:
            feedback.record_failure(c, v, mode, provider.provider, provider.model, failure[0], getattr(res, "usage", None), ctx.user_id)
            c.commit()
            raise _err(502, failure[0], code=failure[1], **failure[2])
        open_ids = {str(r["id"]) for r in feedback.unanalysed(c, p, None)}
        out.items = [i for i in out.items if i.review_id in open_ids]  # analysed meanwhile by another request: skipped
        if not out.items:
            return {"status": "tidak_ada", "message": "Ulasan ini sudah dianalisis oleh permintaan lain."}
        done = feedback.apply(c, v, out, mode=mode, provider=provider.provider, model=provider.model, usage=res.usage,
                              uid=ctx.user_id)
        left = len(feedback.unanalysed(c, p, None))
        return {"status": "selesai", "mode": mode, **done, "remaining_unanalysed": left}

    @app.get("/businesses/{b}/products/{p}/themes")
    def themes(b: str, p: str, start: date | None = None, end: date | None = None, version_no: int | None = None,
               ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        v = target_version(c, p, version_no)
        info = tz_of(c, b)
        s0, e0 = feedback.review_period(c, p, store.local_day(info["timezone"])[0])
        s, e = start or s0, end or e0
        if s > e:
            raise _field("end", "Tanggal akhir sebelum tanggal awal.")
        res = feedback.compute(c, p, s, e)
        rev = feedback.reviews_revision(c, p)
        for pr in res["priorities"]:
            pr["critic"] = feedback.critic_state(c, v["id"], pr["theme"])
            pr["ref"] = {"type": "hitungan"}
        calc = c.execute("SELECT id, created_at, result FROM calculations WHERE version_id=%s AND kind='tema' AND run_id IS NULL "
                         "ORDER BY created_at DESC, id DESC LIMIT 1", (v["id"],)).fetchone()
        last = c.execute("SELECT * FROM review_analyses WHERE product_id=%s ORDER BY created_at DESC, id DESC LIMIT 1", (p,)).fetchone()
        provider, refusal = provider_for(info)
        res.update({
            "version_no": v["version_no"], "data_revision": rev,
            "calculation": calc and {"calculation_id": str(calc["id"]), "computed_at": calc["created_at"],
                                     "data_revision": calc["result"].get("data_revision"),
                                     "stale": feedback.themes_stale(c, p, calc["result"]),
                                     "ref": {"type": "hitungan", "id": str(calc["id"])}},
            "stale": feedback.themes_stale(c, p, calc and calc["result"]),
            "analysis": last and {"analysis_id": str(last["id"]), "status": last["status"], "mode": last["mode"],
                                  "created_at": last["created_at"], "failure_reason": last["failure_reason"],
                                  "context_request": last["context_request"]},
            "provider": {"available": provider is not None, "reason": refusal},
            "hypotheses": feedback.hypothesis_state(c, v["id"], rev),
            "origins": sorted({r["origin"] for r in c.execute("SELECT DISTINCT origin FROM customer_reviews WHERE product_id=%s", (p,))}),
            "howto": None if res["reviews_in_period"] or c.execute("SELECT 1 FROM customer_reviews WHERE product_id=%s LIMIT 1", (p,)).fetchone()
            else "Belum ada ulasan. Tambah manual atau unggah CSV/Excel di Hubungkan Data.",
        })
        return res

    @app.get("/businesses/{b}/products/{p}/themes/history")
    def theme_history(b: str, p: str, version_no: int | None = None, ctx=Depends(authed)):
        """Earlier priority lists stay readable with their time; only the newest is citable."""
        c = pbase(ctx, b, p)
        v = target_version(c, p, version_no)
        rows = c.execute("SELECT id, created_at, result FROM calculations WHERE version_id=%s AND kind='tema' AND run_id IS NULL "
                         "ORDER BY created_at DESC, id DESC", (v["id"],)).fetchall()
        return {"calculations": [{"calculation_id": str(r["id"]), "computed_at": r["created_at"], "current": i == 0,
                                  "data_revision": r["result"].get("data_revision"), "period": r["result"]["period"],
                                  "unique_total": r["result"]["unique_total"],
                                  "priorities": [{"theme": x["theme"], "unique_reviews": x["unique_reviews"], "impact": x["impact"]}
                                                 for x in r["result"].get("priorities", [])]} for i, r in enumerate(rows)]}

    @app.patch("/businesses/{b}/products/{p}/themes/{t}")
    def set_cost(b: str, p: str, t: str, body: ThemeIn, ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        try:
            r = c.execute("UPDATE review_themes SET cost=%s, cost_currency=%s WHERE id=%s AND product_id=%s RETURNING id, name, cost",
                          (body.cost, body.cost_currency if body.cost is not None else None, t, p)).fetchone()
        except Exception:
            r = None
        if not r:
            raise _err(404, "Tema tidak ditemukan.")
        return {"theme_id": t, "theme": r["name"], "cost": r["cost"] is not None and str(r["cost"]) or None}

    # ---- public form links ----------------------------------------------------------------------
    @app.post("/businesses/{b}/products/{p}/review-links", status_code=201)
    def make_link(b: str, p: str, body: LinkIn, request: Request, ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        token = secrets.token_urlsafe(24)
        r = c.execute("INSERT INTO review_form_links (business_id, product_id, token_hash, label, created_by) "
                      "VALUES (%s,%s,%s,%s,%s) RETURNING id, created_at", (b, p, _h(token), body.label, ctx.user_id)).fetchone()
        return {"link_id": str(r["id"]), "token": token, "path": f"/f/{token}", "url": str(request.base_url).rstrip("/") + f"/f/{token}",
                "created_at": r["created_at"], "note": "Tautan ini hanya menerima ulasan untuk satu produk dan tidak dapat membaca data usaha. "
                                                       "Simpan sekarang: token tidak ditampilkan lagi."}

    @app.get("/businesses/{b}/products/{p}/review-links")
    def list_links(b: str, p: str, ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        return {"links": [{"link_id": str(r["id"]), "label": r["label"], "created_at": r["created_at"], "revoked_at": r["revoked_at"],
                           "submissions": r["n"]} for r in c.execute(
            "SELECT l.*, (SELECT count(*) FROM customer_reviews x WHERE x.form_link_id=l.id) AS n FROM review_form_links l "
            "WHERE l.product_id=%s ORDER BY l.created_at DESC, l.id", (p,))]}

    @app.post("/businesses/{b}/products/{p}/review-links/{lid}/revoke")
    def revoke(b: str, p: str, lid: str, ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        try:
            r = c.execute("SELECT revoked_at FROM review_form_links WHERE id=%s AND product_id=%s", (lid, p)).fetchone()
        except Exception:
            r = None
        if not r:
            raise _err(404, "Tautan tidak ditemukan.")
        if r["revoked_at"] is None:
            c.execute("UPDATE review_form_links SET revoked_at=now() WHERE id=%s AND product_id=%s", (lid, p))
        return {"link_id": lid, "revoked": True}

    # ---- the public form (no login; one product; submit only) ----------------------------------
    def page(title: str, inner: str, status: int = 200) -> HTMLResponse:
        doc = ("<!doctype html><html lang=\"id\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
               f"<title>{html.escape(title)}</title><style>body{{font:16px system-ui,sans-serif;max-width:32rem;margin:2rem auto;padding:0 1rem;color:#222}}"
               "label{display:block;margin-top:1rem;font-weight:600}textarea,select{width:100%;padding:.5rem;font:inherit;box-sizing:border-box}"
               "button{margin-top:1.25rem;padding:.7rem 1.2rem;font:inherit;background:#222;color:#fff;border:0;border-radius:8px}"
               ".hp{position:absolute;left:-9999px}</style></head><body>" + inner + "</body></html>")
        return HTMLResponse(doc, status_code=status, headers={
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'",
            "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})

    def info_of(token: str):
        with pool.connection() as conn:
            r = conn.execute("SELECT * FROM form_link_info(%s)", (_h(token),)).fetchone()
        return r if r and r["product_name"] else None

    @app.get("/f/{token}", response_class=HTMLResponse)
    def form_get(token: str):
        r = info_of(token)
        if not r:
            return page("Tautan tidak berlaku", "<h1>Tautan tidak berlaku</h1><p>Tautan ini sudah dicabut atau tidak dikenal.</p>", 404)
        name = html.escape(r["product_name"])
        return page(f"Ulasan {r['product_name']}", (
            f"<h1>Ulasan untuk {name}</h1><p>Ceritakan pengalaman atau alasanmu belum membeli. Jangan tulis nama, nomor telepon, "
            "atau email: data pribadi akan dihapus.</p><form method=\"post\">"
            "<label for=\"peran\">Kamu adalah</label><select id=\"peran\" name=\"peran\"><option value=\"pelanggan\">Pelanggan</option>"
            "<option value=\"calon pembeli\">Calon pembeli</option></select>"
            "<label for=\"ulasan\">Ulasan</label><textarea id=\"ulasan\" name=\"ulasan\" rows=\"5\" maxlength=\"1000\"></textarea>"
            "<label for=\"alasan\">Alasan belum membeli (opsional)</label><textarea id=\"alasan\" name=\"alasan\" rows=\"3\" maxlength=\"300\"></textarea>"
            "<div class=\"hp\" aria-hidden=\"true\"><label>Jangan diisi<input name=\"website\" tabindex=\"-1\" autocomplete=\"off\"></label></div>"
            "<button type=\"submit\">Kirim</button></form>"))

    @app.post("/f/{token}", response_class=HTMLResponse)
    async def form_post(token: str, request: Request):
        ip = request.client.host if request.client else "?"
        now = time.monotonic()
        if len(hits) > FORM_PRUNE_AT:   # the table never grows past the entries of one window
            for k in [k for k, q in hits.items() if not q or now - q[-1] > FORM_PER_IP[1]]:
                del hits[k]
        d = hits[(_h(token), ip)]
        while d and now - d[0] > FORM_PER_IP[1]:
            d.popleft()
        if len(d) >= FORM_PER_IP[0]:
            return page("Terlalu banyak", "<h1>Terlalu banyak kiriman</h1><p>Coba lagi beberapa menit lagi.</p>", 429)
        d.append(now)
        if int(request.headers.get("content-length") or 0) > FORM_MAX_BYTES:
            return page("Terlalu besar", "<h1>Kiriman terlalu besar</h1>", 413)
        n, raw = 0, []
        async for chunk in request.stream():
            n += len(chunk)
            if n > FORM_MAX_BYTES:
                return page("Terlalu besar", "<h1>Kiriman terlalu besar</h1>", 413)
            raw.append(chunk)
        f = {k: v[0] for k, v in parse_qs(b"".join(raw).decode("utf-8", "replace"), keep_blank_values=True).items()}
        return await run_in_threadpool(form_store, token, f)

    def form_store(token: str, f: dict) -> HTMLResponse:
        r = info_of(token)
        if not r:
            return page("Tautan tidak berlaku", "<h1>Tautan tidak berlaku</h1><p>Tautan ini sudah dicabut atau tidak dikenal.</p>", 404)
        thanks = page("Terima kasih", "<h1>Terima kasih</h1><p>Masukanmu sudah diterima.</p>")
        if f.get("website"):          # honeypot: a bot filled the hidden field; pretend it worked, store nothing
            return thanks
        role = f.get("peran", "pelanggan")
        body, reason = f.get("ulasan", "").strip(), f.get("alasan", "").strip()
        if role not in ("pelanggan", "calon pembeli"):
            return page("Isian tidak valid", "<h1>Pilihan peran tidak valid</h1>", 422)
        if not body and not reason:
            return page("Isian kosong", "<h1>Tulis ulasan atau alasanmu dulu</h1><p>Kembali dan isi salah satu kolom.</p>", 422)
        if len(body) > 1000 or len(reason) > 300:
            return page("Terlalu panjang", "<h1>Teks terlalu panjang</h1><p>Ulasan maksimal 1000 dan alasan 300 karakter.</p>", 422)
        body, reason = ingest.neutralise(ingest.mask(body)), ingest.neutralise(ingest.mask(reason))
        day = store.local_day(r["tz"])[0]
        with pool.connection() as conn:
            res = conn.execute("SELECT submit_review_form(%s,%s,%s,%s,%s) AS r", (_h(token), role, body, reason, day)).fetchone()["r"]
        if res == "terlalu_banyak":
            return page("Terlalu banyak", "<h1>Terlalu banyak kiriman</h1><p>Coba lagi beberapa menit lagi.</p>", 429)
        if res != "ok":
            return page("Tautan tidak berlaku", "<h1>Tautan tidak berlaku</h1>", 404)
        return thanks
