"""Typed refs: resolve any claim reference to its original record, always with a business check.

`resolve` is the single read path used by the open-ref endpoint, by ref validation (draft/consultation
answers) and by the Critic's "original sources" input. Every query filters business_id first, so a ref of
another tenant simply does not exist for the caller (RLS repeats that rule in the database).
"""
import json
import re
import uuid

from . import competitors
from .review_roles import PRODUCT_SCOPED, REF_TYPES, RefOut

OPEN_ONLY = ("impor", "stok")        # openable as evidence, never cited by a model
OPEN_TYPES = REF_TYPES + OPEN_ONLY

_Q = {
    "pesaing": ("SELECT e.id, e.product_id, e.version_id, e.origin, e.observed_at AS at, r.is_current AS current,"
                " r.id AS run_id, o.name, o.url, o.price, o.currency, o.size, o.unit, o.benefit, e.snippet,"
                " o.business_name, o.product_name, o.kind, o.claims, o.urls"
                " FROM evidence e JOIN analysis_runs r ON r.id=e.run_id"
                " LEFT JOIN competitor_offers o ON o.evidence_id=e.id WHERE e.id=%s AND e.business_id=%s"),
    "reaksi": ("SELECT x.id, x.product_id, x.version_id, x.origin, x.updated_at AS at, r.is_current AS current,"
               " r.id AS run_id, x.status, x.attitude, x.reason, x.quote, x.assumption, p.profile, p.id AS persona_id"
               " FROM persona_reactions x JOIN analysis_runs r ON r.id=x.run_id JOIN personas p ON p.id=x.persona_id"
               " WHERE x.id=%s AND x.business_id=%s"),
    # an interview message belongs to the run it was spoken in; consultation messages have none
    "pesan": ("SELECT m.id, v.product_id, v.version_id, m.origin, m.created_at AS at,"
              " (m.run_id IS NULL OR r.is_current) AS current,"
              " m.run_id, m.role, m.content, v.mode, v.persona_id"
              " FROM messages m JOIN conversations v ON v.id=m.conversation_id"
              " LEFT JOIN analysis_runs r ON r.id=m.run_id WHERE m.id=%s AND m.business_id=%s"),
    "hipotesis": ("SELECT h.id, h.product_id, h.version_id, NULL::text AS origin, h.created_at AS at,"
                  " (NOT EXISTS (SELECT 1 FROM hypothesis_messages hm WHERE hm.hypothesis_id=h.id) OR EXISTS ("
                  "  SELECT 1 FROM hypothesis_messages hm JOIN messages m ON m.id=hm.message_id"
                  "  LEFT JOIN analysis_runs mr ON mr.id=m.run_id"
                  "  WHERE hm.hypothesis_id=h.id AND (m.run_id IS NULL OR mr.is_current))) AS current,"
                  " h.run_id, h.statement FROM hypotheses h WHERE h.id=%s AND h.business_id=%s"),
    "uji_nyata": ("SELECT t.id, t.product_id, t.version_id, t.origin, t.observed_on AS at,"
                  " t.content_hash = (SELECT pv.content_hash FROM product_versions pv WHERE pv.id=t.version_id) AS current,"
                  " NULL::uuid AS run_id, t.participants, t.interested, t.notes, t.recorded_at"
                  " FROM real_tests t WHERE t.id=%s AND t.business_id=%s"),
    "kriteria": ("SELECT c.id, c.product_id, c.version_id, NULL::text AS origin, c.recorded_at AS at,"
                 " c.id = (SELECT c2.id FROM owner_criteria c2 WHERE c2.version_id=c.version_id"
                 "         ORDER BY c2.recorded_at DESC, c2.id LIMIT 1) AS current,"
                 " NULL::uuid AS run_id, c.min_participants, c.min_interested_share, c.note"
                 " FROM owner_criteria c WHERE c.id=%s AND c.business_id=%s"),
    "hitungan": ("SELECT c.id, c.product_id, c.version_id, c.origin, c.created_at AS at,"
                 " ((c.run_id IS NULL OR r.is_current) AND c.id = (SELECT c2.id FROM calculations c2"
                 "  LEFT JOIN analysis_runs r2 ON r2.id=c2.run_id WHERE c2.version_id=c.version_id AND c2.kind=c.kind"
                 "  AND (c2.run_id IS NULL OR r2.is_current) ORDER BY c2.created_at DESC, c2.id LIMIT 1)) AS current,"
                 " c.run_id, c.kind, c.result FROM calculations c LEFT JOIN analysis_runs r ON r.id=c.run_id"
                 " WHERE c.id=%s AND c.business_id=%s"),
    # a review belongs to the product, not to one version; version_id is the version it was written about, if known
    "ulasan": ("SELECT x.id, x.product_id, x.version_id, x.origin, x.reviewed_on AS at, true AS current,"
               " NULL::uuid AS run_id, x.source, x.source_id, x.role, x.body, x.reason_not_buying, x.row_ref"
               " FROM customer_reviews x WHERE x.id=%s AND x.business_id=%s"),
    "skenario": ("SELECT s.id, s.product_id, s.version_id, NULL::text AS origin, s.created_at AS at,"
                 " NOT EXISTS (SELECT 1 FROM whatif_scenarios c WHERE c.parent_id=s.id) AS current, NULL::uuid AS run_id,"
                 " s.direction, s.inputs, s.result, s.active_price FROM whatif_scenarios s WHERE s.id=%s AND s.business_id=%s"),
    "prakiraan": ("SELECT f.id, f.product_id, NULL::uuid AS version_id, f.origin, f.created_at AS at,"
                  " f.id = (SELECT f2.id FROM sales_forecasts f2 WHERE f2.product_id=f.product_id AND f2.horizon=f.horizon"
                  "  AND f2.product_variant_id IS NOT DISTINCT FROM f.product_variant_id ORDER BY f2.created_at DESC, f2.id LIMIT 1) AS current,"
                  " NULL::uuid AS run_id, f.product_variant_id, f.cutoff, f.horizon, f.unit, f.method, f.series, f.eligible_days,"
                  " f.run_start, f.data_revision, (SELECT x.name FROM product_variants x WHERE x.id=f.product_variant_id) AS variant_name"
                  " FROM sales_forecasts f WHERE f.id=%s AND f.business_id=%s"),
    "rencana": ("SELECT q.id, q.product_id, q.version_id, q.origin, q.created_at AS at,"
                " q.id = (SELECT q2.id FROM ops_plans q2 WHERE q2.product_id=q.product_id AND q2.sector=q.sector"
                "  AND q2.product_variant_id IS NOT DISTINCT FROM q.product_variant_id ORDER BY q2.created_at DESC, q2.id LIMIT 1) AS current,"
                " NULL::uuid AS run_id, q.product_variant_id, q.sector, q.demand_source, q.inputs, q.result, q.missing, q.data_revision"
                " FROM ops_plans q WHERE q.id=%s AND q.business_id=%s"),
    "impor": ("SELECT i.id, i.product_id, NULL::uuid AS version_id, i.origin, i.created_at AS at, true AS current, NULL::uuid AS run_id,"
              " i.kind, i.source, i.file_name, i.file_hash, i.accepted, i.duplicate, i.rejected FROM data_imports i WHERE i.id=%s AND i.business_id=%s"),
    "stok": ("SELECT x.id, x.product_id, NULL::uuid AS version_id, x.origin, x.created_at AS at, true AS current, NULL::uuid AS run_id,"
             " x.quantity, x.unit, x.stockout, (x.measured_at AT TIME ZONE 'UTC')::date AS measured_on, x.import_id"
             " FROM stock_snapshots x WHERE x.id=%s AND x.business_id=%s"),
}


