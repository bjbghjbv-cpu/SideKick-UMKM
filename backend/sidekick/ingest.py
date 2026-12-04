"""F08/F09 import: parse untrusted CSV/Excel/manual rows, validate per row, mask personal data, dedupe.

Rows are never trusted: size, row and cell limits, formulas are refused (Excel) or neutralised (text that would
start a formula when opened in a spreadsheet), unknown columns are ignored, name/contact columns are never read
into a stored value. Row numbers in messages are the file's own: the header is row 1, the first record row 2.

Preview writes nothing. Confirm (under a per-product lock) stores the accepted rows, and counts accepted /
duplicate / rejected. The same file twice, or overlapping files, leave the unique rows unchanged because the
dedupe key is deterministic (see `tx_key`).
"""
import csv
import hashlib
import hmac
import io
import os
import re
import uuid
import warnings
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

MAX_BYTES = 2_000_000
MAX_ROWS = 5000
MAX_UNZIPPED = 30_000_000   # a spreadsheet that expands past this is refused (zip bomb)
MAX_CELL = 2000
SHOW_ROWS = 300             # rows echoed in a preview; every rejected row is always listed


class IngestError(ValueError):
    """The whole file cannot be read (size, format, missing columns)."""


@dataclass
class Parsed:
    no: int
    status: str = "diterima"          # diterima | duplikat | ditolak
    reason: str | None = None
    rec: dict = field(default_factory=dict)
    key: str | None = None            # dedupe key (transaksi) / source ids (ulasan)


# ---- cells ------------------------------------------------------------------------------------
_MONTHS = {"januari": 1, "februari": 2, "maret": 3, "april": 4, "mei": 5, "juni": 6, "juli": 7, "agustus": 8,
           "september": 9, "oktober": 10, "november": 11, "desember": 12, "jan": 1, "feb": 2, "mar": 3, "apr": 4,
           "jun": 6, "jul": 7, "agu": 8, "agt": 8, "sep": 9, "okt": 10, "nov": 11, "des": 12}


def parse_date(v, today: date, future_ok: bool = False) -> date:
    if isinstance(v, datetime):
        d = v.date()
    elif isinstance(v, date):
        d = v
    else:
        s = str(v).strip()
        d = None
        s = re.sub(r"^(\d{4}-\d{1,2}-\d{1,2})[T ]\d{1,2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$", r"\1", s)  # time of day is dropped
        for pat, order in ((r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$", "ymd"), (r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})$", "dmy")):
            m = re.match(pat, s)
            if m:
                a, b, c = (int(x) for x in m.groups())
                y, mo, dd = (a, b, c) if order == "ymd" else (c, b, a)
                try:
                    d = date(y, mo, dd)
                except ValueError:
                    raise ValueError(f"Tanggal '{s}' tidak ada di kalender") from None
        if d is None:
            m = re.match(r"^(\d{1,2})[\s\-/]+([A-Za-z]+)\.?[\s\-/,]+(\d{4})$", s)
            if m and m[2].lower() in _MONTHS:
                try:
                    d = date(int(m[3]), _MONTHS[m[2].lower()], int(m[1]))
                except ValueError:
                    raise ValueError(f"Tanggal '{s}' tidak ada di kalender") from None
        if d is None:
            raise ValueError(f"Format tanggal '{s[:30]}' tidak dikenal (pakai TTTT-BB-HH, contoh 2026-11-28, atau HH/BB/TTTT)")
    if d > today and not future_ok:
        raise ValueError(f"Tanggal {d.isoformat()} di masa depan")
    if d.year < 2000:
        raise ValueError(f"Tanggal {d.isoformat()} terlalu lama")
    return d


