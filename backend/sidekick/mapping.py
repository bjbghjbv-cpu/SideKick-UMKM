"""S2: read an arbitrary CSV, profile its columns, suggest what each column means and what the file is for.

Deterministic first: header synonyms, then (only when no use is clear) the model sees headers + at most 20 sample rows
+ the profile. Cells are DATA (never instructions) and the model's answer is validated: only existing columns and known
roles are kept. The owner always has the last word (dropdowns in the app); the backend then applies the confirmed
mapping to the whole file (`apply`). Nothing here writes to the database.
"""
import re

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import ingest

SAMPLE_ROWS = 20
PROFILE_ROWS = 500

USE_LABEL = {"transaksi": "Penjualan (tanggal dan unit terjual)", "stok": "Stok per tanggal", "ulasan": "Ulasan pelanggan",
             "dataset": "Dataset usaha: analisis harga, biaya, laba, margin"}
DELIMITER_NAME = {",": "koma", ";": "titik koma", "\t": "tab", "|": "garis tegak"}

ROLE_LABEL = {
    "tanggal": "Tanggal", "jumlah": "Jumlah terjual (unit)", "harga_satuan": "Harga satuan", "varian": "Varian",
    "satuan": "Satuan", "id_transaksi": "ID transaksi", "stok_habis": "Stok habis (ya/tidak)",
    "ulasan": "Isi ulasan", "sumber": "Sumber", "peran": "Peran (pelanggan/calon pembeli)", "alasan_batal": "Alasan batal beli",
    "id_ulasan": "ID ulasan", "versi": "Versi produk",
    "id": "ID baris", "bisnis": "Nama usaha/produk", "modal_min": "Modal minimum", "modal_max": "Modal maksimum",
    "biaya": "Biaya per unit", "harga": "Harga jual", "profit": "Laba per unit", "margin": "Margin",
    "estimasi_demand": "Estimasi permintaan (perkiraan)", "rating": "Rating", "target": "Segmen target",
}
ROLES = {
    "transaksi": ["tanggal", "jumlah", "harga_satuan", "varian", "satuan", "id_transaksi", "stok_habis"],
    "stok": ["tanggal", "jumlah", "varian", "satuan", "stok_habis"],
    "ulasan": ["tanggal", "ulasan", "sumber", "peran", "alasan_batal", "id_ulasan", "versi"],
    "dataset": ["bisnis", "target", "harga", "biaya", "profit", "margin", "modal_min", "modal_max", "estimasi_demand", "rating", "id"],
}
_REQUIRED = {"transaksi": ("tanggal", "jumlah"), "stok": ("tanggal", "jumlah"), "ulasan": ("tanggal", "ulasan"),
             "dataset": ("harga",)}


def _w(s: str) -> set[str]:
    return set(s.split())


