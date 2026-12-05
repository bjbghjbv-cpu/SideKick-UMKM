"""F12 (revisi): dampak kenaikan harga per unit dalam 7 hari. Pure module: no database, no model.

Basis demand is the same forecast as Prediksi Permintaan. Price sensitivity is estimated ONLY from the product's own
(and variant's own) price history, and used only when it passes explicit checks; otherwise the answer is a break-even
threshold, never a prediction. Costs come in as given (None = unknown, never 0).
"""
import math
import warnings
from collections import Counter
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from pydantic import BaseModel

from . import sales

MIN_PRICED_DAYS = 30      # sold days with a recorded price
MIN_LEVEL_DAYS = 7        # days at each price level that counts as a level
MIN_SPREAD = Decimal("0.03")   # (max - min) / min between those levels
HOLDOUT_FRAC, HOLDOUT_MIN = 0.2, 7
CI_ALPHA = 0.10           # 90% interval
METHOD = "Regresi log-log (OLS): ln(unit) ~ ln(harga) + hari dalam pekan + tren"
SAAS_NOTE = "Prakiraan 7 hari memakai kalender penjualan produk; satuan langganan dihitung per hari penjualan tercatat."


class PriceExplainInput(BaseModel):
    data: dict


def rp(x) -> int:
    return int(Decimal(x).quantize(Decimal(1), ROUND_HALF_UP))


def fmt(n) -> str:
    n = int(n)
    return ("-" if n < 0 else "") + "Rp" + f"{abs(n):,}".replace(",", ".")


def _n(n) -> str:
    return f"{int(n):,}".replace(",", ".")


# ---- price history -> daily series ------------------------------------------------------------------
def daily_series(cal: list[sales.Day], price_rows: list[tuple[date, Decimal, Decimal]]) -> tuple[list[tuple[date, float, Decimal]], int]:
    """[(day, units, average price)] for SOLD days with a recorded price, and the number of confirmed-zero days left out.
    Average price = sum(units x price) / sum(units) over that day's priced rows. STOCKOUT/ZERO/MISSING days are not used."""
    agg: dict[date, list[Decimal]] = {}
    for d, u, p in price_rows:
        a = agg.setdefault(d, [Decimal(0), Decimal(0)])
        a[0] += u * p
        a[1] += u
    out = []
    for d in cal:
        if d.status == sales.DayStatus.SOLD and d.day in agg and agg[d.day][1] > 0 and d.units and d.units > 0:
            out.append((d.day, float(d.units), agg[d.day][0] / agg[d.day][1]))
    return out, sum(d.status == sales.DayStatus.ZERO for d in cal)


def _design(rows, with_price: bool, t0: date):
    import numpy as np
    X = []
    for d, _, p in rows:
        r = [1.0, float((d - t0).days)] + [1.0 if d.weekday() == k else 0.0 for k in range(1, 7)]
        if with_price:
            r.append(math.log(float(p)))
        X.append(r)
    return np.array(X)