_CALC_LABEL = {"persona_ringkasan": "Ringkasan tanggapan persona", "banding_harga": "Perbandingan harga",
               "uji_nyata": "Ringkasan uji nyata", "tema": "Tema ulasan pelanggan"}


def _calc_text(kind: str, res: dict) -> tuple[str, str]:
    """A stored calculation as a plain Indonesian sentence for the owner (never JSON); the structured result stays in `raw`."""
    label = _CALC_LABEL.get(kind, "Hitungan")
    if kind == "persona_ringkasan":
        c = res["counts"]
        return label, (f"{res['dinilai']} dari {res['total']} persona dinilai: {c['Tertarik']} tertarik, {c['Ragu']} ragu, "
                       f"{c['Menolak']} menolak." + (f" {res['gagal']} gagal dinilai." if res.get("gagal") else ""))
    if kind == "banding_harga":
        rng = f" Rentang pembanding sepadan {res['rendah']} sampai {res['tinggi']} per satuan." if res.get("rendah") and res.get("tinggi") else ""
        return label, (f"Harga produk {res['harga_produk']} per {res['satuan']}; {res['jumlah_pembanding']} pembanding terverifikasi."
                       f"{rng} {res.get('catatan') or ''}").strip()
    if kind == "uji_nyata":
        k = res.get("kriteria")
        goal = f"Kriteria: minimal {k['min_peserta']} peserta dan {float(k['min_tertarik']) * 100:g}% tertarik. " if k else "Belum ada kriteria. "
        return label, goal + f"{len(res['uji'])} uji tercatat, {sum(1 for u in res['uji'] if u['memenuhi'])} memenuhi kriteria."
    bits = []   # other calculations: scalar values, one short list; no JSON
    for key, v in res.items():
        if isinstance(v, dict):
            bits.append(f"{key.replace('_', ' ')}: " + ", ".join(f"{a} {b}" for a, b in v.items() if not isinstance(b, (dict, list))))
        elif not isinstance(v, list) and v is not None:
            bits.append(f"{key.replace('_', ' ')}: {v}")
    return label, "; ".join(bits)