def parse_number(v) -> Decimal:
    """'1.234,5' (Indonesia), '1,234.5', '1234.5', '12,5', '1.234' (thousands) -> Decimal. Raises ValueError."""
    if isinstance(v, bool):
        raise ValueError("Angka tidak valid")
    if isinstance(v, (int, float, Decimal)):
        return Decimal(str(v))
    s = re.sub(r"(?i)^\s*rp\.?\s*", "", str(v)).strip()
    if not re.fullmatch(r"[+-]?[\d.,]+", s):
        raise ValueError(f"'{str(v)[:20]}' bukan angka")
    if "," in s and "." in s:
        dec = "," if s.rfind(",") > s.rfind(".") else "."
        s = s.replace("." if dec == "," else ",", "").replace(dec, ".")
    elif "," in s:
        if s.count(",") > 1:
            s = s.replace(",", "")           # 1,234,567
        elif re.fullmatch(r"[+-]?[1-9]\d{0,2},\d{3}", s):
            raise ValueError(f"'{str(v)[:20]}' ambigu: ribuan atau desimal? Tulis {s.replace(',', '')} untuk ribuan "
                             f"atau {s.split(',')[0]},0 untuk desimal")  # never guess an amount
        else:
            s = s.replace(",", ".")          # decimal comma: 12,5 / 0,125
    elif s.count(".") > 1 or re.fullmatch(r"[+-]?[1-9]\d{0,2}\.\d{3}", s):  # a leading 0 is a decimal: 0.125
        s = s.replace(".", "")               # thousands dots: 1.234 / 1.234.567
    try:
        return Decimal(s)
    except InvalidOperation:
        raise ValueError(f"'{str(v)[:20]}' bukan angka") from None


def parse_bool(v) -> bool:
    return str(v).strip().lower() in ("1", "ya", "y", "true", "benar", "x")


def _ID_KEY() -> bytes:
    # shortcut: without SIDEKICK_ID_HASH_KEY the key is a fixed constant (still not reversible for emails, weak for
    # phone numbers); set the variable on any server that stores real reviews
    return os.environ.get("SIDEKICK_ID_HASH_KEY", "sidekick-id-v1").encode()


def neutralise(s: str) -> str:
    """Text that a spreadsheet would run as a formula is stored with a leading apostrophe."""
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


# ---- masking ----------------------------------------------------------------------------------
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_URL = re.compile(r"(?i)\b(?:https?://|www\.)\S+|\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|co\.id|id|net|org|me|ly|io|link|shop)\b(?:/\S*)?")
_HANDLE = re.compile(r"(?<![\w@])@[A-Za-z0-9_.]{2,30}")
_PHONE = re.compile(r"(?<![\w])\+?\d(?:[\s.\-()]?\d){8,14}(?![\w])")


def mask(text: str, names: list[str] = ()) -> str:
    """Remove emails, URLs, handles, phone numbers and any value of a name column from stored quotes."""
    t = _EMAIL.sub("[email]", text)
    t = _URL.sub("[tautan]", t)
    t = _HANDLE.sub("[akun]", t)
    t = _PHONE.sub("[telepon]", t)
    for n in names:
        for tok in {x for x in re.split(r"\s+", n.strip()) if len(x) >= 3}:
            t = re.sub(rf"(?i)(?<!\w){re.escape(tok)}(?!\w)", "[nama]", t)
    return t


# ---- reading files ----------------------------------------------------------------------------
def _hdr(h) -> str:
    return re.sub(r"[\s\-]+", "_", str(h or "").strip().lower())


def read_table(data: bytes, fmt: str) -> list[tuple[int, dict]]:
    """[(row_no, {header: raw value})] for non-empty records; the header is row 1."""
    if len(data) > MAX_BYTES:
        raise IngestError(f"Berkas terlalu besar (maksimal {MAX_BYTES // 1_000_000} MB).")
    if not data:
        raise IngestError("Berkas kosong.")
    recs: list[tuple[int, list]] = []
    delim = None
    if fmt == "xlsx":
        recs = _read_xlsx(data)
    elif fmt == "csv":
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise IngestError("Berkas CSV harus berkode UTF-8.") from None
        delim = _delimiter(text)
        for i, row in enumerate(csv.reader(io.StringIO(text), delimiter=delim), start=1):
            if i > MAX_ROWS + 1:
                raise IngestError(f"Terlalu banyak baris (maksimal {MAX_ROWS}).")
            recs.append((i, row))
    else:
        raise IngestError("Format harus csv atau xlsx.")
    if not recs:
        raise IngestError("Berkas tidak berisi baris.")
    header = [_hdr(h) for h in recs[0][1]]
    names = [str(h or "").strip() for h in recs[0][1]]
    if not any(names):
        raise IngestError("Berkas tidak berisi baris judul kolom. Baris pertama harus memuat nama kolom.")
    out = []
    for no, row in recs[1:]:
        if not any(str(c).strip() for c in row if c is not None):
            continue
        if any(isinstance(c, str) and len(c) > MAX_CELL for c in row):
            out.append((no, {"__error__": f"Sel lebih dari {MAX_CELL} karakter"}))
            continue
        out.append((no, {h: (row[i] if i < len(row) else None) for i, h in enumerate(header) if h}))
    keep = [i for i, h in enumerate(header) if h]
    return [(0, {"__header__": [header[i] for i in keep], "__names__": [names[i] for i in keep],
                 "__delim__": delim if fmt == "csv" else None})] + out