def estimate(series: list[tuple[date, float, Decimal]], excluded_zero: int = 0) -> dict:
    """Status 'dipakai' (beta, ci, holdout) or 'belum_cukup' with the one check that failed."""
    n = len(series)
    out = {"status": "belum_cukup", "reason": None, "n_days": n, "excluded_zero_days": excluded_zero, "method": METHOD,
           "levels": [], "beta": None, "ci90": None, "holdout": None, "price_min": None, "price_max": None}
    if n:
        out["price_min"], out["price_max"] = min(p for _, _, p in series), max(p for _, _, p in series)
    if n < MIN_PRICED_DAYS:
        out["reason"] = f"Baru {n} hari terjual dengan harga tercatat; perlu minimal {MIN_PRICED_DAYS} hari."
        return out
    cnt = Counter(rp(p) for _, _, p in series)
    levels = sorted(k for k, c in cnt.items() if c >= MIN_LEVEL_DAYS and k > 0)
    out["levels"] = [{"price": k, "days": cnt[k]} for k in levels]
    if len(levels) < 2:
        out["reason"] = (f"Riwayat harga belum bervariasi: perlu minimal 2 tingkat harga, masing-masing {MIN_LEVEL_DAYS} hari terjual.")
        return out
    if Decimal(levels[-1] - levels[0]) / Decimal(levels[0]) < MIN_SPREAD:
        out["reason"] = "Selisih tingkat harga di riwayat kurang dari 3%, terlalu kecil untuk mengukur pengaruhnya pada jumlah terjual."
        return out
    import numpy as np
    import statsmodels.api as sm
    t0 = series[0][0]
    y = np.log([u for _, u, _ in series])
    h = max(HOLDOUT_MIN, math.ceil(HOLDOUT_FRAC * n))
    tr, te = slice(0, n - h), slice(n - h, n)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            Xp, Xb = _design(series, True, t0), _design(series, False, t0)
            mp = sm.OLS(y[tr], Xp[tr]).fit()
            mb = sm.OLS(y[tr], Xb[tr]).fit()
            act = np.exp(y[te])
            mae_m = float(np.mean(np.abs(np.exp(mp.predict(Xp[te])) - act)))
            mae_b = float(np.mean(np.abs(np.exp(mb.predict(Xb[te])) - act)))
            full = sm.OLS(y, Xp).fit()
            beta = float(full.params[-1])
            lo, hi = (float(v) for v in full.conf_int(alpha=CI_ALPHA)[-1])
    except Exception:  # noqa: BLE001  a failed fit is "not enough", never a crash
        out["reason"] = "Model harga tidak dapat dihitung dari data ini."
        return out
    if not all(map(math.isfinite, (beta, lo, hi, mae_m, mae_b))):
        out["reason"] = "Model harga tidak dapat dihitung dari data ini."
        return out
    out.update(beta=beta, ci90=[lo, hi], holdout={"n": h, "mae_model": mae_m, "mae_baseline": mae_b})
    if not mae_m < mae_b:
        out["reason"] = (f"Model dengan harga tidak lebih akurat daripada pola hari dan tren saja pada {h} hari uji terakhir "
                         f"(galat {mae_m:.1f} vs {mae_b:.1f} unit/hari).")
    elif not (beta < 0 and hi < 0):
        out["reason"] = "Pengaruh harga terhadap jumlah terjual belum meyakinkan: rentang 90% belum seluruhnya di bawah nol."
    else:
        out["status"] = "dipakai"
    return out


# ---- costs from Dataset Usaha ---------------------------------------------------------------------------------
def _norm(s: str) -> str:
    return " ".join(str(s).lower().split())


def dataset_cost(rows: list[dict], name: str, variant: str | None = None) -> dict:
    """rows: parsed dataset rows (+ 'dataset'/'file' keys). Exact (case-insensitive) name match, 'biaya' per unit only.
    A variant is matched only as '<product> <variant>'. Empty never becomes 0; profit/margin are never used."""
    want = _norm(f"{name} {variant}" if variant else name)
    hits = [r for r in rows if "bisnis" in r and _norm(r["bisnis"]) == want]
    if not hits:
        return {"known": False, "value": None, "source": None,
                "reason": f"Belum ada baris Dataset Usaha dengan nama persis '{name}{' ' + variant if variant else ''}'."}
    with_cost = [r for r in hits if r.get("biaya") is not None]
    if not with_cost:
        return {"known": False, "value": None, "source": None, "reason": "Baris Dataset Usaha untuk produk ini tidak punya biaya per unit."}
    # newest dataset that has a matching row with a cost wins; older datasets are ignored
    newest = max(with_cost, key=lambda r: (str(r.get("created_at") or ""), str(r.get("dataset") or ""))).get("dataset")
    use = [r for r in with_cost if r.get("dataset") == newest]
    vals = sorted(Decimal(r["biaya"]) for r in use)
    f = use[0]
    src = {"dataset": f.get("file"), "dataset_id": newest, "row": f["row"], "matched_rows": len(use), "kind": "tunggal"}
    note = None
    if vals[0] != vals[-1]:
        mid = len(vals) // 2
        value = vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2
        src.update(kind="median", row=None, min=rp(vals[0]), max=rp(vals[-1]))
        note = (f"Median dari {len(use)} baris ({fmt(rp(vals[0]))}–{fmt(rp(vals[-1]))}) di {f.get('file') or 'dataset'}: "
                "beberapa baris bernama sama dengan biaya berbeda, jadi dipakai nilai tengahnya.")
    else:
        value = vals[0]
    return {"known": True, "value": value, "reason": None, "source": src, "note": note}


