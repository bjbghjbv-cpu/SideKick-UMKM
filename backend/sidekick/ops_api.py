"""Routes for T6a: F10 sales and forecasts, F11 plans, F12 What-If scenarios (+ their interpretation chain).

Every route first proves business membership through `product_path` (RLS repeats it). Numbers come from the pure
modules (sales, operations, whatif) fed by stored rows; a model is only ever asked to interpret them, never to
compute them.
"""
import hashlib
import json
import logging
import re
import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from .plans import require_pro
from . import opsdata as od
from . import datachat as dc
from . import dataset, operations, sales, store, whatif
from . import price_impact as pi
from .config import Settings
from .providers import ProviderError, select_provider

log = logging.getLogger("sidekick.ops")


def _err(status: int, message: str, **extra) -> HTTPException:
    return HTTPException(status, {"message": message, **extra})


def _field(field: str, message: str) -> HTTPException:
    return HTTPException(422, {"errors": [{"field": field, "message": message}], "message": message})


Qty = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=3, allow_inf_nan=False)]
Days = Annotated[int, Field(ge=0, le=3650)]


class ParamsIn(BaseModel):
    """Unknown = null, confirmed none = 0. Fields left out keep their last value; a correction appends a new row."""
    model_config = ConfigDict(extra="forbid")
    variant: str | None = None
    reserve: Qty | None = None
    batch: Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=3, allow_inf_nan=False)] | None = None
    shelf_life_days: Days | None = None
    capacity: Qty | None = None
    lead_time_days: Days | None = None
    cover_days: Days | None = None


class ForecastIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    variant: str | None = None
    horizon: int = Field(default=7, ge=1, le=90)


class OwnerDemandIn(BaseModel):
    """Demand the owner enters instead of a forecast: always shown as the owner's assumption."""
    model_config = ConfigDict(extra="forbid")
    units: Qty
    note: str | None = Field(default=None, max_length=300)


class SaasIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start_customers: Qty
    retention: Annotated[Decimal, Field(ge=0, le=1, max_digits=6, decimal_places=4, allow_inf_nan=False)]
    new_customers: Qty = Decimal(0)


class PlanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    variant: str | None = None
    horizon: int | None = Field(default=None, ge=1, le=90)
    demand: OwnerDemandIn | None = None
    saas: SaasIn | None = None


Money = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=4, allow_inf_nan=False)]