def _text(t: str, r: dict) -> tuple[str, str]:
    """(label, original text) exactly as stored."""
    if t == "pesaing":
        return "Penawaran pesaing", competitors.card_text(r)  # supported quotes only (F03-a); legacy rows unchanged
    if t == "reaksi":
        txt = " ".join(x for x in (f"{r['profile'].get('label', '')}: {r['attitude']}.", r["reason"], r["quote"],
                                   r["assumption"]) if x)
        return "Tanggapan persona", txt
    if t == "pesan":
        return ("Pesan wawancara" if r["mode"] == "persona" else "Pesan konsultasi"), r["content"]
    if t == "hipotesis":
        return "Hipotesis", r["statement"]
    if t == "uji_nyata":
        return "Uji pasar", (f"{r['interested']} dari {r['participants']} peserta tertarik." +
                            (f" Catatan: {r['notes']}" if r["notes"] else ""))
    if t == "kriteria":
        return "Kriteria pemilik", (f"Minimal {r['min_participants']} peserta dan "
                                    f"{float(r['min_interested_share']) * 100:g}% tertarik." +
                                    (f" {r['note']}" if r["note"] else ""))
    if t == "ulasan":
        txt = " ".join(x for x in (r["body"], f"Alasan batal membeli: {r['reason_not_buying']}" if r["reason_not_buying"] else "") if x)
        return f"Ulasan ({r['role']}, {r['source']})", txt
    if t == "skenario":
        x, a, b = r["result"], r["result"]["a"], r["result"]["b"]
        return "Skenario harga (What-If)", (
            f"Skenario {r['direction']} per {x['period']} ({x['unit']}): A harga {a['price']} x {a['units']} unit, pendapatan {a['revenue']}, "
            f"laba {a['profit'] or 'tidak dihitung'}; B harga {b['price']} x {b['units']} unit, pendapatan {b['revenue']}, "
            f"laba {b['profit'] or 'tidak dihitung'}; selisih laba B - A {x['profit_diff'] or 'tidak dihitung'}; status laba B "
            f"{x['b_status'] or 'tidak dihitung'}. Harga aktif saat disimpan {r['active_price']}.")
    if t == "prakiraan":
        vals = ", ".join(f"{d}: {v}" for d, v in r["series"])
        return "Prakiraan penjualan", (
            f"Prakiraan {r['horizon']} hari ({r['unit']}) untuk {r['variant_name'] or 'penjualan tanpa varian'}; data sampai {r['cutoff']}; "
            f"{r['eligible_days']} hari lengkap berurutan sejak {r['run_start']}; metode {r['method']}. {vals}")
    if t == "rencana":
        return f"Rencana {_SECTOR.get(r['sector'], r['sector'])}", (f"Rencana {r['sector']} (permintaan dari {r['demand_source']}): "
                                          + json.dumps({"permintaan": r["result"]["demand"], "tindakan": r["result"]["action"],
                                                        "belum_ada": r["missing"]}, ensure_ascii=False, sort_keys=True))
    if t == "impor":
        return f"Impor {r['kind']}", (f"Impor {r['kind']} ({r['source']}{', ' + r['file_name'] if r['file_name'] else ''}): {r['accepted']} diterima, "
                                      f"{r['duplicate']} duplikat, {r['rejected']} ditolak; hash {r['file_hash'][:12]}")
    if t == "stok":
        return "Pengukuran stok", f"Stok {r['quantity']:f} {r['unit']} pada {r['measured_on']}" + (" (stok habis)" if r["stockout"] else "")
    return _calc_text(r["kind"], r["result"])


