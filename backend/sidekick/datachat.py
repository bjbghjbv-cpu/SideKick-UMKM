"""V2 "Tanya Data Usaha": the pure part. Deterministic period and intent parsing, number formatting, the sentences with
figures (the backend states every number), and the validation of what a model adds. No database, no model here.

shortcut: the intent is keyword based (cheap, predictable, testable). Upgrade to a model-assisted router only when real
questions show phrasing these keywords miss; an unknown phrasing falls back to "lain" (a sales summary), never a guess.
"""
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from pydantic import BaseModel, ConfigDict, Field

from .roles import _parse

MAX_DAYS = 366
MON = {"januari": 1, "februari": 2, "maret": 3, "april": 4, "mei": 5, "juni": 6, "juli": 7, "agustus": 8, "september": 9,
       "oktober": 10, "november": 11, "desember": 12, "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "agu": 8,
       "agt": 8, "agus": 8, "sept": 9, "sep": 9, "okt": 10, "nov": 11, "nop": 11, "des": 12}
_M = "(" + "|".join(sorted(MON, key=len, reverse=True)) + ")"
SHORT = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"]
WEEKDAYS = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]
NO_CAUSE = "Penyebabnya belum diketahui dari data ini."
NO_VARIANT = ("Data hanya berisi total produk; tambahkan kolom varian saat mengunggah penjualan "
              "untuk melihat varian terlaris.")
NO_SALES = "Belum ada data penjualan untuk produk ini. Unggah penjualan lewat menu Hubungkan Data agar saya bisa menjawab."
AI_DOWN = "Penjelasan AI belum tersedia"


class PeriodError(ValueError):
    """A date the owner wrote that does not exist or cannot be a period. Never guessed."""


# ---- period -------------------------------------------------------------------------------------------
def _sep(t: str) -> str:
    return re.sub(r"\s(?:sampai\s+dengan|sampai|hingga|s/d|s\.d\.?|sd)\s|[–—]", " - ", t)


def _mk(y: int, m: int, d: int) -> date:
    try:
        return date(y, m, d)
    except ValueError:
        raise PeriodError(f"Tanggal {d}/{m}/{y} tidak ada di kalender.") from None


def _year_for(m: int, d: int, y: int | None, today: date) -> int:
    """No year written: this year, or last year when that date is still ahead of today."""
    if y:
        return y
    return today.year if _mk(today.year, m, d) <= today else today.year - 1


def _span(a: date, b: date) -> tuple[date, date]:
    if b < a:
        raise PeriodError("Tanggal akhir lebih awal dari tanggal awal.")
    if (b - a).days + 1 > MAX_DAYS:
        raise PeriodError(f"Periode terlalu panjang (maksimal {MAX_DAYS} hari).")
    return a, b