class SaasSide(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start_customers: Qty
    retention: Annotated[Decimal, Field(ge=0, le=1, max_digits=6, decimal_places=4, allow_inf_nan=False)]
    new_customers: Qty = Decimal(0)


class FnbSide(BaseModel):
    model_config = ConfigDict(extra="forbid")
    buyers_per_day: Qty
    units_per_buyer: Qty
    selling_days: Annotated[int, Field(ge=0, le=366)]


class SideIn(BaseModel):
    """One option. Volume is exactly one of: units per period, SaaS billing (customers x retention + new), or
    F&B (buyers per day x units per buyer x selling days)."""
    model_config = ConfigDict(extra="forbid")
    price: Money | None = None
    units: Qty | None = None
    saas: SaasSide | None = None
    fnb: FnbSide | None = None


class WhatIfIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    direction: str = Field(pattern="^(Tetap|Naik|Turun)$")
    a: SideIn
    b: SideIn
    variable_cost: Money | None = None     # per unit; null = empty (revenue only), 0 = confirmed zero
    fixed_cost: Money | None = None        # per period; null = empty (stops at the margin), 0 = confirmed zero
    period: str = Field(min_length=1, max_length=40)
    unit: str | None = Field(default=None, max_length=60)
    note: str | None = Field(default=None, max_length=500)


class PriceIncreaseIn(BaseModel):
    """One owner input: the increase per unit in whole rupiah (strict int: no strings, no decimals)."""
    model_config = ConfigDict(extra="forbid")
    increase: int = Field(strict=True, ge=0, le=1_000_000_000)
    variant: str | None = None


def _jd(o) -> str:
    return json.dumps(o, ensure_ascii=False, default=str)


def mount_ops(app: FastAPI, *, pool, authed, require_member, product_path, lock, settings: Settings,
              provider_overrides: dict | None = None):
    def pbase(ctx, b, p):
        product_path(ctx, b, p)
        return ctx.conn

    def variant_of(c, p, raw):
        try:
            return od.parse_variant(c, p, raw)
        except ValueError as e:
            raise _field("variant", str(e)) from None

    # ---- stock / supply / usage / parameters (stored inputs) ------------------------------------
    @app.put("/businesses/{b}/products/{p}/ops/params")
    def put_params(b: str, p: str, body: ParamsIn, ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        vid, _ = variant_of(c, p, body.variant)
        lock(c, "ops:" + p)
        base = od.effective_params(c, p, vid)
        vals = {k: (getattr(body, k) if k in body.model_fields_set else (base[k] if base else None)) for k in od.PARAM_FIELDS}
        row = c.execute("INSERT INTO sector_params (business_id, product_id, product_variant_id, reserve, batch, shelf_life_days, "
                        "capacity, lead_time_days, cover_days, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                        (b, p, vid, *vals.values(), ctx.user_id)).fetchone()
        c.execute("SELECT bump_data_revision(%s,%s)", (p, b))
        return {"params": od.params_out(row), "data_revision": od.plan_revision(c, p, vid)}

    @app.get("/businesses/{b}/products/{p}/ops/params")
    def get_params(b: str, p: str, variant: str | None = None, ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        vid, _ = variant_of(c, p, variant)
        return {"params": od.params_out(od.effective_params(c, p, vid)),
                "history": [od.params_out(r) for r in od.param_rows(c, p, vid)], "data_revision": od.plan_revision(c, p, vid)}

    @app.get("/businesses/{b}/products/{p}/ops/inputs")
    def get_inputs(b: str, p: str, variant: str | None = None, ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        vid, name = variant_of(c, p, variant)

        def st(r):
            return {"stock_id": str(r["id"]), "quantity": od.plain(r["quantity"]), "unit": r["unit"], "measured_on": r["measured_on"],
                    "stockout": r["stockout"], "import_id": str(r["import_id"]), "recorded_at": r["created_at"],
                    "ref": {"type": "stok", "id": str(r["id"])}}
        hist = od.stock_history(c, p, vid)
        usage = od.usage_history(c, p, vid)

        def us(r):
            return {"usage_id": str(r["id"]), "measured_on": r["measured_on"], "peak_usage": od.plain(r["peak_usage"]),
                    "capacity": od.plain(r["capacity"]), "unit": r["usage_unit"], "capacity_unit": r["capacity_unit"],
                    "import_id": str(r["import_id"]), "recorded_at": r["created_at"]}
        return {"variant": {"id": vid, "name": name},
                "stock": {"latest": st(od.latest_stock(c, p, vid)) if hist else None, "history": [st(r) for r in hist]},
                "supply": {"rows": [{"supply_id": str(r["id"]), "quantity": od.plain(r["quantity"]), "unit": r["unit"],
                                     "arrives_on": r["arrives_on"], "confirmed_none": r["zero_confirmed"],
                                     "import_id": str(r["import_id"]), "recorded_at": r["created_at"]} for r in od.supply_rows(c, p, vid)]},
                "usage": {"latest": us(usage[-1]) if usage else None, "history": [us(r) for r in usage]},
                "params": od.params_out(od.effective_params(c, p, vid)), "data_revision": od.plan_revision(c, p, vid)}

    # ---- shared lookups -------------------------------------------------------------------------
    def latest_version(c, p):
        return c.execute("SELECT * FROM product_versions WHERE product_id=%s AND deleted_at IS NULL ORDER BY version_no DESC LIMIT 1", (p,)).fetchone()

    def biz(c, b):
        return c.execute("SELECT is_demo, timezone FROM businesses WHERE id=%s", (b,)).fetchone()

    def today_of(c, b) -> date:
        return store.local_day(biz(c, b)["timezone"])[0]

    # ---- F10: sales calendar, trend, forecast eligibility -------------------------------------------
    def day_out(d: sales.Day) -> dict:
        return {"date": d.day, "status": d.status.value, "units": od.plain(d.units)}

    def trend_out(t: sales.Trend) -> dict:
        note = None
        if not t.complete:
            note = (f"Periode ini memuat {t.missing_days} hari hilang dan {t.stockout_days} hari stok habis: angka dan persentase "
                    "tidak bersih. Hari hilang bukan nol.")
        elif t.previous_units == 0:
            note = "Dasar periode sebelumnya nol: baca perubahan dalam unit, bukan persen."
        return {"window": (t.current[1] - t.current[0]).days + 1, "current": list(t.current), "previous": list(t.previous),
                "current_units": od.plain(t.current_units), "previous_units": od.plain(t.previous_units), "unit": t.unit,
                "change_units": od.plain(t.change_units), "change_pct": None if t.change_pct is None else str(round(t.change_pct, 1)),
                "missing_days": t.missing_days, "stockout_days": t.stockout_days, "incomplete": not t.complete, "note": note}

    def forecast_out(f: sales.Forecast) -> dict:
        return {"available": f.available, "reason": f.reason, "cutoff": f.cutoff, "horizon": f.horizon, "unit": f.unit,
                "method": f.method, "eligible_days": f.eligible_days, "run_start": f.run_start,
                "values": [{"date": d, "units": str(v)} for d, v in od.demand_values(f)], "note": f.note, "summary": f.summary,
                "filter_note": "Filter 7 atau 30 hari hanya mengubah tampilan tren; syarat prakiraan memakai 30 hari lengkap berurutan."}

    @app.get("/businesses/{b}/products/{p}/ops/sales")
    def get_sales(b: str, p: str, variant: str | None = None, window: int = Query(7), end: date | None = None,
                  horizon: int = Query(7, ge=1, le=90), ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        vid, name = variant_of(c, p, variant)
        if window not in (7, 30):
            raise _field("window", "Periode tren harus 7 atau 30 hari.")
        if end and end > today_of(c, b):
            raise _field("end", "Batas tanggal tidak boleh di masa depan.")
        unit = latest_version(c, p)["unit"]
        cal, meta = od.calendar(c, p, vid, end)
        trends, notes = {}, {}
        for w in (7, 30):
            if len(cal) >= 2 * w:
                trends[str(w)] = trend_out(sales.trend(cal, w, unit))
            else:
                trends[str(w)] = None
                notes[str(w)] = f"Butuh {2 * w} hari kalender untuk membandingkan dua periode {w} hari; baru ada {len(cal)} hari."
        # horizon 7 (default) = the owner's T+1..T+7 forecast; another horizon keeps the older cutoff-based preview
        fc = forecast_out(sales.forecast_week(cal, unit, today_of(c, b)) if horizon == sales.HORIZON else sales.forecast(cal, horizon, unit)) if cal else {
            "available": False, "reason": "Belum ada data penjualan.", "cutoff": None, "horizon": horizon, "unit": unit,
            "method": sales.METHOD, "eligible_days": 0, "run_start": None, "values": [], "note": None, "summary": None, "filter_note": None}
        fc["stored"] = False   # a preview; POST /ops/forecasts stores it before the period it predicts
        known = [d for d in cal if d.units is not None]
        un = c.execute(f"SELECT coalesce(sum(units),0) AS u, count(DISTINCT sold_on) AS d, count(*) AS n FROM transactions t "
                       f"WHERE product_id=%s AND product_variant_id IS NULL AND {od.COUNTED}", (p,)).fetchone()
        per = {str(r["product_variant_id"]): r for r in c.execute(
            f"SELECT product_variant_id, sum(units) AS u, count(DISTINCT sold_on) AS d FROM transactions t WHERE product_id=%s "
            f"AND product_variant_id IS NOT NULL AND {od.COUNTED} GROUP BY 1", (p,))}
        rev = od.sales_revision(c, p, vid)
        stored = c.execute("SELECT id, created_at, data_revision, cutoff FROM sales_forecasts WHERE product_id=%s AND "
                           "product_variant_id IS NOT DISTINCT FROM %s::uuid AND horizon=%s ORDER BY created_at DESC, id DESC LIMIT 1",
                           (p, vid, horizon)).fetchone()
        return {"product_id": p, "variant": {"id": vid, "name": name, "kind": "varian" if vid else "tanpa_varian"}, "unit": unit,
                "data_revision": rev, "window": window,
                "period": {"first": meta["first"], "last": meta["last"], "days": len(cal)}, "calendar": [day_out(d) for d in cal],
                "status_counts": od.quality(cal), "total_units": od.plain(sum((d.units for d in known), Decimal(0))),
                "trend": trends[str(window)], "trend_note": notes.get(str(window)), "trends": trends, "trend_notes": notes,
                "forecast": fc, "stored_forecast": stored and {"forecast_id": str(stored["id"]), "created_at": stored["created_at"],
                                                              "cutoff": stored["cutoff"], "stale": stored["data_revision"] != rev},
                "unspecified": {"units": od.plain(un["u"]), "days": un["d"], "rows": un["n"],
                                "note": "Penjualan tanpa varian dihitung terpisah dan tidak dibagi ke varian."},
                "variants": [{"variant_id": str(v["id"]), "name": v["name"],
                              "units": od.plain(per[str(v["id"])]["u"]) if str(v["id"]) in per else "0",
                              "days": per[str(v["id"])]["d"] if str(v["id"]) in per else 0} for v in od.variants(c, p)],
                "superseded_days": [{"date": r["date"], "rows": r["rows"], "units": od.plain(r["units"])} for r in od.superseded_days(c, p)],
                "sources": {"import_ids": meta["import_ids"], "quality": od.quality(cal)}}

    # ---- F10: stored forecasts and their later evaluation -----------------------------------------
    def evaluate_fc(c, f: dict) -> dict:
        cal, _ = od.calendar(c, f["product_id"], f["product_variant_id"] and str(f["product_variant_id"]))
        by = {d.day: d for d in cal}
        act, pred, excluded = [], [], 0
        for ds, v in f["series"]:
            d = by.get(date.fromisoformat(ds))
            if d is None:
                continue
            if d.status in (sales.DayStatus.SOLD, sales.DayStatus.ZERO):
                act.append(float(d.units))
                pred.append(float(v))
            else:
                excluded += 1   # missing or out-of-stock actuals are not a fair yardstick
        last = by.get(f["cutoff"])
        if not act or last is None or last.units is None:
            return {"available": False, "n": 0, "horizon": f["horizon"], "coverage": 0.0, "excluded_days": excluded,
                    "reason": "Belum ada hari aktual yang lengkap pada periode prakiraan."}
        e = sales.evaluate(act, pred, float(last.units))
        return {"available": True, "n": e.n, "horizon": f["horizon"], "coverage": round(e.n / f["horizon"], 3), "excluded_days": excluded,
                "mape": None if e.mape is None else round(e.mape, 2), "mae": round(e.mae, 3), "baseline_mae": round(e.baseline_mae, 3),
                "baseline_mape": None if e.baseline_mape is None else round(e.baseline_mape, 2),
                "better_than_baseline": e.mae < e.baseline_mae,
                "note": "MAPE hanya memakai hari aktual positif; MAE memasukkan hari nol; pembanding = nilai terakhir yang teramati."}

    def fc_row_out(c, f: dict, newest: bool | None = None) -> dict:
        vid = f["product_variant_id"] and str(f["product_variant_id"])
        rev = od.sales_revision(c, f["product_id"], vid)
        if newest is None:
            newest = c.execute("SELECT id FROM sales_forecasts WHERE product_id=%s AND product_variant_id IS NOT DISTINCT FROM %s::uuid "
                               "AND horizon=%s ORDER BY created_at DESC, id DESC LIMIT 1", (f["product_id"], vid, f["horizon"])).fetchone()["id"] == f["id"]
        stale = f["data_revision"] != rev
        return {"forecast_id": str(f["id"]), "variant_id": vid, "cutoff": f["cutoff"], "horizon": f["horizon"], "unit": f["unit"],
                "method": f["method"], "eligible_days": f["eligible_days"], "run_start": f["run_start"],
                "values": [{"date": d, "units": v} for d, v in f["series"]], "origin": f["origin"], "created_at": f["created_at"],
                "data_revision": f["data_revision"], "current_revision": rev, "stale": stale, "current": newest and not stale,
                "sources": f["sources"], "evaluation": evaluate_fc(c, f), "ref": {"type": "prakiraan", "id": str(f["id"])}}

    @app.post("/businesses/{b}/products/{p}/ops/forecasts", status_code=201)
    def store_forecast(b: str, p: str, body: ForecastIn, response: Response, ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        require_pro(c, b, "prakiraan")
        vid, _ = variant_of(c, p, body.variant)
        lock(c, "forecast:" + p)
        f = make_forecast(c, b, p, vid, body.horizon, ctx.user_id)
        response.status_code = 201 if f["created"] else 200
        return fc_row_out(c, f["row"])

    def make_forecast(c, b, p, vid, horizon, uid) -> dict:
        """The stored forecast for the current data (created now, or the identical one already stored)."""
        unit = latest_version(c, p)["unit"]
        cal, meta = od.calendar(c, p, vid)
        # the owner-facing 7 days are T+1..T+7 of the business's local day, like the preview; other horizons keep the cut-off anchor
        fc = (sales.forecast_week(cal, unit, today_of(c, b)) if horizon == sales.HORIZON else sales.forecast(cal, horizon, unit)) if cal else None
        if not fc or not fc.available:
            raise _err(409, (fc.reason if fc else "Belum ada data penjualan.") + " Prakiraan tidak dibuat.", code="forecast_unavailable",
                       eligible_days=fc.eligible_days if fc else 0, cutoff=str(fc.cutoff) if fc else None)
        anchor = today_of(c, b) if horizon == sales.HORIZON else fc.cutoff   # the day T the 7 dates start after
        rev = od.sales_revision(c, p, vid)
        series = [[str(d), str(v)] for d, v in od.demand_values(fc)]
        origin = "Data Demo" if biz(c, b)["is_demo"] else "Data Aktual"
        row = c.execute(
            "INSERT INTO sales_forecasts (business_id, product_id, product_variant_id, cutoff, horizon, unit, method, eligible_days, "
            "run_start, series, data_revision, sources, origin, created_by, anchor_on) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s::jsonb,%s,%s,%s) "
            "ON CONFLICT DO NOTHING RETURNING *",
            (b, p, vid, fc.cutoff, horizon, unit, fc.method, fc.eligible_days, fc.run_start, _jd(series), rev,
             _jd({"import_ids": meta["import_ids"], "first": meta["first"], "last": meta["last"], "quality": od.quality(cal)}),
             origin, uid, anchor)).fetchone()
        if row:
            return {"row": row, "created": True}
        row = c.execute("SELECT * FROM sales_forecasts WHERE product_id=%s AND product_variant_id IS NOT DISTINCT FROM %s::uuid "
                        "AND cutoff=%s AND horizon=%s AND data_revision=%s AND anchor_on=%s", (p, vid, fc.cutoff, horizon, rev, anchor)).fetchone()
        return {"row": row, "created": False}

    @app.get("/businesses/{b}/products/{p}/ops/forecasts")
    def list_forecasts(b: str, p: str, variant: str | None = None, ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        vid, _ = variant_of(c, p, variant)
        rows = c.execute("SELECT * FROM sales_forecasts WHERE product_id=%s AND product_variant_id IS NOT DISTINCT FROM %s::uuid "
                         "ORDER BY created_at DESC, id DESC", (p, vid)).fetchall()
        first_of = {}
        for r in rows:
            first_of.setdefault(r["horizon"], r["id"])
        outs = [fc_row_out(c, r, first_of[r["horizon"]] == r["id"]) for r in rows]
        summary = {}
        for o in outs:
            s_ = summary.setdefault(o["horizon"], {"variant_id": vid, "horizon": o["horizon"], "forecasts": 0, "evaluated": 0,
                                                   "mae": [], "baseline_mae": []})
            s_["forecasts"] += 1
            if o["evaluation"]["available"]:
                s_["evaluated"] += 1
                s_["mae"].append(o["evaluation"]["mae"])
                s_["baseline_mae"].append(o["evaluation"]["baseline_mae"])
        for s_ in summary.values():
            m, bm = s_.pop("mae"), s_.pop("baseline_mae")
            s_["mean_mae"] = round(sum(m) / len(m), 3) if m else None
            s_["mean_baseline_mae"] = round(sum(bm) / len(bm), 3) if bm else None
        return {"forecasts": outs, "summary": sorted(summary.values(), key=lambda x: x["horizon"])}

    @app.get("/businesses/{b}/products/{p}/ops/forecasts/{fid}")
    def get_forecast(b: str, p: str, fid: str, ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        r = fetch_one(c, "SELECT * FROM sales_forecasts WHERE id=%s AND product_id=%s", fid, p)
        if not r:
            raise _err(404, "Prakiraan tidak ditemukan.")
        return fc_row_out(c, r)

    def fetch_one(c, q, rid, *args):
        try:
            uuid.UUID(str(rid))
        except ValueError:
            return None   # a malformed id never reaches SQL (it would abort the transaction)
        return c.execute(q, (rid, *args)).fetchone()

    # ---- F11: plans ---------------------------------------------------------------------------------
    def demand_source(c, b, p, vid, horizon, body, uid):
        """(forecast row | None, values | None, label). Never a plan from an ineligible forecast: either the owner's
        own number (labelled so), or a 409 that says what is missing."""
        if body.demand is not None:
            return None, None
        try:
            made = make_forecast(c, b, p, vid, horizon, uid)
        except HTTPException as e:
            if e.status_code == 409:
                raise _err(409, e.detail["message"].replace("Prakiraan tidak dibuat.", "Rencana tidak dibuat dari prakiraan yang belum memenuhi "
                           "syarat. Lengkapi data atau isi permintaan sebagai asumsi pemilik."), code="forecast_unavailable",
                           eligible_days=e.detail.get("eligible_days"), cutoff=e.detail.get("cutoff")) from None
            raise
        row = made["row"]
        return row, [(date.fromisoformat(d), Decimal(v)) for d, v in row["series"]]

    def supply_window(rows, as_of: date, until: date):
        """(known, [(arrival date, quantity)]). Known once the supply ledger holds a row dated at or after the stock
        reading; a confirmed zero counts, an empty ledger is unknown."""
        after = [(r["arrives_on"], r["quantity"]) for r in rows if r["arrives_on"] >= as_of]
        return bool(after), after

    def plan_out(c, row: dict, newest: bool | None = None) -> dict:
        vid = row["product_variant_id"] and str(row["product_variant_id"])
        rev = od.plan_revision(c, row["product_id"], vid)
        if newest is None:
            newest = c.execute("SELECT id FROM ops_plans WHERE product_id=%s AND product_variant_id IS NOT DISTINCT FROM %s::uuid AND sector=%s "
                               "ORDER BY created_at DESC, id DESC LIMIT 1", (row["product_id"], vid, row["sector"])).fetchone()["id"] == row["id"]
        res = row["result"]
        fid = row["forecast_id"]
        fc = fid and c.execute("SELECT id, sources FROM sales_forecasts WHERE id=%s", (fid,)).fetchone()
        stale = row["data_revision"] != rev
        return {"plan_id": str(row["id"]), "sector": row["sector"], "variant_id": vid, "demand_source": row["demand_source"],
                "demand": res["demand"], "action": res["action"], "missing": row["missing"], "warnings": res["warnings"],
                "ask": res.get("ask"), "as_of": res.get("as_of"), "inputs": row["inputs"],
                "forecast": fc and {"forecast_id": str(fc["id"]), "sources": fc["sources"], "ref": {"type": "prakiraan", "id": str(fc["id"])}},
                "origin": row["origin"], "created_at": row["created_at"], "data_revision": row["data_revision"], "current_revision": rev,
                "stale": stale, "current": newest and not stale, "ref": {"type": "rencana", "id": str(row["id"])}}

    @app.post("/businesses/{b}/products/{p}/ops/plans", status_code=201)
    def make_plan(b: str, p: str, body: PlanIn, response: Response, ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        require_pro(c, b, "rencana")
        vid, vname = variant_of(c, p, body.variant)
        ver = latest_version(c, p)
        sector = od.SECTOR[ver["industry"]]
        if sector != "saas" and body.saas is not None:
            raise _field("saas", "Masukan pelanggan hanya untuk produk Software/SaaS.")
        lock(c, "plan:" + p)
        today = today_of(c, b)
        par = od.effective_params(c, p, vid)
        pr = {k: (par[k] if par else None) for k in od.PARAM_FIELDS}
        inputs: dict = {"params": od.params_out(par), "variant": {"id": vid, "name": vname}}
        warnings: list[str] = []
        ask = None
        fc_row, label = None, None
        if sector == "saas":
            result, missing, source = saas_plan(c, p, vid, body, pr, inputs, ver)
        else:
            horizon = body.horizon or (max(7, pr["cover_days"] or 0) if sector == "retail" else 7)
            got = demand_source(c, b, p, vid, horizon, body, ctx.user_id)
            fc_row, vals = got
            st = od.latest_stock(c, p, vid)
            as_of = st["measured_on"] if st else (fc_row["cutoff"] if fc_row else today)
            known, arrivals = supply_window(od.supply_rows(c, p, vid), as_of, as_of)
            inputs.update(stock=st and {"stock_id": str(st["id"]), "quantity": od.plain(st["quantity"]), "unit": st["unit"],
                                        "measured_on": str(st["measured_on"])},
                          supply=[{"arrives_on": str(d), "quantity": od.plain(q)} for d, q in arrivals],
                          forecast_id=fc_row and str(fc_row["id"]), owner_demand=body.demand and od.plain(body.demand.units))
            if fc_row and st and fc_row["cutoff"] != st["measured_on"]:
                warnings.append(f"Stok diukur {st['measured_on']}, sedangkan data penjualan berakhir {fc_row['cutoff']}: prakiraan dianggap "
                                "mulai sehari setelah stok diukur.")
            src_label = "Prakiraan model (Exponential Smoothing)" if fc_row else "Asumsi pemilik" + (f": {body.demand.note}" if body.demand.note else "")
            if sector == "fnb":
                result, missing = fnb_result(c, p, vid, vals, body, pr, st, arrivals, known, as_of, fc_row, src_label, warnings)
            else:
                result, missing = retail_result(vals, body, pr, st, arrivals, known, as_of, src_label, warnings)
            source = "prakiraan" if fc_row else "asumsi pemilik"
        result["warnings"] = warnings
        result["ask"] = result.get("ask")
        rev = od.plan_revision(c, p, vid)
        origin = "Data Demo" if biz(c, b)["is_demo"] else "Data Aktual"
        last = c.execute("SELECT * FROM ops_plans WHERE product_id=%s AND product_variant_id IS NOT DISTINCT FROM %s::uuid AND sector=%s "
                         "ORDER BY created_at DESC, id DESC LIMIT 1", (p, vid, sector)).fetchone()
        fid = fc_row and fc_row["id"]
        if last and last["data_revision"] == rev and last["forecast_id"] == fid and json.loads(_jd(last["result"])) == json.loads(_jd(result)) \
                and json.loads(_jd(last["inputs"])) == json.loads(_jd(inputs)):
            response.status_code = 200
            return plan_out(c, last, True)
        row = c.execute("INSERT INTO ops_plans (business_id, product_id, version_id, product_variant_id, sector, forecast_id, demand_source, "
                        "inputs, result, missing, data_revision, origin, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,%s,%s,%s) "
                        "RETURNING *", (b, p, ver["id"], vid, sector, fid, source, _jd(inputs), _jd(result), _jd(missing), rev, origin,
                                        ctx.user_id)).fetchone()
        return plan_out(c, row, True)

    def fnb_result(c, p, vid, vals, body, pr, st, arrivals, known, as_of, fc_row, src_label, warnings):
        for_date = (fc_row["cutoff"] if fc_row else as_of) + timedelta(days=1)
        demand = vals[0][1] if vals else body.demand.units
        supply = sum((q for d, q in arrivals if d <= for_date), Decimal(0)) if known else None
        fp = operations.fnb_plan(demand, reserve=pr["reserve"], sellable_stock=st["quantity"] if st else None, certain_supply=supply,
                                 batch=pr["batch"], capacity=pr["capacity"], shelf_life_days=pr["shelf_life_days"], days_to_sell=1)
        if fp.shelf_life_ok is False:
            warnings.append(f"Masa simpan {pr['shelf_life_days']} hari kurang dari 1 hari jual: produksi sebaiknya tidak disiapkan dahulu.")
        if fp.shortage:
            warnings.append(f"Kapasitas hanya cukup untuk {od.plain(fp.producible)}; kekurangan {od.plain(fp.shortage)} dari {od.plain(fp.produce)}.")
        return ({"demand": {"units": od.plain(demand), "unit": latest_version(c, p)["unit"], "for_date": str(for_date), "source": src_label,
                            "label": src_label},
                 "action": {"net_need": od.plain(fp.net_need), "produce": od.plain(fp.produce), "producible": od.plain(fp.producible),
                            "shortage": od.plain(fp.shortage), "shelf_life_ok": fp.shelf_life_ok},
                 "as_of": str(as_of)}, fp.missing)

    def retail_result(vals, body, pr, st, arrivals, known, as_of, src_label, warnings):
        usage = [v for _, v in vals] if vals else body.demand.units
        receipts = {(d - as_of).days: q for d, q in arrivals if (d - as_of).days >= 1 and q > 0} if known else None
        rp = operations.retail_plan(stock=st["quantity"] if st else None, daily_usage=usage, lead_time_days=pr["lead_time_days"],
                                    cover_days=pr["cover_days"], reserve=pr["reserve"], receipts=receipts, today=as_of)
        if rp.order_in_days is not None and rp.order_in_days < 0:
            warnings.append(f"Pesanan seharusnya sudah dibuat {abs(rp.order_in_days)} hari lalu (stok habis lebih cepat dari waktu pengadaan).")
        return ({"demand": {"total_over_cover": od.plain(rp.demand_total), "cover_days": pr["cover_days"], "source": src_label, "label": src_label,
                            "daily": [od.plain(v) for v in usage] if isinstance(usage, list) else od.plain(usage)},
                 "action": {"days_left": rp.days_left, "order_in_days": rp.order_in_days, "order_by": rp.order_by and str(rp.order_by),
                            "order_quantity": od.plain(rp.order_quantity), "no_depletion": rp.no_depletion,
                            "assumes_no_receipts": rp.assumes_no_receipts}, "as_of": str(as_of)}, rp.missing)

    def saas_plan(c, p, vid, body, pr, inputs, ver):
        usage = od.usage_history(c, p, vid)
        u = usage[-1] if usage else None
        reserve_known = pr["reserve"] is not None
        sa = body.saas
        sp = operations.saas_plan(start_customers=sa.start_customers if sa else Decimal(0), retention=sa.retention if sa else Decimal(1),
                                  new_customers=sa.new_customers if sa else Decimal(0), peak_usage=u and u["peak_usage"],
                                  capacity=u and u["capacity"], reserve=pr["reserve"] if reserve_known else Decimal(0),
                                  usage_unit=u and u["usage_unit"], capacity_unit=u and u["capacity_unit"])
        missing = list(sp.missing)
        if not reserve_known:
            missing.append("cadangan kapasitas")
            sp.extra_capacity, sp.capacity_withheld = None, True
        if not sa:
            missing.insert(0, "pelanggan awal dan retensi")
        inputs.update(usage=u and {"usage_id": str(u["id"]), "peak_usage": od.plain(u["peak_usage"]), "capacity": od.plain(u["capacity"]),
                                   "unit": u["usage_unit"], "capacity_unit": u["capacity_unit"], "measured_on": str(u["measured_on"])},
                      saas=sa and {"start_customers": od.plain(sa.start_customers), "retention": od.plain(sa.retention),
                                   "new_customers": od.plain(sa.new_customers)})
        period = re.sub(r"^per\s+", "", ver["unit"])
        ask = None
        if sp.capacity_withheld:
            ask = ("Tambahkan metrik layanan (pemakaian puncak dan kapasitas tersedia dalam satuan yang sama, misalnya transaksi/menit, "
                   "serta cadangan kapasitas) sebelum kapasitas tambahan diusulkan.")
        label = "Asumsi pemilik (pelanggan awal, retensi, pelanggan baru)" if sa else None
        return ({"demand": {"billing_volume": od.plain(sp.billing_volume) if sa else None, "billing_period": period, "source": label,
                            "label": label},
                 "action": {"extra_capacity": od.plain(sp.extra_capacity), "capacity_withheld": sp.capacity_withheld,
                            "peak_basis": "pemakaian puncak terbaru yang tercatat (bukan prakiraan)" if u else None},
                 "ask": ask, "as_of": str(u["measured_on"]) if u else None}, missing, "asumsi pemilik" if sa else "tidak ada")

    @app.get("/businesses/{b}/products/{p}/ops/plans")
    def list_plans(b: str, p: str, variant: str | None = None, ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        vid, _ = variant_of(c, p, variant)
        rows = c.execute("SELECT * FROM ops_plans WHERE product_id=%s AND product_variant_id IS NOT DISTINCT FROM %s::uuid "
                         "ORDER BY created_at DESC, id DESC", (p, vid)).fetchall()
        seen = set()
        out = []
        for r in rows:
            out.append(plan_out(c, r, r["sector"] not in seen))
            seen.add(r["sector"])
        return {"plans": out}

    @app.get("/businesses/{b}/products/{p}/ops/plans/{plan_id}")
    def get_plan(b: str, p: str, plan_id: str, ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        r = fetch_one(c, "SELECT * FROM ops_plans WHERE id=%s AND product_id=%s", plan_id, p)
        if not r:
            raise _err(404, "Rencana tidak ditemukan.")
        return plan_out(c, r)

    # ---- F12: What-If calculator and saved scenarios --------------------------------------------------
    def rp(x) -> str:
        n = int(Decimal(x).quantize(Decimal(1)))
        return "Rp" + f"{abs(n):,}".replace(",", ".")

    def side_units(side: SideIn, name: str, industry: str) -> Decimal:
        modes = [m for m in ("units", "saas", "fnb") if getattr(side, m) is not None]
        if len(modes) != 1:
            raise _field(name, "Isi tepat satu cara menghitung volume: units, saas, atau fnb.")
        if side.units is not None:
            return side.units
        if side.saas is not None:
            if industry != "Software/SaaS":
                raise _field(name + ".saas", "Volume berlangganan hanya untuk produk Software/SaaS.")
            return whatif.saas_units(side.saas.start_customers, side.saas.retention, side.saas.new_customers)
        if industry != "F&B":
            raise _field(name + ".fnb", "Volume pembeli per hari hanya untuk produk F&B.")
        return whatif.fnb_units(side.fnb.buyers_per_day, side.fnb.units_per_buyer, side.fnb.selling_days)

    def scenario_calc(body: WhatIfIn, ver: dict) -> tuple[dict, dict]:
        """(normalised inputs, result): deterministic Decimal arithmetic, no model involved."""
        active = ver["price"]
        if body.a.price is not None and body.a.price != active:
            raise _field("a.price", f"Skenario A memakai harga aktif produk ({rp(active)}); harga produk diubah lewat versi baru.")
        pa = active
        pb_ = body.b.price if body.b.price is not None else (active if body.direction == "Tetap" else None)
        if pb_ is None:
            raise _field("b.price", "Isi harga B untuk pilihan Naik atau Turun.")
        ok = {"Tetap": pb_ == pa, "Naik": pb_ > pa, "Turun": pb_ < pa}[body.direction]
        if not ok:
            word = "sama dengan" if pb_ == pa else "lebih tinggi dari" if pb_ > pa else "lebih rendah dari"
            raise _field("direction", f"Pilihan {body.direction} tidak cocok: harga B {rp(pb_)} {word} harga aktif {rp(pa)}.")
        ua, ub = side_units(body.a, "a", ver["industry"]), side_units(body.b, "b", ver["industry"])
        unit = body.unit or ver["unit"]
        sa = whatif.Scenario(price=pa, units=ua, unit=unit, period=body.period, variable_cost=body.variable_cost, fixed_cost=body.fixed_cost)
        sb = sa.model_copy(update={"price": pb_, "units": ub})
        cmp_ = whatif.compare(sa, sb)

        def res(sc, r):
            return {"price": od.plain(sc.price), "units": od.plain(sc.units), "revenue": od.plain(r.revenue),
                    "contribution": od.plain(r.contribution), "profit": od.plain(r.profit), "status": r.status}
        vc = body.variable_cost
        unit_margin = pa - (vc or Decimal(0))   # revenue effect without a variable cost, margin effect with one
        drivers = {"price_effect": od.plain((pb_ - pa) * ub), "volume_effect": od.plain((ub - ua) * unit_margin),
                   "basis": "kontribusi" if vc is not None else "pendapatan"}
        notes = []
        if body.variable_cost is None:
            notes.append("Biaya variabel kosong: hanya pendapatan yang dihitung.")
        elif body.variable_cost == 0:
            notes.append("Biaya variabel 0 dikonfirmasi pemilik.")
        if body.fixed_cost is None:
            notes.append("Biaya tetap kosong: perhitungan berhenti pada margin kontribusi, laba tidak dihitung.")
        elif body.fixed_cost == 0:
            notes.append("Biaya tetap 0 dikonfirmasi pemilik.")
        headline = None
        if cmp_.b_status:
            d = cmp_.profit_diff
            move = f"laba {'turun' if d < 0 else 'naik' if d > 0 else 'tetap'}" + (f" {rp(abs(d))} dibanding A" if d else " dibanding A")
            state = {"untung": "Masih untung" if d < 0 else "Untung", "impas": "Impas", "rugi": "Rugi"}[cmp_.b_status]
            headline = f"{state}: {move}. Laba B {'' if cmp_.b.profit >= 0 else '-'}{rp(cmp_.b.profit)}."
        inputs = {"direction": body.direction, "a": {"price": od.plain(pa), **side_json(body.a)}, "b": {"price": od.plain(pb_), **side_json(body.b)},
                  "variable_cost": od.plain(body.variable_cost), "fixed_cost": od.plain(body.fixed_cost), "period": body.period, "unit": unit}
        result = {"unit": unit, "period": body.period, "a": res(sa, cmp_.a), "b": res(sb, cmp_.b), "profit_diff": od.plain(cmp_.profit_diff),
                  "contribution_diff": od.plain(cmp_.contribution_diff), "b_status": cmp_.b_status, "drivers": drivers, "headline": headline,
                  "notes": notes}
        return inputs, result

    def side_json(side: SideIn) -> dict:
        if side.units is not None:
            return {"units": od.plain(side.units)}
        if side.saas is not None:
            return {"saas": {k: od.plain(v) for k, v in side.saas.model_dump().items()}}
        return {"fnb": {k: (od.plain(v) if isinstance(v, Decimal) else v) for k, v in side.fnb.model_dump().items()}}

    @app.post("/businesses/{b}/products/{p}/ops/whatif/calculate")
    def calculate(b: str, p: str, body: WhatIfIn, ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        inputs, result = scenario_calc(body, latest_version(c, p))
        return {**result, "direction": body.direction, "active_price": inputs["a"]["price"], "inputs": inputs, "saved": False}

    def scen_out(c, r: dict, newest: bool | None = None) -> dict:
        child = c.execute("SELECT id FROM whatif_scenarios WHERE parent_id=%s", (r["id"],)).fetchone()
        cur = latest_version(c, r["product_id"])
        ver = c.execute("SELECT version_no FROM product_versions WHERE id=%s", (r["version_id"],)).fetchone()
        return {"scenario_id": str(r["id"]), "product_id": str(r["product_id"]), "version_id": str(r["version_id"]), "version_no": ver["version_no"],
                "active_price": od.plain(r["active_price"]), "active_price_now": od.plain(cur["price"]),
                "active_price_changed": cur["price"] != r["active_price"], "direction": r["direction"], "inputs": r["inputs"],
                "result": r["result"], "parent_id": r["parent_id"] and str(r["parent_id"]), "superseded_by": child and str(child["id"]),
                "current": child is None, "created_at": r["created_at"], "note": r["inputs"].get("note"),
                "ref": {"type": "skenario", "id": str(r["id"])}}

    def save_row(c, b, p, ver, inputs, result, parent, uid, note):
        h = hashlib.sha256(_jd([inputs, str(ver["id"]), od.plain(ver["price"]), parent and str(parent)]).encode()).hexdigest()
        stored = {**inputs, **({"note": note} if note else {})}
        row = c.execute("INSERT INTO whatif_scenarios (business_id, product_id, version_id, active_price, direction, inputs, result, input_hash, "
                        "parent_id, created_by) VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING *",
                        (b, p, ver["id"], ver["price"], inputs["direction"], _jd(stored), _jd(result), h, parent, uid)).fetchone()
        if row:
            return row, True
        return c.execute("SELECT * FROM whatif_scenarios WHERE product_id=%s AND input_hash=%s", (p, h)).fetchone(), False

    @app.post("/businesses/{b}/products/{p}/ops/scenarios", status_code=201)
    def save_scenario(b: str, p: str, body: WhatIfIn, response: Response, ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        require_pro(c, b, "skenario")
        ver = latest_version(c, p)
        inputs, result = scenario_calc(body, ver)
        lock(c, "scenario:" + p)
        row, created = save_row(c, b, p, ver, inputs, result, None, ctx.user_id, body.note)
        response.status_code = 201 if created else 200
        return scen_out(c, row)

    @app.get("/businesses/{b}/products/{p}/ops/scenarios")
    def list_scenarios(b: str, p: str, ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        return {"scenarios": [scen_out(c, r) for r in c.execute(
            "SELECT * FROM whatif_scenarios WHERE product_id=%s ORDER BY created_at DESC, id DESC", (p,))]}

    @app.get("/businesses/{b}/products/{p}/ops/scenarios/{sid}")
    def get_scenario(b: str, p: str, sid: str, ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        r = fetch_one(c, "SELECT * FROM whatif_scenarios WHERE id=%s AND product_id=%s", sid, p)
        if not r:
            raise _err(404, "Skenario tidak ditemukan.")
        return scen_out(c, r)

    class ReviseIn(BaseModel):
        model_config = ConfigDict(extra="forbid")
        direction: str | None = Field(default=None, pattern="^(Tetap|Naik|Turun)$")
        a: dict | None = None
        b: dict | None = None
        variable_cost: Money | None = None
        fixed_cost: Money | None = None
        period: str | None = Field(default=None, min_length=1, max_length=40)
        unit: str | None = Field(default=None, max_length=60)
        note: str | None = Field(default=None, max_length=500)

    VOLUME = ("units", "saas", "fnb")

    @app.post("/businesses/{b}/products/{p}/ops/scenarios/{sid}/revise")
    def revise(b: str, p: str, sid: str, body: ReviseIn, response: Response, ctx=Depends(authed)):
        """Change one or more numbers: a NEW scenario is calculated; the old one and its interpretation stay, marked stale."""
        c = pbase(ctx, b, p)
        require_pro(c, b, "skenario")
        old = fetch_one(c, "SELECT * FROM whatif_scenarios WHERE id=%s AND product_id=%s", sid, p)
        if not old:
            raise _err(404, "Skenario tidak ditemukan.")
        lock(c, "scenario:" + p)
        if c.execute("SELECT 1 FROM whatif_scenarios WHERE parent_id=%s", (old["id"],)).fetchone():
            raise _err(409, "Skenario ini sudah dihitung ulang; ubah skenario terbaru.", code="scenario_superseded")
        merged = {k: v for k, v in old["inputs"].items() if k != "note"}
        for k in body.model_fields_set:
            v = getattr(body, k)
            if k in ("a", "b") and v is not None:
                side = dict(merged[k])
                if any(m in v for m in VOLUME):
                    side = {kk: vv for kk, vv in side.items() if kk not in VOLUME}
                merged[k] = {**side, **v}
            elif k != "note":
                merged[k] = v if not isinstance(v, Decimal) else od.plain(v)
        try:
            new_body = WhatIfIn.model_validate(merged)
        except Exception as e:
            raise _field("body", "Perubahan tidak valid: " + str(e).splitlines()[0]) from None
        ver = c.execute("SELECT * FROM product_versions WHERE id=%s", (old["version_id"],)).fetchone()
        cur = latest_version(c, p)
        if cur["price"] != old["active_price"] and new_body.a.price is None:
            ver = cur           # the product's price changed since: A follows the active price
        inputs, result = scenario_calc(new_body, ver)
        if {k: v for k, v in inputs.items()} == {k: v for k, v in old["inputs"].items() if k != "note"} and ver["id"] == old["version_id"]:
            return scen_out(c, old)
        row, created = save_row(c, b, p, ver, inputs, result, old["id"], ctx.user_id, body.note if "note" in body.model_fields_set else old["inputs"].get("note"))
        response.status_code = 201 if created else 200
        return scen_out(c, row)

    # ---- F12 (revisi): dampak kenaikan harga per unit, 7 hari (read-only; no model unless /explain) -----
    def price_impact_of(c, b, p, body: PriceIncreaseIn) -> dict:
        vid, vname = variant_of(c, p, body.variant)
        ver = latest_version(c, p)
        price, unit = ver["price"], ver["unit"]
        if vid:   # the variant's own price for this version when set; never another variant's
            vr = c.execute("SELECT price, unit FROM variants WHERE version_id=%s AND product_variant_id=%s", (ver["id"], vid)).fetchone()
            if vr:
                price, unit = (vr["price"] if vr["price"] is not None else price), (vr["unit"] or unit)
        cal, _ = od.calendar(c, p, vid)
        fc = sales.forecast_week(cal, unit, today_of(c, b)) if cal else sales.Forecast(
            available=False, reason="Belum ada data penjualan.", cutoff=None, horizon=sales.HORIZON, unit=unit, eligible_days=0)
        est = None
        if fc.available:
            rows = [(r["sold_on"], r["units"], r["unit_price"]) for r in c.execute(
                f"SELECT sold_on, units, unit_price FROM transactions t WHERE product_id=%s AND product_variant_id IS NOT DISTINCT "
                f"FROM %s::uuid AND unit_price IS NOT NULL AND units>0 AND {od.COUNTED}", (p, vid))]
            est = pi.estimate(*pi.daily_series(cal, rows))
        ds_rows = []
        for d in c.execute("SELECT id, file_name, created_at FROM business_datasets WHERE business_id=%s ORDER BY created_at, id", (b,)).fetchall():
            ds_rows += [{**r, "dataset": str(d["id"]), "file": d["file_name"], "created_at": d["created_at"].isoformat()} for r in dataset.rows_from_db(
                c.execute("SELECT row_no, raw FROM dataset_rows WHERE dataset_id=%s ORDER BY row_no", (d["id"],)))]
        cost = pi.dataset_cost(ds_rows, ver["name"], vname)
        out = pi.compute(price_old=price, increase=body.increase, unit=unit, forecast=fc, est=est, cost=cost,
                         variant={"id": vid, "name": vname} if vid else None)
        out["basis"] = {"origin": "Data Demo" if biz(c, b)["is_demo"] else "Data Aktual", "forecast": out["forecast"] | {"values": None},
                        "cost": out["cost"], "sensitivity": out["sensitivity"], "price_source": "varian" if vid and vname else "produk"}
        return out

    @app.post("/businesses/{b}/products/{p}/ops/whatif/price-increase")
    def price_increase(b: str, p: str, body: PriceIncreaseIn, ctx=Depends(authed)):
        return price_impact_of(pbase(ctx, b, p), b, p, body)

    @app.post("/businesses/{b}/products/{p}/ops/whatif/price-increase/explain")
    def price_increase_explain(b: str, p: str, body: PriceIncreaseIn, ctx=Depends(authed)):
        c = pbase(ctx, b, p)
        require_pro(c, b, "tafsiran")
        res = json.loads(_jd(price_impact_of(c, b, p, body)))
        if res["sentence"] is None or not res["forecast"]["available"]:
            return {"explanation": None, "reason": "Belum ada angka dampak untuk dijelaskan."}
        facts = {"hasil": {k: v for k, v in res.items() if k != "basis"}, "kalimat": res["sentence"], "hari": 7}
        provider, refusal = select_provider(settings, is_demo=biz(c, b)["is_demo"], requested=None, overrides=provider_overrides)
        if provider is None:
            return {"explanation": None, "reason": refusal or "Layanan AI belum tersedia."}
        try:
            raw = provider.price_explain(pi.PriceExplainInput(data=facts)).data
            raw = json.loads(raw) if isinstance(raw, str) else raw
            text = raw["explanation"]
            if not isinstance(text, str) or not text.strip():
                raise ValueError
        except ProviderError as e:
            return {"explanation": None, "reason": e.reason}
        except Exception:  # noqa: BLE001  any unreadable answer keeps the numbers and drops only the explanation
            return {"explanation": None, "reason": "Respons layanan AI tidak dapat dibaca."}
        kept, dropped = dc.validate_explanation(text, dc.build_allowed(facts), why=False)
        if dropped or not kept:
            return {"explanation": None, "reason": "Penjelasan AI ditolak karena memuat angka yang tidak ada pada hasil hitung."}
        return {"explanation": kept, "reason": None, "provider": provider.provider}