# strong = the header says it; weak = plausible but it may mean something else (e.g. orders placed, not units sold)
STRONG = {
    "transaksi": {
        "tanggal": _w("tanggal tgl date tgl_transaksi tanggal_transaksi tanggal_penjualan tgl_jual tgl_penjualan waktu_transaksi order_date"),
        "jumlah": _w("jumlah qty quantity unit_terjual qty_terjual jumlah_terjual terjual units unit_sold banyak_terjual jml_terjual"),
        "harga_satuan": _w("harga_satuan harga price harga_jual unit_price harga_per_unit harga_rp harga_rupiah"),
        "varian": _w("varian variant paket"),
        "satuan": _w("satuan uom"),
        "id_transaksi": _w("id_transaksi order_id no_transaksi no_order id no_nota invoice"),
        "stok_habis": _w("stok_habis habis"),
    },
    "stok": {
        "tanggal": _w("tanggal tgl date tanggal_stok tgl_stok tanggal_cek"),
        "jumlah": _w("stok sisa_stok jumlah_stok stok_akhir persediaan stock qty_stok jumlah qty quantity"),
        "varian": _w("varian variant paket"), "satuan": _w("satuan uom"), "stok_habis": _w("stok_habis habis"),
    },
    "ulasan": {
        "tanggal": _w("tanggal tgl date tgl_ulasan tanggal_ulasan"),
        "ulasan": _w("ulasan teks review komentar isi isi_ulasan testimoni"),
        "sumber": _w("sumber source platform"), "peran": _w("peran role"),
        "alasan_batal": _w("alasan_batal alasan_tidak_beli alasan"), "id_ulasan": _w("id_ulasan review_id id"),
        "versi": _w("versi version"),
    },
    "dataset": {
        "id": _w("id no kode"),
        "bisnis": _w("bisnis usaha nama_usaha nama_bisnis business nama_produk produk"),
        "target": _w("target target_pasar segmen segmen_pasar"),
        "harga": _w("harga harga_jual price harga_satuan harga_rp harga_rupiah"),
        "biaya": _w("biaya hpp cost biaya_produksi biaya_per_unit modal_per_unit"),
        "profit": _w("profit laba keuntungan laba_per_unit"),
        "margin": _w("margin margin_laba profit_margin margin_persen"),
        "modal_min": _w("modal_min modal_minimum modal_awal_min"), "modal_max": _w("modal_max modal_maksimum modal_awal_max"),
        "estimasi_demand": _w("estimasi_demand estimasi_permintaan demand perkiraan_permintaan"),
        "rating": _w("rating skor"),
    },
}
WEAK = {"transaksi": {"jumlah": _w("jumlah_pesanan pesanan order_qty total_pesanan jml jumlah_order jumlah_transaksi total")}}
STOK_SPECIFIC = _w("stok sisa_stok jumlah_stok stok_akhir persediaan stock qty_stok")


def role_label(kind: str, role: str) -> str:
    return "Sisa stok (jumlah)" if (kind, role) == ("stok", "jumlah") else ROLE_LABEL[role]


