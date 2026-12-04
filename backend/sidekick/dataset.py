"""S2: a business dataset (price / cost / profit / margin table with no dates) is analysed, never turned into sales.

A row is one business case, not a sale: `estimasi_demand` is an estimate, there is no date and no actual units sold, so
no transaction is created and no daily trend is computed. Everything here is deterministic Python.
"""
import statistics
from decimal import Decimal

from . import ingest

NUMERIC = ("harga", "biaya", "profit", "margin", "modal_min", "modal_max", "estimasi_demand", "rating")
MAX_REJECTED_KEPT = 200
NO_TREND = ("Tren penjualan harian belum dapat dihitung: dataset ini tidak punya tanggal dan jumlah unit terjual aktual. "
            "Tidak ada transaksi yang dibuat dari berkas ini.")


def parse_rows(table: list[tuple[int, dict]]) -> tuple[list[dict], list[dict]]:
    """(valid rows [{row, ...role: value}], rejected [{row, reason}]) from a table already renamed to roles."""
    good, bad = [], []
    for no, rec in table[1:]:
        if "__error__" in rec:
            bad.append({"row": no, "reason": rec["__error__"]})
            continue
        row, why = {"row": no}, None
        for k in NUMERIC:
            raw = rec.get(k)
            if raw is None or str(raw).strip() == "":
                continue
            try:
                pct = isinstance(raw, str) and raw.strip().endswith("%")
                row[k] = ingest.parse_number(raw.strip()[:-1] if pct else raw) / (100 if pct else 1)
            except ValueError as e:
                why = f"{k}: {e}"
                break
            if row[k] < 0 and k != "profit":
                why = f"{k} tidak boleh negatif"
                break
        if why is None and "harga" not in row:
            why = "Harga kosong"
        if why:
            bad.append({"row": no, "reason": why})
            continue
        for k in ("bisnis", "target", "id"):
            v = rec.get(k)
            if v is not None and str(v).strip():
                row[k] = str(v).strip()[:100]
        good.append(row)
    return good, bad


def _dist(vals: list[Decimal]) -> dict | None:
    if not vals:
        return None
    f = sorted(float(v) for v in vals)
    q = statistics.quantiles(f, n=4, method="inclusive") if len(f) > 1 else [f[0]] * 3
    return {"n": len(f), "min": f[0], "p25": q[0], "median": q[1], "p75": q[2], "max": f[-1], "mean": statistics.fmean(f)}


def _margin(rows: list[dict]) -> tuple[list[dict], str, int]:
    """Margins as fractions. All in [0,1] -> fraction; all >=1 -> percent; a mix of both is ambiguous: use profit/price per
    row where possible and drop the margin of rows without them. Returns (rows, read_as, rows whose margin was dropped)."""
    ms = [r["margin"] for r in rows if "margin" in r]
    small, big = any(m < 1 for m in ms), any(m > 1 for m in ms)
    if small and big:
        out, dropped = [], 0
        for r in rows:
            r = dict(r)
            if "margin" in r:
                if r.get("harga") and "profit" in r:
                    r["margin"] = r["profit"] / r["harga"]
                else:
                    del r["margin"]
                    dropped += 1
            out.append(r)
        return out, "campuran", dropped
    percent = big
    return [{**r, "margin": r["margin"] / 100} if percent and "margin" in r else r for r in rows],         "persen" if percent else "pecahan", 0


def _deviating(rows: list[dict]) -> list[int]:
    """Rows whose margin differs from profit/price by more than 2 points (a note, not an error)."""
    return [r["row"] for r in rows if {"margin", "profit"} <= set(r) and r.get("harga")
            and abs(r["margin"] - r["profit"] / r["harga"]) > Decimal("0.02")]


def analyse(rows: list[dict], product: dict | None = None) -> dict:
    rows, read_as, dropped = _margin(rows)
    col = {k: [r[k] for r in rows if k in r] for k in NUMERIC}
    dist = {k: _dist(col[k]) for k in ("harga", "biaya", "profit", "margin") if col[k]}
    segs = []
    for t in sorted({r["target"] for r in rows if "target" in r}):
        g = [r for r in rows if r.get("target") == t]
        s = {"target": t, "count": len(g)}
        for k in ("harga", "profit", "margin"):
            v = [float(r[k]) for r in g if k in r]
            if v:
                s[k + "_median"] = statistics.median(v)
        d = [float(r["estimasi_demand"]) for r in g if "estimasi_demand" in r]
        if d:
            s["estimasi_demand_rata2"] = statistics.fmean(d)
        segs.append(s)
    segs.sort(key=lambda s: -s["count"])
    withm = sorted((r for r in rows if "margin" in r), key=lambda r: (r["margin"], r["row"]))

    def card(r):
        return {k: (float(v) if isinstance(v, Decimal) else v) for k, v in r.items()
                if k in ("row", "bisnis", "target", "harga", "biaya", "profit", "margin")}
    out = {"rows": len(rows), "columns_used": sorted({k for r in rows for k in r if k != "row"}), "distribution": dist,
           "margin_read_as": read_as, "segments": segs,
           "top_margin": [card(r) for r in reversed(withm[-5:])], "bottom_margin": [card(r) for r in withm[:5]],
           "notes": [NO_TREND]}
    if col["estimasi_demand"]:
        out["notes"].append("estimasi_demand adalah perkiraan di berkas, bukan unit terjual.")
    if read_as == "campuran":
        out["notes"].append("Margin ditulis dengan skala campuran (pecahan dan persen). Margin dihitung ulang dari laba dibagi harga"
                            + (f"; {dropped} baris tanpa laba tidak dipakai untuk margin." if dropped else "."))
    dev = _deviating(rows)
    out["margin_deviating_rows"] = dev[:20]
    if dev:
        out["notes"].append(f"Margin menyimpang dari laba/harga pada {len(dev)} baris (mis. baris "
                            f"{', '.join(map(str, dev[:5]))}); baris tetap dipakai apa adanya.")
    out["price_position"] = _position(rows, product)
    return out


def _position(rows: list[dict], product: dict | None) -> dict:
    """Where the active product's price sits among the dataset rows of the SAME business/product name; else why not."""
    if not product:
        return {"comparable": False, "reason": "Pilih produk aktif untuk membandingkan harga."}
    name = (product.get("name") or "").strip().lower()
    same = [r for r in rows if name and "bisnis" in r and (name in r["bisnis"].lower() or r["bisnis"].lower() in name)]
    if not same:
        return {"comparable": False, "reason": "Tidak ditampilkan: dataset tidak memuat usaha atau produk yang sama dengan "
                f"'{product['name']}', jadi harganya tidak sebanding."}
    price = Decimal(str(product["price"]))
    below = sum(r["harga"] <= price for r in same)
    return {"comparable": True, "matched_name": same[0]["bisnis"], "n": len(same), "product_price": float(price),
            "percentile": round(100 * below / len(same)), "median": statistics.median(float(r["harga"]) for r in same),
            "note": "Satuan harga produk dan dataset tidak diperiksa; bandingkan dengan hati-hati."}


def rows_from_db(db_rows) -> list[dict]:
    """Stored original text -> parsed rows again (same code as at preview, so the analysis never drifts)."""
    table = [(0, {})] + [(r["row_no"], r["raw"]) for r in db_rows]
    good, _ = parse_rows(table)
    return good