_SECTOR = {"fnb": "produksi (F&B)", "retail": "pengadaan (ritel)", "saas": "kapasitas (SaaS)"}  # user-facing; the stored text keeps the raw key


def resolve(conn, business_id: str, ref_type: str, ref_id: str) -> dict | None:
    if ref_type not in OPEN_TYPES:
        return None
    try:
        ref_id = str(uuid.UUID(str(ref_id)))  # a malformed id never reaches SQL (it would abort the transaction)
    except ValueError:
        return None
    r = conn.execute(_Q[ref_type], (ref_id, business_id)).fetchone()
    if not r or not conn.execute("SELECT 1 FROM products WHERE id=%s AND deleted_at IS NULL", (r["product_id"],)).fetchone():
        return None  # a deleted product's evidence is kept but not readable
    if ref_type in ("prakiraan", "rencana") and r["current"]:   # a forecast or plan built on older data is no longer citable
        from . import opsdata as od
        vid = r["product_variant_id"] and str(r["product_variant_id"])
        rev = od.sales_revision(conn, r["product_id"], vid) if ref_type == "prakiraan" else od.plan_revision(conn, r["product_id"], vid)
        r = {**r, "current": r["data_revision"] == rev}
    label, text = _text(ref_type, r)
    origin = r["origin"]
    if ref_type == "skenario":
        origin = "Asumsi pemilik"
    if ref_type == "hipotesis":  # inherits the origin of the messages it came from
        os_ = {m["origin"] for m in conn.execute(
            "SELECT m.origin FROM hypothesis_messages hm JOIN messages m ON m.id=hm.message_id "
            "WHERE hm.hypothesis_id=%s", (ref_id,)) if m["origin"]}
        origin = " / ".join(sorted(os_)) or None
    if ref_type == "kriteria":
        origin = "Kriteria pemilik"
    return {"type": ref_type, "id": str(r["id"]), "label": label, "origin": origin,
            "business_id": business_id, "product_id": str(r["product_id"]), "version_id": r["version_id"] and str(r["version_id"]),
            "run_id": r["run_id"] and str(r["run_id"]), "date": r["at"], "current": bool(r["current"]),
            "text": text, "raw": r}


def public(ref: dict) -> dict:
    out = {k: v for k, v in ref.items() if k not in ("raw", "business_id")}
    if ref["type"] == "pesaing":
        out["url"] = ref["raw"]["url"]
        out["urls"] = ref["raw"]["urls"] or [ref["raw"]["url"]]
        out["claims"] = ref["raw"]["claims"] or []  # every claim with its Critic status; the text above has supported ones
    if ref["type"] in ("skenario", "rencana"):
        out["result"] = ref["raw"]["result"]
    if ref["type"] == "hitungan":
        out["result"] = ref["raw"]["result"]
        out["kind"] = ref["raw"]["kind"]
    if not ref["current"]:
        out["superseded"] = True
        out["note"] = "Rujukan ini sudah digantikan (run analisis, hitungan atau kriteria yang lebih baru); tidak dapat dipakai untuk klaim baru."
    return out


def ws(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def validate_refs(conn, business_id: str, product_id: str, version_id: str, refs: list[RefOut]) -> list[str]:
    """Problems (safe messages) for refs that are invented, foreign, of another version, or superseded."""
    problems = []
    for r in refs:
        got = resolve(conn, business_id, r.type, r.id)
        if not got:
            problems.append(f"rujukan {r.type} {r.id} tidak ada")
        elif got["product_id"] != str(product_id) or (r.type not in PRODUCT_SCOPED and got["version_id"] != str(version_id)):
            problems.append(f"rujukan {r.type} {r.id} milik produk/versi lain")
        elif not got["current"]:
            problems.append(f"rujukan {r.type} {r.id} sudah digantikan (run, hitungan atau kriteria lebih baru)")
        elif r.type == "reaksi" and got["raw"]["status"] != "ok":
            problems.append(f"rujukan reaksi {r.id} adalah tanggapan yang gagal")
    return list(dict.fromkeys(problems))