def _delimiter(text: str) -> str:
    """The separator that splits the header line into the most columns (quotes respected); comma on a tie."""
    first = text.lstrip("\r\n").split("\n", 1)[0] if text.strip() else ""
    return max(",;\t|", key=lambda d: (len(next(csv.reader([first], delimiter=d), [])), d == ","))


def _read_xlsx(data: bytes) -> list[tuple[int, list]]:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        if sum(i.file_size for i in zf.infolist()) > MAX_UNZIPPED:
            raise IngestError("Isi berkas Excel terlalu besar setelah dibuka.")
        from openpyxl import load_workbook
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            wb = load_workbook(io.BytesIO(data), read_only=True, data_only=False)
            ws = wb.worksheets[0]
            rows = []
            for i, r in enumerate(ws.iter_rows(), start=1):
                if i > MAX_ROWS + 1:
                    raise IngestError(f"Terlalu banyak baris (maksimal {MAX_ROWS}).")
                cells = []
                for c in r:
                    if getattr(c, "data_type", "") == "f":
                        cells.append(("__formula__", c.value))
                    else:
                        cells.append(c.value)
                rows.append((i, cells))
            wb.close()
            return rows
    except IngestError:
        raise
    except Exception:
        raise IngestError("Berkas Excel tidak dapat dibaca. Simpan sebagai .xlsx biasa atau pakai CSV.") from None


# ---- per kind -------------------------------------------------------------------------------
ALIASES = {
    "stok": {"tanggal": ("tanggal", "date", "tgl", "waktu_ukur"), "jumlah": ("jumlah", "stok", "qty", "quantity"),
             "varian": ("varian", "variant", "paket"), "satuan": ("satuan", "unit"), "stok_habis": ("stok_habis", "habis")},
    "pasokan": {"tanggal": ("tanggal_tiba", "tanggal", "date", "tiba"), "jumlah": ("jumlah", "qty", "quantity"),
                "varian": ("varian", "variant", "paket"), "satuan": ("satuan", "unit"),
                "nol_terkonfirmasi": ("nol_terkonfirmasi", "nol_sah")},
    "pemakaian": {"tanggal": ("tanggal", "date", "tgl"), "puncak": ("pemakaian_puncak", "puncak", "peak_usage"),
                  "kapasitas": ("kapasitas", "capacity"), "varian": ("varian", "variant", "paket"),
                  "satuan": ("satuan", "satuan_pemakaian", "unit"), "satuan_kapasitas": ("satuan_kapasitas",)},
    "transaksi": {"id_transaksi": ("id_transaksi", "id", "order_id", "no_transaksi"),
                  "tanggal": ("tanggal", "date", "tgl"), "jumlah": ("jumlah", "qty", "unit_terjual", "terjual", "units"),
                  "varian": ("varian", "variant", "paket"), "satuan": ("satuan", "unit"),
                  "harga_satuan": ("harga_satuan", "harga", "price"),
                  "stok_habis": ("stok_habis", "habis"), "nol_terkonfirmasi": ("nol_terkonfirmasi", "nol_sah"),
                  "ganti": ("ganti_hari", "ganti")},
    "ulasan": {"id_ulasan": ("id_ulasan", "id", "review_id"), "sumber": ("sumber", "source"),
               "tanggal": ("tanggal", "date", "tgl"), "peran": ("peran", "role"),
               "ulasan": ("ulasan", "teks", "review", "komentar", "isi"),
               "alasan_batal": ("alasan_batal", "alasan_tidak_beli", "alasan"), "versi": ("versi", "version")},
}
REQUIRED = {"transaksi": ("tanggal", "jumlah"), "ulasan": ("tanggal", "ulasan"), "stok": ("tanggal", "jumlah"),
            "pasokan": ("tanggal", "jumlah"), "pemakaian": ("tanggal", "satuan")}