def norm(key: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", key.lower()).strip("_")


def suggest(kind: str, keys: list[str]) -> dict:
    """{'mapping': {key: role}, 'ambiguous': [{'role', 'columns'}], 'missing': [role]} for one use. Deterministic."""
    mapping: dict[str, str] = {}
    ambiguous = []
    for role in ROLES[kind]:
        cands = [(k, "strong") for k in keys if norm(k) in STRONG[kind].get(role, ())]
        cands += [(k, "weak") for k in keys if norm(k) in WEAK.get(kind, {}).get(role, ()) and k not in {c for c, _ in cands}]
        cands = sorted(((k, s) for k, s in cands if k not in mapping), key=lambda c: keys.index(c[0]))
        if len(cands) == 1 and cands[0][1] == "strong":
            mapping[cands[0][0]] = role
        elif cands:
            ambiguous.append({"role": role, "columns": [k for k, _ in cands]})
    amb_roles = {a["role"] for a in ambiguous}
    missing = [r for r in _REQUIRED[kind] if r not in mapping.values() and r not in amb_roles]
    if kind == "ulasan" and "ulasan" in missing and "alasan_batal" in mapping.values():
        missing.remove("ulasan")  # a reason alone is valid input (same rule as ingest.parse_rows)
    return {"mapping": mapping, "ambiguous": ambiguous, "missing": missing}


def use_verdict(kind: str, s: dict) -> tuple[bool, str]:
    need_pick = [a["role"] for a in s["ambiguous"] if a["role"] in _REQUIRED[kind]]
    if s["missing"]:
        return False, "Kolom " + ", ".join(role_label(kind, r).lower() for r in s["missing"]) + " belum ditemukan."
    if need_pick:
        return False, "Pilih kolom untuk " + ", ".join(role_label(kind, r).lower() for r in need_pick) + "."
    if kind == "dataset" and not (set(s["mapping"].values()) & {"biaya", "profit", "margin"}):
        return False, "Dataset usaha butuh harga dan minimal satu dari biaya, laba, atau margin."
    return True, "Kolom wajib terbaca."


# ---- profile ----------------------------------------------------------------------------------
def _type_of(vals: list[str]) -> str:
    if not vals:
        return "kosong"
    from datetime import date
    nd = nn = 0
    for v in vals:
        try:
            ingest.parse_date(v, date.today(), future_ok=True)
            nd += 1
        except ValueError:
            pass
        try:
            ingest.parse_number(v)
            nn += 1
        except ValueError as e:
            nn += "ambigu" in str(e)
    if nd >= 0.6 * len(vals):
        return "tanggal"
    return "angka" if nn >= 0.6 * len(vals) else "teks"


def profile(table: list[tuple[int, dict]]) -> list[dict]:
    head = table[0][1]
    recs = [r for _, r in table[1:PROFILE_ROWS + 1] if "__error__" not in r]
    out = []
    for key, name in zip(head["__header__"], head["__names__"]):
        vals = [str(r[key]).strip() for r in recs if r.get(key) is not None and str(r[key]).strip() != ""]
        out.append({"key": key, "name": name, "type": _type_of(vals), "filled": len(vals), "distinct": len(set(vals)),
                    "samples": list(dict.fromkeys(vals))[:3]})
    return out


def sample_rows(table: list[tuple[int, dict]], n: int = SAMPLE_ROWS) -> list[dict]:
    return [{k: (None if v is None else str(v)[:80]) for k, v in r.items()} for _, r in table[1:n + 1] if "__error__" not in r]


# ---- the model (optional) ------------------------------------------------------------------------
class ColumnsInput(BaseModel):
    headers: list[str]
    sample_rows: list[dict]
    profile: list[dict]
    roles: dict[str, list[str]]


class _Col(BaseModel):
    model_config = ConfigDict(extra="forbid")
    column: str
    role: str


class ColumnsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    use: str | None = None
    columns: list[_Col] = Field(default_factory=list, max_length=100)


def validate_ai(data, keys: list[str]) -> tuple[str, dict[str, str]] | None:
    """(use, {key: role}) with only existing columns and roles of that use, or None. Anything else is dropped."""
    from .roles import parse_json
    try:
        out = ColumnsOut.model_validate(parse_json(data) if isinstance(data, str) else data)
    except (ValidationError, Exception):
        return None
    if out.use not in ROLES:
        return None
    ok, seen = {}, set()
    for c in out.columns:
        if c.column in keys and c.role in ROLES[out.use] and c.column not in ok and c.role not in seen:
            ok[c.column] = c.role
            seen.add(c.role)
    return (out.use, ok) if ok else None


# ---- apply to the whole file -----------------------------------------------------------------
class MappingError(ValueError):
    pass


def check(kind: str, mapping: dict, keys: list[str]) -> dict[str, str]:
    if not isinstance(mapping, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in mapping.items()):
        raise MappingError("Pemetaan kolom tidak valid.")
    mapping = {k: v for k, v in mapping.items() if v}  # "" = tidak dipakai
    for k, r in mapping.items():
        if k not in keys:
            raise MappingError(f"Kolom '{k[:40]}' tidak ada di berkas.")
        if r not in ROLES[kind]:
            raise MappingError(f"Peran '{r[:40]}' tidak dikenal untuk jenis data ini.")
    roles = list(mapping.values())
    if len(set(roles)) != len(roles):
        raise MappingError("Dua kolom dipetakan ke peran yang sama. Pilih satu kolom per peran.")
    return mapping


def apply(kind: str, table: list[tuple[int, dict]], mapping: dict[str, str]) -> list[tuple[int, dict]]:
    """Rename mapped columns to the canonical key `ingest.parse_rows` reads; other columns lose their meaning
    (prefixed) except personal-data columns, which stay so reviews are still masked."""
    canon = {r: ingest.ALIASES[kind][r][0] if kind in ingest.ALIASES and r in ingest.ALIASES[kind] else r for r in ROLES[kind]}
    head = table[0][1]

    def new(k: str) -> str:
        return canon[mapping[k]] if k in mapping else (k if k in ingest.PII_COLUMNS else "x_" + k)
    nh = {**head, "__header__": [new(k) for k in head["__header__"]]}
    out = [(0, nh)]
    for no, rec in table[1:]:
        out.append((no, rec if "__error__" in rec else {new(k): v for k, v in rec.items()}))
    return out


def raw_values(table: list[tuple[int, dict]], mapping: dict[str, str]) -> dict[int, dict]:
    """Original text of the mapped, non-personal columns per row number (stored at confirm)."""
    return {no: {role: ("" if rec.get(k) is None else str(rec[k])[:200]) for k, role in mapping.items() if k not in ingest.PII_COLUMNS}
            for no, rec in table[1:] if "__error__" not in rec}