def parse_period(text: str, today: date) -> tuple[date, date] | None:
    """The period the question names, relative to `today` (the business's local day); None when it names none."""
    t = _sep(text.lower())
    if m := re.search(r"(\d{4})-(\d{2})-(\d{2})(?:\s*-\s*(\d{4})-(\d{2})-(\d{2}))?", t):
        a = _mk(*map(int, m.group(1, 2, 3)))
        return _span(a, _mk(*map(int, m.group(4, 5, 6))) if m.group(4) else a)
    if m := re.search(rf"\b(\d{{1,2}})\s*{_M}?\s*-\s*(\d{{1,2}})\s*{_M}(?:\s+(\d{{4}}))?\b", t):
        d1, m1, d2, m2, y = int(m[1]), MON[m[2] or m[4]], int(m[3]), MON[m[4]], m[5] and int(m[5])
        ys = y or _year_for(m1, d1, None, today)
        a = _mk(ys, m1, d1)
        return _span(a, _mk(ys + (m2 < m1), m2, d2))
    if m := re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?(?:\s*-\s*(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?)?(?!\d)", t):
        def one(dd, mm, yy):
            y = int(yy) + (2000 if yy and len(yy) == 2 else 0) if yy else None
            return _mk(_year_for(int(mm), int(dd), y, today), int(mm), int(dd))
        a = one(m[1], m[2], m[3])
        return _span(a, one(m[4], m[5], m[6] or m[3]) if m[4] else a)
    if m := re.search(rf"\bbulan\s+{_M}(?:\s+(\d{{4}}))?\b", t):
        mm = MON[m[1]]
        y = int(m[2]) if m[2] else (today.year if date(today.year, mm, 1) <= today else today.year - 1)
        return date(y, mm, 1), (date(y + (mm == 12), mm % 12 + 1, 1) - timedelta(days=1))
    if m := re.search(rf"\b(\d{{1,2}})\s+{_M}(?:\s+(\d{{4}}))?\b", t):
        mm, dd = MON[m[2]], int(m[1])
        a = _mk(_year_for(mm, dd, m[3] and int(m[3]), today), mm, dd)
        return a, a
    if re.search(r"\bkemarin\b", t):
        return today - timedelta(days=1), today - timedelta(days=1)
    if re.search(r"\bhari ini\b", t):
        return today, today
    if re.search(r"\bminggu (?:lalu|kemarin)\b", t):
        mon = today - timedelta(days=today.weekday() + 7)
        return mon, mon + timedelta(days=6)
    if re.search(r"\bminggu ini\b", t):
        return today - timedelta(days=today.weekday()), today
    if m := re.search(r"\b(\d{1,3})\s*hari\s*(?:terakhir|lalu|belakangan)\b", t):
        n = int(m[1])
        if not 1 <= n <= MAX_DAYS:
            raise PeriodError(f"Periode harus 1 sampai {MAX_DAYS} hari.")
        return today - timedelta(days=n - 1), today
    if re.search(r"\bbulan ini\b", t):
        return today.replace(day=1), today
    if re.search(r"\bbulan lalu\b", t):
        last = today.replace(day=1) - timedelta(days=1)
        return last.replace(day=1), last
    return None


# ---- intent -------------------------------------------------------------------------------------------
def classify(text: str) -> str:
    t = text.lower()
    has = lambda p: re.search(p, t)
    if has(r"\b(kenapa|mengapa|penyebab|alasan)\b") and has(r"\b(turun|naik|anjlok|menurun|meningkat|melonjak|sepi|merosot)\b"):
        return "kenapa"
    if has(r"\b(varian|rasa|ukuran)\b"):
        return "varian"
    if has(r"prediksi|prakiraan|ramalan|forecast|minggu depan|ke depan|besok"):
        return "prediksi"
    if has(r"ulasan|keluh|komplain|review|kritik|kecewa|masukan"):
        return "ulasan"
    if has(r"bandingkan|dibanding|perbandingan|\btren\b|trend|naik atau turun|sebelumnya"):
        return "perbandingan"
    if has(r"\b(total|jumlah|berapa|angka|penjualan|terjual|omzet|laku|laris)\b"):
        return "total"
    return "lain"


# ---- formatting ---------------------------------------------------------------------------------------
def fmt_num(x) -> str:
    """Indonesian style: 1.234 and 11,8; at most two decimals, none when whole."""
    d = Decimal(str(x))
    if d.as_tuple().exponent < -2:
        d = d.quantize(Decimal("0.01"))
    s = format(d.normalize(), "f")
    s = "0" if s in ("-0", "") else s
    whole, _, frac = s.partition(".")
    neg = whole.startswith("-")
    whole = f"{int(whole.lstrip('-')):,}".replace(",", ".")
    return ("-" if neg else "") + whole + ("," + frac if frac else "")


def fmt_day(d: date, today: date | None = None, year: bool = False) -> str:
    return f"{d.day} {SHORT[d.month - 1]}" + (f" {d.year}" if year else "")


def fmt_range(a: date | str, b: date | str, today: date) -> str:
    a, b = date.fromisoformat(str(a)), date.fromisoformat(str(b))
    far = a.year != today.year or b.year != today.year
    if a == b:
        return fmt_day(a, year=far)
    if a.year == b.year and a.month == b.month:
        return f"{a.day}–{fmt_day(b, year=far)}"
    return f"{fmt_day(a, year=far and a.year != b.year)}–{fmt_day(b, year=far)}"


def _pct(x) -> str:
    return ("+" if Decimal(str(x)) > 0 else "") + fmt_num(x) + "%"


def unit_label(unit: str) -> str:
    return re.sub(r"^per\s+", "", unit.strip(), flags=re.I) or unit


# ---- the sentences with figures -----------------------------------------------------------------------
def _compare(f: dict, today: date) -> list[str]:
    s, u = f["sales"], f["unit"]
    p, q = f["period"], s["previous"]
    P = fmt_range(p["from"], p["to"], today)
    Q = fmt_range(q["from"], q["to"], today)
    if not q["recorded_days"]:
        return [f"Belum ada penjualan tercatat pada periode pembanding {Q}."]
    if s["change_units"] is None:
        return [f"Penjualan {Q}: {fmt_num(q['total'])} {u}; perubahan dan persen tidak dihitung karena data {P} atau {Q} belum lengkap."]
    ch = Decimal(s["change_units"])
    word = "naik" if ch > 0 else "turun" if ch < 0 else "tidak berubah"
    amt = f" {fmt_num(abs(ch))} {u}" if ch else ""
    pct = f" ({_pct(s['change_pct'])})" if s["change_pct"] is not None else (
        " (pembanding nol, persen tidak dihitung)" if Decimal(q["total"]) == 0 else "")
    return [f"Penjualan {P} {word}{amt}{pct} dibanding {Q} ({fmt_num(q['total'])} {u})."]


def _total(f: dict, today: date) -> list[str]:
    s, u, p = f["sales"], f["unit"], f["period"]
    P = fmt_range(p["from"], p["to"], today)
    if s["total"] is None:
        return [f"Belum ada penjualan tercatat pada {P} (0 dari {s['days']} hari)."]
    out = [f"Total penjualan {P}: {fmt_num(s['total'])} {u} ({s['recorded_days']} dari {s['days']} hari tercatat)."]
    if s["zero_days"]:
        out.append(f"{s['zero_days']} hari nol terkonfirmasi.")
    if s["stockout_days"]:
        out.append(f"{s['stockout_days']} hari ditandai stok habis.")
    if s["missing_days"]:
        out.append(f"{s['missing_days']} hari belum tercatat dan tidak dihitung sebagai nol.")
    return out


def whole(x) -> str:
    """Same rounding as the forecast page (Flutter fmtWhole = double.round, half away from zero)."""
    return fmt_num(Decimal(str(x)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _reviews(f: dict, today: date) -> list[str]:
    r, p = f["reviews"], f["period"]
    if not r["count"]:
        return ["Belum ada ulasan pelanggan pada periode ini."]
    out = [f"{r['count']} ulasan pelanggan {fmt_range(p['from'], p['to'], today)}."]
    if not r["analyzed"]:
        out.append("Ulasan pada periode ini belum dianalisis, jadi tema yang paling sering belum bisa dihitung.")
    else:
        top = [t for t in r["themes"] if t["count"] == r["themes"][0]["count"]] if r["themes"] else []
        if top:
            n = top[0]["count"]
            out.append(f"Tema paling sering: {' dan '.join(t['theme'] for t in top)} "
                       f"({'masing-masing ' if len(top) > 1 else ''}{n} dari {r['count']} ulasan).")
        else:
            out.append("Ulasan yang sudah dianalisis tidak memuat tema.")
        if r["analyzed"] < r["count"]:
            out.append(f"Tema dihitung dari {r['analyzed']} dari {r['count']} ulasan yang sudah dianalisis.")
    return out


def sentences(f: dict, today: date) -> list[str]:
    """Every figure the owner reads comes from here (from `facts`), never from a model."""
    i, u = f["intent"], f["unit"]
    if i == "prediksi":
        fc = f["forecast"]
        if not fc["available"]:
            return [fc["reason"]]
        sm = fc["summary"]
        P = fmt_range(sm["period"]["from"], sm["period"]["to"], today)
        pk = sm["peak"]
        out = [f"Prediksi penjualan {P}: total {whole(sm['total'])} {u}, puncak {pk['weekday']} "
               f"{fmt_day(date.fromisoformat(pk['date']))} ({whole(pk['units'])} {u})."]
        b = sm["baseline"]
        B = fmt_range(b["from"], b["to"], today)
        if sm["change_units"] is not None:
            ch = Decimal(sm["change_units"]).quantize(Decimal(1), rounding=ROUND_HALF_UP)
            word = "naik" if ch > 0 else "turun" if ch < 0 else "tidak berubah"
            pct = f" ({_pct(sm['change_pct'])})" if sm["change_pct"] is not None else ""
            out.append(f"Dibanding {B} ({fmt_num(b['units'])} {u}): {word}{' ' + fmt_num(abs(ch)) + ' ' + u if ch else ''}{pct}.")
        elif sm["baseline_note"]:
            out.append(f"Dibanding {B}: {sm['baseline_note'].lower()}.")
        if fc["note"]:
            out.append(fc["note"])
        return out
    if i == "varian":
        v = f["variants"]
        P = fmt_range(f["period"]["from"], f["period"]["to"], today)
        if not v["rows"]:
            return [v["limit"]]
        top = v["rows"][0]
        s = f"Varian terlaris {P}: {top['name']} ({fmt_num(top['units'])} {u})"
        if len(v["rows"]) > 1:
            s += ", diikuti " + ", ".join(f"{x['name']} ({fmt_num(x['units'])} {u})" for x in v["rows"][1:4])
        out = [s + "."]
        if v["unspecified"]:
            out.append(f"Penjualan tanpa varian ({fmt_num(v['unspecified'])} {u}) tidak dibagi ke varian.")
        return out
    if i == "ulasan":
        return _reviews(f, today)
    if i == "kenapa":
        out = _compare(f, today) + [NO_CAUSE]
        if f.get("reviews") and f["reviews"]["count"]:
            out.append(f"Petunjuk (bukan penyebab pasti): ada {f['reviews']['count']} ulasan pelanggan pada periode ini; "
                       "baca ulasannya untuk melihat apakah ada kaitannya.")
        return out
    head = ["Saya menjawab dari data penjualan, prediksi, dan ulasan produk ini."] if i == "lain" else []
    return head + _total(f, today) + (_compare(f, today) if f["sales"]["total"] is not None else [])


# ---- the model's part ---------------------------------------------------------------------------------
class DataChatInput(BaseModel):
    pertanyaan: str
    data: dict


class DataChatOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    explanation: str = Field(min_length=1, max_length=1500)
    ref_ids: list[str] = Field(default=[], max_length=20)


def parse_out(raw) -> DataChatOut:
    return _parse(DataChatOut, raw)


@dataclass
class Allowed:
    numbers: set = field(default_factory=set)
    dates: set = field(default_factory=set)


_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NUM = re.compile(r"^-?\d+(\.\d+)?$")
_DATEWORD = re.compile(rf"\b(\d{{1,2}})\s+{_M}\b(?:\s+(\d{{4}}))?", re.I)


def _add_date(al: Allowed, d: date) -> None:
    al.dates.add(d)
    al.numbers |= {Decimal(d.day), Decimal(d.year)}


def _walk(o, al: Allowed) -> None:
    if isinstance(o, dict):
        for v in o.values():
            _walk(v, al)
    elif isinstance(o, (list, tuple)):
        for v in o:
            _walk(v, al)
    elif isinstance(o, bool) or o is None:
        return
    elif isinstance(o, (int, Decimal)):
        al.numbers.add(Decimal(o))
    elif isinstance(o, str):
        if _ISO.match(o):
            try:
                _add_date(al, date.fromisoformat(o))
            except ValueError:
                pass
        elif _NUM.match(o):
            al.numbers.add(Decimal(o))
        else:
            for t in re.findall(r"\d+(?:[.,]\d+)*", o):
                al.numbers |= _cands(t)


def _cands(tok: str) -> set:
    out = set()
    for v in (tok.replace(".", "").replace(",", ""), tok.replace(".", "").replace(",", "."), tok.replace(",", "")):
        try:
            out.add(Decimal(v))
        except InvalidOperation:
            pass
    return out


def build_allowed(facts: dict) -> Allowed:
    """What a model sentence may mention: numbers and dates of the facts and the days of their periods. Numbers inside
    review quotes are NOT allowed: a review is untrusted text and must not be able to launder a figure."""
    al = Allowed()
    _walk({k: v for k, v in facts.items() if k not in ("quotes", "sentences")}, al)
    for p in _periods(facts):
        d = p[0]
        while d <= p[1] and (d - p[0]).days < 400:
            _add_date(al, d)
            d += timedelta(days=1)
    for t in facts.get("sentences", []):
        _walk(t, al)
    return al


def _periods(o):
    if isinstance(o, dict):
        if set(o) >= {"from", "to"} and all(isinstance(o[k], str) and _ISO.match(o[k]) for k in ("from", "to")):
            yield date.fromisoformat(o["from"]), date.fromisoformat(o["to"])
        for v in o.values():
            yield from _periods(v)
    elif isinstance(o, list):
        for v in o:
            yield from _periods(v)


_CAUSE = re.compile(r"\b(karena|disebabkan|penyebab\w*|akibat|gara-gara|lantaran|sebab)\b", re.I)
_LINK = re.compile(r"https?://|www\.|\]\(", re.I)


def validate_explanation(text: str, al: Allowed, *, why: bool) -> tuple[str, int]:
    """Keep the sentences whose numbers and dates all come from the facts. (kept text, number of dropped sentences)."""
    kept, dropped = [], 0
    for s in re.split(r"(?<=[.!?])\s+|\n+", text.strip()):
        if not s.strip():
            continue
        bad = bool(_LINK.search(s)) or (why and bool(_CAUSE.search(s)))
        rest = s
        for m in _DATEWORD.finditer(s):
            y = int(m[3]) if m[3] else None
            if not any(x.day == int(m[1]) and x.month == MON[m[2].lower()] and (y is None or x.year == y) for x in al.dates):
                bad = True
        rest = _DATEWORD.sub(" ", rest)
        for m in re.finditer(r"\d{4}-\d{2}-\d{2}", rest):
            try:
                bad = bad or date.fromisoformat(m[0]) not in al.dates
            except ValueError:
                bad = True
        rest = re.sub(r"\d{4}-\d{2}-\d{2}", " ", rest)
        for tok in re.findall(r"\d+(?:[.,]\d+)*", rest):
            if not _cands(tok) & al.numbers:
                bad = True
        dropped += bad
        if not bad:
            kept.append(s.strip())
    return " ".join(kept), dropped