PII_COLUMNS = ("nama", "name", "nama_pelanggan", "pelanggan", "customer", "email", "telepon", "hp", "no_hp",
               "whatsapp", "wa", "username", "akun", "alamat")
ROLES = {"pelanggan": "pelanggan", "customer": "pelanggan", "calon pembeli": "calon pembeli",
         "calon_pembeli": "calon pembeli", "prospek": "calon pembeli"}


def _norm_unit(s: str) -> str:
    return re.sub(r"^per\s+", "", re.sub(r"\s+", " ", str(s).strip().lower()))


def _pick(kind: str, rec: dict, name: str):
    for a in ALIASES[kind][name]:
        if a in rec and rec[a] is not None and str(rec[a]).strip() != "":
            return rec[a]
    return None


def tx_key(day: date, variant: str, units: Decimal, price, occ: int) -> str:
    h = hashlib.sha256(f"{day}|{variant}|{units.normalize()}|{'' if price is None else price.normalize()}".encode()).hexdigest()[:32]
    return f"{h}#{occ}"


@dataclass
class Ctx:
    today: date
    unit: str                      # the product's unit, e.g. "per buah"
    variants: dict[str, str]       # key (lower, collapsed) -> product_variant_id
    variant_units: set[str]
    versions: dict[int, str]       # version_no -> version_id
    file_hash: str


def vkey(name: str) -> str:
    return re.sub(r"\s+", " ", name.strip()).lower()


def parse_rows(kind: str, table: list[tuple[int, dict]], ctx: Ctx) -> list[Parsed]:
    head = table[0][1]["__header__"]
    have = set(head)
    for need in REQUIRED[kind]:
        alts = ("ulasan", "alasan_batal") if (kind, need) == ("ulasan", "ulasan") else (need,)  # a reason alone is a valid input
        if not any(a in have for n in alts for a in ALIASES[kind][n]):
            raise IngestError(f"Kolom '{need}' tidak ada. Kolom yang terbaca: {', '.join(head) or '(tidak ada)'}. "
                              f"Kolom wajib: {', '.join(REQUIRED[kind])}.")
    out: list[Parsed] = []
    seen_ext: set[str] = set()
    occ: dict[str, int] = {}
    pii_cols = [c for c in head if c in PII_COLUMNS]
    for no, rec in table[1:]:
        p = Parsed(no)
        out.append(p)
        if "__error__" in rec:
            p.status, p.reason = "ditolak", rec["__error__"]
            continue
        try:
            if any(isinstance(v, tuple) and v and v[0] == "__formula__" for v in rec.values()):
                raise ValueError("Sel berisi rumus; simpan nilainya saja")
            {"transaksi": _tx, "ulasan": _review, "stok": _stock, "pasokan": _supply,
             "pemakaian": _usage}[kind](p, rec, ctx, occ, seen_ext, pii_cols)
        except ValueError as e:
            p.status, p.reason = "ditolak", str(e)
    if len(out) > MAX_ROWS:
        raise IngestError(f"Terlalu banyak baris (maksimal {MAX_ROWS}).")
    return out