# ---- the comparison ----------------------------------------------------------------------------------------------
def _pct(a: int, b: int) -> str | None:
    return None if not b else str(round((a - b) / b * 100, 1))


def compute(*, price_old, increase: int, unit: str, forecast: sales.Forecast, est: dict | None, cost: dict,
            fixed_cost: Decimal | None = None, variant: dict | None = None) -> dict:
    po = Decimal(price_old)
    pn = po + increase
    out = {"variant": variant, "unit": unit, "increase": increase, "price_old": rp(po), "price_new": rp(pn),
           "period_days": sales.HORIZON,
           "forecast": {"available": forecast.available, "reason": forecast.reason, "cutoff": forecast.cutoff,
                        "run_start": forecast.run_start, "method": forecast.method if forecast.available else None,
                        "eligible_days": forecast.eligible_days, "values": [], "period": None},
           "cost": {k: (rp(v) if k == "value" and v is not None else v) for k, v in cost.items()},
           "fixed_cost": {"known": fixed_cost is not None,
                          "value": None if fixed_cost is None else rp(fixed_cost),
                          "reason": None if fixed_cost is not None else "Dataset Usaha belum memuat biaya tetap per periode, jadi laba setelah biaya tetap tidak dihitung."},
           "sensitivity": None, "old": None, "new": None, "delta": None, "threshold": None, "metric": None,
           "sentence": None, "range_note": None}
    if not forecast.available:
        out["sentence"] = "Dampak 7 hari belum dapat dihitung: " + (forecast.reason or "prakiraan belum tersedia.")
        return out
    vals = [(d, Decimal(str(round(v, 2)))) for d, v in forecast.values]
    out["forecast"]["values"] = [{"date": d, "units": str(v)} for d, v in vals]
    out["forecast"]["period"] = {"from": vals[0][0], "to": vals[-1][0]}
    total = sum((v for _, v in vals), Decimal(0))
    u_old = rp(total)
    vc = cost["value"] if cost.get("known") else None
    out["metric"] = "kontribusi" if vc is not None else "omzet"
    label = "laba sebelum biaya tetap" if vc is not None else "omzet"

    def side(price, units):
        r = {"price": rp(price), "units": units, "revenue": rp(price) * units if units is not None else None}
        r["contribution"] = rp(price - vc) * units if vc is not None and units is not None else None
        if fixed_cost is not None and r["contribution"] is not None:
            r["profit"] = r["contribution"] - rp(fixed_cost)
        return r
    out["old"] = side(po, u_old)
    key = "contribution" if vc is not None else "revenue"
    if increase == 0:
        out["sensitivity"] = {"status": "tidak_diperlukan", "reason": "Tidak ada kenaikan harga."}
        out["new"] = {**out["old"], "units_range": None}
        out["delta"] = {"units": 0, "units_pct": "0.0" if u_old else None, "revenue": 0, "contribution": 0 if vc is not None else None}
        out["sentence"] = "Tanpa kenaikan harga, hasilnya sama dengan harga sekarang."
        return out
    use = est is not None and est["status"] == "dipakai" and po > 0
    out["sensitivity"] = {**{k: v for k, v in (est or {}).items() if k not in ("price_min", "price_max")},
                          "status": "dipakai" if use else "belum_cukup",
                          "reason": None if use else ((est or {}).get("reason") or "Riwayat harga tidak tersedia untuk produk ini."),
                          "price_min": rp(est["price_min"]) if est and est.get("price_min") is not None else None,
                          "price_max": rp(est["price_max"]) if est and est.get("price_max") is not None else None}
    if use:
        ratio = float(pn / po)
        f = lambda b: rp(Decimal(float(total) * ratio ** b))
        u_new = f(est["beta"])
        lo_u, hi_u = sorted((f(est["ci90"][0]), f(est["ci90"][1])))
        out["new"] = {**side(pn, u_new), "units_range": [lo_u, hi_u]}
        out["new"]["revenue_range"] = [rp(pn) * lo_u, rp(pn) * hi_u]
        if vc is not None:
            out["new"]["contribution_range"] = [rp(pn - vc) * lo_u, rp(pn - vc) * hi_u]
        if est["price_max"] is not None and pn > est["price_max"]:
            out["sensitivity"]["di_luar_rentang"] = True
            out["range_note"] = (f"Harga baru {fmt(rp(pn))} di atas harga tertinggi di riwayat ({fmt(rp(est['price_max']))}); "
                                 "perkiraan di luar rentang itu lebih tidak pasti.")
    else:
        out["new"] = {**side(pn, None), "units_range": None}
        out["new"]["revenue"] = out["new"]["contribution"] = None
    new, old = out["new"], out["old"]
    d = {"units": None, "units_pct": None, "revenue": None, "contribution": None}
    if new["units"] is not None:
        d["units"] = new["units"] - old["units"]
        d["units_pct"] = _pct(new["units"], old["units"])
        d["revenue"] = new["revenue"] - old["revenue"]
        if vc is not None:
            d["contribution"] = new["contribution"] - old["contribution"]
    out["delta"] = d
    a, b = fmt(rp(po)), fmt(rp(pn))
    if use:
        gain = d["contribution"] if vc is not None else d["revenue"]
        word = "naik" if gain > 0 else "turun" if gain < 0 else "tetap"
        pct = f" ({d['units_pct'].replace('.', ',')}%)" if d["units_pct"] is not None else ""
        out["sentence"] = (f"Jika harga naik dari {a} ke {b}, perkiraan unit terjual 7 hari berubah dari {_n(old['units'])} "
                           f"menjadi {_n(new['units'])}{pct}, sehingga {label} {word}"
                           + ("" if gain == 0 else f" {fmt(abs(gain))}") + ".")
    else:
        out["threshold"] = _threshold(po, pn, u_old, vc, out["old"])
        t = out["threshold"]
        if t["available"]:
            out["sentence"] = (f"Data riwayat belum cukup untuk memperkirakan unit terjual. Ambang hitung: dengan harga {b} Anda perlu "
                               f"minimal {_n(t['min_units'])} unit dalam 7 hari {t['label']}; unit boleh turun sampai {_n(t['max_drop'])} unit"
                               + (f" ({t['max_drop_pct'].replace('.', ',')}%)" if t["max_drop_pct"] is not None else "") + f" dari {_n(u_old)}. Ini batas hitung, bukan perkiraan permintaan.")
        else:
            out["sentence"] = "Data riwayat belum cukup untuk memperkirakan unit terjual. " + t["reason"]
    return out


def _threshold(po: Decimal, pn: Decimal, u_old: int, vc: Decimal | None, old: dict) -> dict:
    if vc is not None:
        if pn <= vc:
            return {"available": False, "reason": f"Harga baru {fmt(rp(pn))} belum di atas biaya per unit {fmt(rp(vc))}, jadi tidak ada ambang unit yang membuat laba kontribusi sama."}
        base, per, label = old["contribution"], rp(pn - vc), "agar laba sebelum biaya tetap sama"
    else:
        base, per, label = old["revenue"], rp(pn), "agar omzet sama"
    need = max(0, math.ceil(base / per)) if base > 0 else 0
    drop = max(0, u_old - need)
    return {"available": True, "label": label, "min_units": need, "max_drop": drop,
            "max_drop_pct": str(round(Decimal(drop) / Decimal(u_old) * 100, 1)) if u_old else None}