def _tx(p: Parsed, rec: dict, ctx: Ctx, occ: dict, seen_ext: set, pii) -> None:
    raw = {n: _pick("transaksi", rec, n) for n in ALIASES["transaksi"]}
    day = parse_date(raw["tanggal"], ctx.today) if raw["tanggal"] is not None else _fail("Tanggal kosong")
    if raw["jumlah"] is None:
        _fail("Jumlah kosong")
    units = parse_number(raw["jumlah"])
    if units < 0:
        _fail("Jumlah tidak boleh negatif")
    if units > Decimal("1000000000"):
        _fail("Jumlah terlalu besar")
    price = parse_number(raw["harga_satuan"]) if raw["harga_satuan"] is not None else None
    if price is not None and (price < 0 or price > Decimal("1000000000000")):
        _fail("Harga satuan tidak valid")
    zero_ok = parse_bool(raw["nol_terkonfirmasi"] or "")
    stockout = parse_bool(raw["stok_habis"] or "")
    if units == 0 and not zero_ok and not stockout:
        _fail("Jumlah 0 baru dihitung sebagai penjualan nol bila ditandai nol_terkonfirmasi (kalau tidak, hari itu dianggap hilang)")
    if raw["satuan"] is not None:
        u = _norm_unit(raw["satuan"])
        if u != _norm_unit(ctx.unit) and u not in ctx.variant_units:
            _fail(f"Satuan '{str(raw['satuan'])[:30]}' tidak sama dengan satuan produk '{ctx.unit}'")
    vid, vk = None, ""
    if raw["varian"] is not None:
        vk = vkey(str(raw["varian"]))
        vid = ctx.variants.get(vk)
        if vid is None:
            _fail(f"Varian '{str(raw['varian'])[:40]}' tidak dikenal pada produk ini")
    replaces = parse_bool(raw["ganti"] or "")   # correction: this row becomes the value of its day
    ext = str(raw["id_transaksi"]).strip()[:100] if raw["id_transaksi"] is not None else None
    if ext:
        if ext in seen_ext:
            p.status, p.reason = "duplikat", f"ID transaksi '{ext}' muncul lagi dalam berkas ini"
        seen_ext.add(ext)
    if ext and not replaces:   # a correction is keyed by its value, not its id: the same id may carry a new number
        key = f"ext:{ext}"
    else:
        base = tx_key(day, vk, units, price, 0).split("#")[0]
        n = occ.get(base, 0)
        occ[base] = n + 1
        key = f"{base}#{n}"
    p.key = f"rep:{key}" if replaces else key   # mark_existing turns this into rep:...~n (a correction may repeat an old number)
    p.rec = {"sold_on": day, "units": units, "unit": ctx.unit, "unit_price": price, "variant_id": vid,
             "external_id": ext, "stockout": stockout, "zero_confirmed": units == 0 and zero_ok, "replaces": replaces}


def _fail(msg: str):
    raise ValueError(msg)


def _unit_and_variant(kind: str, raw: dict, ctx: Ctx) -> tuple[str, str, str | None]:
    unit = ctx.unit
    if raw.get("satuan") is not None:
        u = _norm_unit(raw["satuan"])
        if u != _norm_unit(ctx.unit) and u not in ctx.variant_units:
            _fail(f"Satuan '{str(raw['satuan'])[:30]}' tidak sama dengan satuan produk '{ctx.unit}'")
    vid, vk = None, ""
    if raw.get("varian") is not None:
        vk = vkey(str(raw["varian"]))
        vid = ctx.variants.get(vk)
        if vid is None:
            _fail(f"Varian '{str(raw['varian'])[:40]}' tidak dikenal pada produk ini")
    return unit, vk, vid


def _once(p: Parsed, seen: set, key: str, what: str) -> None:
    """Identical rows inside one file are one fact, not two (unlike two identical sales)."""
    if key in seen:
        p.status, p.reason = "duplikat", f"{what} yang sama muncul lagi dalam berkas ini"
    seen.add(key)
    p.key = key


def _hash(*parts) -> str:
    return hashlib.sha256("|".join(str(x) for x in parts).encode()).hexdigest()[:32]


def _stock(p: Parsed, rec: dict, ctx: Ctx, occ: dict, seen: set, pii) -> None:
    raw = {n: _pick("stok", rec, n) for n in ALIASES["stok"]}
    day = parse_date(raw["tanggal"], ctx.today) if raw["tanggal"] is not None else _fail("Tanggal kosong")
    if raw["jumlah"] is None:
        _fail("Jumlah stok kosong (kosong = belum diukur; tulis 0 bila stok memang habis)")
    qty = parse_number(raw["jumlah"])
    if qty < 0 or qty > Decimal("1000000000"):
        _fail("Jumlah stok tidak valid")
    unit, vk, vid = _unit_and_variant("stok", raw, ctx)
    out = parse_bool(raw["stok_habis"] or "")
    # a correction (same day, other quantity or flag) is a different key, so it appends
    _once(p, seen, f"stok:{_hash(day, vk, _plain(qty), out)}", "Pengukuran stok")
    p.rec = {"measured_on": day, "quantity": qty, "unit": unit, "variant_id": vid, "stockout": out}


def _supply(p: Parsed, rec: dict, ctx: Ctx, occ: dict, seen: set, pii) -> None:
    raw = {n: _pick("pasokan", rec, n) for n in ALIASES["pasokan"]}
    day = parse_date(raw["tanggal"], ctx.today, future_ok=True) if raw["tanggal"] is not None else _fail("Tanggal tiba kosong")
    if raw["jumlah"] is None:
        _fail("Jumlah pasokan kosong")
    qty = parse_number(raw["jumlah"])
    if qty < 0 or qty > Decimal("1000000000"):
        _fail("Jumlah pasokan tidak valid")
    zero_ok = parse_bool(raw["nol_terkonfirmasi"] or "")
    if qty == 0 and not zero_ok:
        _fail("Pasokan 0 baru berarti 'tidak ada yang datang' bila ditandai nol_terkonfirmasi (kalau tidak, dianggap belum diketahui)")
    unit, vk, vid = _unit_and_variant("pasokan", raw, ctx)
    _once(p, seen, f"pasokan:{_hash(day, vk, _plain(qty))}", "Pasokan")
    p.rec = {"arrives_on": day, "quantity": qty, "unit": unit, "variant_id": vid, "zero_confirmed": qty == 0}


def _usage(p: Parsed, rec: dict, ctx: Ctx, occ: dict, seen: set, pii) -> None:
    raw = {n: _pick("pemakaian", rec, n) for n in ALIASES["pemakaian"]}
    day = parse_date(raw["tanggal"], ctx.today) if raw["tanggal"] is not None else _fail("Tanggal kosong")
    peak = parse_number(raw["puncak"]) if raw["puncak"] is not None else None
    cap = parse_number(raw["kapasitas"]) if raw["kapasitas"] is not None else None
    if peak is None and cap is None:
        _fail("Isi pemakaian puncak atau kapasitas (keduanya kosong)")
    if any(x is not None and x < 0 for x in (peak, cap)):
        _fail("Pemakaian dan kapasitas tidak boleh negatif")
    if raw["satuan"] is None:
        _fail("Satuan pemakaian kosong (misalnya transaksi/menit)")
    uu = re.sub(r"\s+", " ", str(raw["satuan"]).strip())[:40]
    cu = re.sub(r"\s+", " ", str(raw["satuan_kapasitas"] or raw["satuan"]).strip())[:40]
    vid = None
    if raw["varian"] is not None:
        vid = ctx.variants.get(vkey(str(raw["varian"])))
        if vid is None:
            _fail(f"Varian '{str(raw['varian'])[:40]}' tidak dikenal pada produk ini")
    _once(p, seen, f"pemakaian:{_hash(day, vid, peak and _plain(peak), cap and _plain(cap), uu, cu)}", "Metrik pemakaian")
    p.rec = {"measured_on": day, "peak_usage": peak, "capacity": cap, "usage_unit": uu, "capacity_unit": cu, "variant_id": vid}


def _review(p: Parsed, rec: dict, ctx: Ctx, occ: dict, seen_ext: set, pii) -> None:
    raw = {n: _pick("ulasan", rec, n) for n in ALIASES["ulasan"]}
    day = parse_date(raw["tanggal"], ctx.today) if raw["tanggal"] is not None else _fail("Tanggal kosong")
    names = [str(rec[c]) for c in pii if rec.get(c) not in (None, "")]
    body = mask(str(raw["ulasan"] or "").strip(), names)
    reason = mask(str(raw["alasan_batal"] or "").strip(), names)
    if not body and not reason:
        _fail("Ulasan dan alasan batal sama-sama kosong")
    if len(body) > 2000 or len(reason) > 500:
        _fail("Teks terlalu panjang (ulasan maksimal 2000, alasan batal 500 karakter)")
    role = ROLES.get(str(raw["peran"] or "pelanggan").strip().lower())
    if role is None:
        _fail(f"Peran '{str(raw['peran'])[:30]}' tidak dikenal (pelanggan atau calon pembeli)")
    if raw["alasan_batal"] is not None and role == "pelanggan" and raw["peran"] is None:
        role = "calon pembeli"           # a reason for not buying can only come from someone who did not buy
    ver = None
    if raw["versi"] is not None:
        try:
            ver = int(parse_number(raw["versi"]))
        except ValueError:
            _fail("Versi harus bilangan bulat")
        if ver not in ctx.versions:
            _fail(f"Versi {ver} tidak ada pada produk ini")
    source = neutralise(str(raw["sumber"] or "impor").strip())[:60] or "impor"
    sid = str(raw["id_ulasan"]).strip()[:200] if raw["id_ulasan"] is not None else None
    if sid and mask(sid) != sid:   # the id itself holds an email, phone, handle or link: keep only a keyed hash
        sid = "h:" + hmac.new(_ID_KEY(), sid.lower().encode(), "sha256").hexdigest()[:40]
    if sid:
        k = (source, sid)
        if k in seen_ext:
            p.status, p.reason = "duplikat", f"ID ulasan '{sid}' dari sumber '{source}' muncul lagi dalam berkas ini"
        seen_ext.add(k)
    p.key = f"{source}\x00{sid}" if sid else f"{ctx.file_hash[:16]}#{p.no}"
    p.rec = {"source": source, "source_id": sid, "import_ref": None if sid else f"{ctx.file_hash[:16]}#{p.no}",
             "role": role, "reviewed_on": day, "body": neutralise(body), "reason": neutralise(reason) if reason else None,
             "version_no": ver}


# ---- preview / confirm ----------------------------------------------------------------------
def file_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


KEYED = {"transaksi": "transactions", "stok": "stock_snapshots", "pasokan": "confirmed_supply", "pemakaian": "usage_metrics"}


def mark_existing(conn, product_id: str, kind: str, rows: list[Parsed]) -> None:
    """Rows whose unique key is already stored become 'duplikat' (never written twice)."""
    live = [r for r in rows if r.status == "diterima"]
    if not live:
        return
    if kind == "transaksi":
        _mark_corrections(conn, product_id, live)
        live = [r for r in live if r.status == "diterima" and not r.key.startswith("rep:")]
    if kind in KEYED:
        have = {x["dedupe_key"] for x in conn.execute(
            f"SELECT dedupe_key FROM {KEYED[kind]} WHERE product_id=%s AND dedupe_key = ANY(%s)",
            (product_id, [r.key for r in live]))}
        for r in live:
            if r.key in have:
                r.status, r.reason = "duplikat", "Data ini sudah tersimpan"
    else:
        sids = [(r.rec["source"], r.rec["source_id"]) for r in live if r.rec["source_id"]]
        refs = [r.rec["import_ref"] for r in live if r.rec["import_ref"]]
        have_s = {(x["source"], x["source_id"]) for x in conn.execute(
            "SELECT source, source_id FROM customer_reviews WHERE product_id=%s AND source_id IS NOT NULL "
            "AND (source, source_id) IN (SELECT * FROM unnest(%s::text[], %s::text[]))",
            (product_id, [s for s, _ in sids], [i for _, i in sids]))} if sids else set()
        have_r = {x["import_ref"] for x in conn.execute(
            "SELECT import_ref FROM customer_reviews WHERE product_id=%s AND import_ref = ANY(%s)",
            (product_id, refs))} if refs else set()
        for r in live:
            if (r.rec["source"], r.rec["source_id"]) in have_s or r.rec["import_ref"] in have_r:
                r.status, r.reason = "duplikat", "Ulasan ini sudah tersimpan (sumber dan ID sama)"


def _mark_corrections(conn, product_id: str, live: list[Parsed]) -> None:
    """A correction repeating an older number is still new; only the correction already in force is a duplicate.
    Key = rep:<base>~<n>, n = how many stored corrections share the base. Callers hold the product lock when writing."""
    reps = [r for r in live if r.key.startswith("rep:")]
    if not reps:
        return
    stored = conn.execute("SELECT dedupe_key, sold_on, product_variant_id::text AS v, created_at FROM transactions "
                          "WHERE product_id=%s AND replaces_day AND sold_on = ANY(%s)",
                          (product_id, list({r.rec["sold_on"] for r in reps}))).fetchall()
    for r in reps:
        base = r.key
        mine = [x for x in stored if x["sold_on"] == r.rec["sold_on"] and x["v"] == r.rec["variant_id"]]
        newest = max((x["created_at"] for x in mine), default=None)
        if any(x["created_at"] == newest and x["dedupe_key"].rsplit("~", 1)[0] == base for x in mine):
            r.status, r.reason = "duplikat", "Koreksi ini sudah berlaku untuk hari tersebut"
        else:
            r.key = f"{base}~{sum(x['dedupe_key'].split('~')[0] == base for x in stored)}"


def _plain(d: Decimal) -> str:
    return format(d.normalize(), "f") if d else "0"


def interpreted(r: Parsed) -> dict:
    """What the owner's cells were read as (shown in the preview so a wrong reading is seen before confirming)."""
    x = r.rec
    if "quantity" in x:
        return {"tanggal": str(x.get("measured_on") or x.get("arrives_on")), "jumlah": _plain(x["quantity"]), "satuan": x["unit"]}
    if "usage_unit" in x:
        return {"tanggal": str(x["measured_on"]), "pemakaian_puncak": x["peak_usage"] is not None and _plain(x["peak_usage"]),
                "kapasitas": x["capacity"] is not None and _plain(x["capacity"]), "satuan": x["usage_unit"]}
    if "units" in x:
        return {"tanggal": str(x["sold_on"]), "jumlah": _plain(x["units"]),
                "harga_satuan": None if x["unit_price"] is None else _plain(x["unit_price"]), "satuan": x["unit"],
                "varian": x["variant_id"] and "varian tercatat"}
    return {"tanggal": str(x["reviewed_on"]), "peran": x["role"], "sumber": x["source"], "versi": x["version_no"]}


def summary(rows: list[Parsed]) -> dict:
    c = {"diterima": 0, "duplikat": 0, "ditolak": 0}
    for r in rows:
        c[r.status] += 1
    shown = [r for r in rows if r.status != "diterima"] + [r for r in rows if r.status == "diterima"][:SHOW_ROWS]
    shown.sort(key=lambda r: r.no)
    return {"total": len(rows), "accepted": c["diterima"], "duplicate": c["duplikat"], "rejected": c["ditolak"],
            "rows": [{"row": r.no, "status": r.status, "reason": r.reason, **({"interpreted": interpreted(r)} if r.rec else {})}
                     for r in shown],
            "truncated": len(shown) < len(rows)}


def new_import_id() -> str:
    return str(uuid.uuid4())


# ---- downloadable examples ------------------------------------------------------------------
TEMPLATES = {
    "transaksi": (["id_transaksi", "tanggal", "varian", "jumlah", "satuan", "harga_satuan"],
                  [["T-0001", "2026-12-01", "", "12", "kemasan", "32.000"],
                   ["T-0002", "2026-12-01", "", "1.250,5", "kemasan", "32.000"],
                   ["", "02/12/2026", "", "8", "kemasan", "32.000"]]),
    "stok": (["tanggal", "varian", "jumlah", "satuan", "stok_habis"],
             [["2026-12-01", "", "5", "kemasan", ""], ["2026-12-02", "", "0", "kemasan", "ya"]]),
    "pasokan": (["tanggal_tiba", "varian", "jumlah", "satuan", "nol_terkonfirmasi"],
                [["2026-12-05", "", "40", "kemasan", ""], ["2026-12-06", "", "0", "kemasan", "ya"]]),
    "pemakaian": (["tanggal", "varian", "pemakaian_puncak", "kapasitas", "satuan"],
                  [["2026-12-01", "", "900", "1000", "transaksi/menit"]]),
    "ulasan": (["id_ulasan", "sumber", "tanggal", "peran", "ulasan", "alasan_batal"],
               [["R-1", "marketplace", "2026-12-01", "pelanggan", "Segel kemasan bocor saat sampai", ""],
                ["R-2", "formulir", "2026-12-02", "calon pembeli", "", "Harga lebih mahal dari toko sebelah"]]),
}


def template(kind: str, fmt: str) -> tuple[bytes, str]:
    head, rows = TEMPLATES[kind]
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(head)
        w.writerows(rows)
        return buf.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8"
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(head)
    for r in rows:
        ws.append(r)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
