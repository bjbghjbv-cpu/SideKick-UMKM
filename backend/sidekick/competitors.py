"""F03-a: real competitors. The model only EXTRACTS; Python decides what is shown.

Flow (providers.DeepSeekProvider.research): search (<=3 queries) -> fetch top pages -> model extracts candidates ->
`verify` here: every claim quote must be a normalized substring of the page that was really fetched for that URL,
the business identity AND the product must be proven, price is used only when its quote carries amount + currency +
unit, duplicates merge, region mismatch is demoted. The per-claim status (didukung / dihapus + reason) is the stored
Critic step; summaries and later roles read supported claims only.
"""
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from . import pricing
from .roles import ContractError, _price_in, parse_json

NO_PRICE = "Harga belum tersedia"
MAX_QUERIES, MAX_WIDE_QUERIES, MAX_FETCH = 4, 3, 8   # Search calls per run (area / widened) and Fetch calls per run
SCOPE_LABEL = {"langsung": "Pesaing langsung", "alternatif": "Alternatif di area yang sama",
               "luas": "Pembanding dari area lebih luas"}
_MIN_QUOTE = 6
_STOP = {"untuk", "yang", "dengan", "dari", "pada", "atau", "dalam", "bagi", "para", "adalah", "agar", "juga",
         "serta", "sudah", "dapat", "bisa", "kami", "anda", "ini", "itu", "lebih", "setiap", "semua"}
_LEGAL = {"pt", "cv", "ud", "toko", "kedai"}
_LOCAL_NOTE = "Lokasi di luar wilayah Anda ({r}); ditampilkan sebagai pembanding dari area lebih luas, bukan pesaing langsung."
_UNKNOWN_NOTE = "Lokasi belum terbukti pada halaman; ditampilkan sebagai pembanding dari area lebih luas, bukan pesaing langsung."
_UNIT_WORDS = {"g": ("g", "gr", "gram"), "kg": ("kg", "kilogram"), "mg": ("mg", "miligram"), "l": ("l", "liter", "ltr"),
               "ml": ("ml", "mililiter"), "pcs": ("pcs", "pc", "buah", "biji"), "buah": ("buah", "pcs", "pc", "biji"),
               "bulan": ("bulan", "bln", "month", "monthly"), "tahun": ("tahun", "thn", "year", "yearly"),
               "kuartal": ("kuartal", "quarter"), "lusin": ("lusin",)}
_CURRENCY = {"idr": ("rp", "idr", "rupiah"), "usd": ("$", "usd"), "eur": ("€", "eur"), "sgd": ("s$", "sgd"),
             "myr": ("rm", "myr")}


# ---- queries ---------------------------------------------------------------------------------
def _clip(s: str, n: int) -> str:
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[:n].rsplit(" ", 1)[0]


# Small on purpose: spellings/synonyms of common categories. Both the owner's text and the page quote are mapped to
# the same canonical word before they are compared (yoghurt = yogurt, stroberi = strawberry, ...).
_CANON = [(r"\byogh?urt\b|\bfroyo\b", "yogurt"), (r"\bstroberi\b|\bstrawberr(?:y|ies)\b", "stroberi"),
          (r"\bes krim\b|\bice ?cream\b|\bgelato\b", "eskrim"), (r"\bkopi\b|\bcoffee\b", "kopi"),
          (r"\broti\b|\bbread\b|\bbakery\b", "roti"), (r"\bcokelat\b|\bcoklat\b|\bchocolate\b", "cokelat"),
          (r"\bsusu\b|\bmilk\b", "susu"), (r"\bkue\b|\bcake\b", "kue")]
_SPELL = {"yogurt": "frozen yogurt", "eskrim": "es krim", "kopi": "kedai kopi", "roti": "toko roti"}  # search phrase
_ALT = {"yogurt": "dessert dingin", "eskrim": "dessert dingin", "kopi": "kedai minuman", "roti": "toko kue"}
_ALT_IND = {"F&B": "gerai makanan minuman"}
_SIZE = re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:ml|l|g|gr|gram|kg|pcs|buah)\b")


def canon(s: str | None) -> str:
    s = _n(s)
    for pat, rep in _CANON:
        s = re.sub(pat, rep, s)
    return s


def category_of(v) -> str:
    """What is sold, in the buyer's words: the description without sizes. The idea name is not part of it."""
    return _clip(_SIZE.sub(" ", _n(v.description)), 60)


def _parts(region: str) -> list[str]:
    return [p.strip() for p in re.split(r"[;,/]", region or "") if p.strip()]


def build_queries(v, scope: str = "area") -> list[str]:
    """Queries of <=128 chars from the category, the buyer need and the place; never the idea name (a search engine
    does not know it). Local area: <=4 (spelling variant, buyer near the landmark, outlet, a local alternative);
    widened: <=3 on the surrounding city/regency. SaaS: segment + core features (market, not distance)."""
    desc, target = _clip(v.description, 60), _clip(v.target, 40)
    if v.industry == "Software/SaaS":
        name = _clip(v.name, 50)
        qs = [f"aplikasi {name} untuk {target}", f"software {desc} untuk {target}", f"alternatif {name} harga per bulan"]
        return list(dict.fromkeys(q[:128].strip() for q in qs if q.strip()))[:3]
    core, parts = category_of(v) or desc, _parts(getattr(v, "region", None) or "")
    words = core.split()
    head2, head3 = " ".join(words[:2]), " ".join(words[:3])
    spelled = [_SPELL[t] for t in re.findall(r"[a-z]+", canon(core)) if t in _SPELL]
    kw = next((x for x in spelled if x != head2), head2)  # a spelling the owner did not use: "frozen yogurt" for "yoghurt"
    if scope == "wide" and parts:
        city = parts[-1]
        qs = [f"{kw} {city}", f"{core} {city}", f"gerai {head2} {city}"]
        cap = MAX_WIDE_QUERIES
    else:
        area = parts[0] if parts else "Indonesia"
        near = f"{head3} untuk {target}" + ("" if area.lower() in target.lower() else f" {area}")
        alt = next((_ALT[t] for t in re.findall(r"[a-z]+", canon(core)) if t in _ALT), _ALT_IND.get(v.industry) or f"toko {head2}")
        qs = [f"{kw} {area}", near, f"gerai {head2} {area}", f"{alt} {area}"]
        cap = MAX_QUERIES
    return list(dict.fromkeys(q[:128].strip() for q in qs if q.strip()))[:cap]


def scope_of(kind: str | None, region_match: bool | None, local: bool) -> str:
    """Card category. A local card whose place the page did not prove inside the owner's area is a comparison from a
    wider area, never a direct competitor. SaaS is judged by market (kind), not by distance."""
    if local and region_match is not True:
        return "luas"
    return "langsung" if kind == "langsung" else "alternatif"


# ---- normalization ---------------------------------------------------------------------------
def _n(s: str | None) -> str:
    """Lowercase, NFKC, no markdown emphasis characters, single spaces."""
    s = unicodedata.normalize("NFKC", s or "").lower()
    return re.sub(r"\s+", " ", re.sub(r"[*_`#>|]", "", s)).strip()


def _in_page(quote: str | None, page_n: str) -> bool:
    q = _n(quote)
    return len(q) >= _MIN_QUOTE and q in page_n


def _key(s: str) -> str:
    toks = re.findall(r"[a-z0-9]+", _n(s))
    while toks and toks[0] in _LEGAL:
        toks = toks[1:]
    return " ".join(toks)


def _host(url: str) -> str:
    h = (urlsplit(url).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def _tokens(*texts: str) -> set[str]:
    return {t for s in texts for t in re.findall(r"[a-z0-9]{4,}", canon(s)) if t not in _STOP}


def owner_terms(v) -> set[str]:
    """What the product is (name + description); the buyer's place and segment are not the product."""
    return _tokens(v.name, v.description)


def relevant(quotes: list[str], owner: set[str], equiv: "_Equiv | None" = None) -> bool:
    """Page quotes about the product share a category word with the owner's product (spelling-normalized), or the
    model named an equivalent pair that Python can check: the owner side is the owner's own word, the page side sits
    inside a supported quote."""
    if _tokens(*quotes) & owner:
        return True
    if equiv:
        page = canon(equiv.page_term)
        return len(page) >= 4 and (_tokens(equiv.owner_term) & owner) != set() and any(page in canon(q) for q in quotes)
    return False


# ---- model output ----------------------------------------------------------------------------
Txt = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class _Claim(BaseModel):
    model_config = ConfigDict(extra="ignore")
    field: Literal["identitas", "produk", "harga", "fitur"]
    text: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""
    quote: str | None = None


class _Loc(BaseModel):
    model_config = ConfigDict(extra="ignore")
    text: Txt
    quote: str | None = None


class _Price(BaseModel):
    model_config = ConfigDict(extra="ignore")
    amount: Decimal = Field(ge=0, max_digits=14, decimal_places=2)
    currency: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8)] = "IDR"
    size: Decimal | None = Field(default=None, gt=0, max_digits=14)
    unit: str | None = None


class _Equiv(BaseModel):
    model_config = ConfigDict(extra="ignore")
    owner_term: Txt
    page_term: Txt


class _Cand(BaseModel):
    model_config = ConfigDict(extra="ignore")
    url: Txt
    business_name: Txt
    product_name: Txt
    kind: Literal["langsung", "pengganti"]
    relevance_reason: Txt
    location: _Loc | None = None
    claims: list[_Claim] = []
    price: _Price | None = None
    product_equivalent: _Equiv | None = None   # e.g. owner "yoghurt" = page "dessert beku": checked by Python


@dataclass
class Card:
    business_name: str
    product_name: str
    kind: str
    relevance_reason: str
    url: str
    urls: list[str]
    claims: list[dict]
    price: dict | None            # {amount,currency,size,unit,quote,url}; None = "Harga belum ditemukan"
    location: str | None = None
    region_match: bool | None = None
    note: str | None = None
    checked_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    claimed_kind: str = ""
    _loc_key: str | None = None

    @property
    def price_label(self) -> str | None:
        return None if self.price else NO_PRICE


@dataclass
class Outcome:
    status: str                    # found | none_verified | search_failed | fetch_failed
    cards: list[Card] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)
    queries: list[str] = field(default_factory=list)
    critic: dict = field(default_factory=dict)
    message: str | None = None
    suggestion: str | None = None
    notes: list[str] = field(default_factory=list)
    search: dict = field(default_factory=dict)   # {area, category, scope}: what was searched
    diag: dict = field(default_factory=dict)     # {results, pages_read}: search hits and pages really read


# ---- verification ----------------------------------------------------------------------------
def _unit_in(qn: str, unit: str) -> bool:
    u = _n(unit)
    words = _UNIT_WORDS.get(u, (u,))
    return any(re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", qn) for w in words)


def _currency_in(qn: str, cur: str) -> bool:
    marks = _CURRENCY.get(cur.lower(), (cur.lower(),))
    return any((re.search(rf"(?<![a-z]){re.escape(m)}(?![a-z])", qn) if m.isalpha() else m in qn) for m in marks)


def _price_from(p: _Price | None, claims: list[dict], url: str) -> dict | None:
    """Only a supported harga/produk quote that holds amount AND currency AND unit (and size when stated) counts."""
    if not p or not p.unit or not p.unit.strip():
        return None
    for c in claims:
        if c["status"] != "didukung" or c["field"] not in ("harga", "produk"):
            continue
        qn = _n(c["quote"])
        if _price_in(c["quote"], p.amount) and _currency_in(qn, p.currency) and _unit_in(qn, p.unit) \
                and (p.size is None or _price_in(c["quote"], p.size)):
            return {"amount": p.amount, "currency": p.currency.upper(), "size": p.size, "unit": p.unit.strip().lower(),
                    "quote": c["quote"], "url": url}
    return None


def region_match(region: str | None, location: str | None) -> bool | None:
    """True/False once the page proved a location and the product states a region; None when either is missing."""
    if not (region or "").strip() or not location:
        return None
    loc = _n(location)
    for part in re.split(r"[;,/]", region):
        p = _n(part)
        if p and (p == "indonesia" or p in loc or loc in p):
            return True
    return False


def _apply_region(card: Card, version) -> None:
    local = version.industry != "Software/SaaS" and bool((getattr(version, "region", None) or "").strip())
    card.region_match = region_match(getattr(version, "region", None), card.location)
    card.kind, card.note = card.claimed_kind, None
    if local and card.claimed_kind == "langsung" and card.region_match is not True:
        card.kind = "pengganti"
        card.note = _LOCAL_NOTE.format(r=version.region.strip()) if card.region_match is False else _UNKNOWN_NOTE


def _verify_one(c: _Cand, pages_n: dict[str, str], version, owner: set[str], now) -> Card | str:
    """A Card, or the reason the candidate is rejected."""
    if c.url not in pages_n:
        return "URL bukan dari halaman yang diambil (tidak ada pada hasil pencarian)"
    page = pages_n[c.url]
    claims = []
    for x in c.claims:
        if not (x.quote or "").strip():
            st, why = "dihapus", "klaim tanpa kutipan"
        elif not _in_page(x.quote, page):
            st, why = "dihapus", "kutipan tidak ditemukan pada halaman"
        else:
            st, why = "didukung", "kutipan cocok dengan halaman"
        claims.append({"field": x.field, "text": x.text or x.quote or "", "quote": x.quote, "url": c.url,
                       "status": st, "reason": why})
    ok = lambda f: [x for x in claims if x["field"] == f and x["status"] == "didukung"]  # noqa: E731
    bn = _n(c.business_name)
    if not any(bn in _n(x["quote"]) for x in ok("identitas") + ok("produk")):
        return "identitas usaha tidak terbukti pada halaman"
    prod = ok("produk")
    if not prod:
        return "produk tidak terbukti pada halaman"
    if not relevant([x["quote"] for x in prod], owner, c.product_equivalent):
        return "produk pada halaman tidak berkaitan dengan produk Anda"
    loc = c.location.text if c.location and _in_page(c.location.quote, page) and _n(c.location.text) in _n(c.location.quote) else None
    card = Card(c.business_name, c.product_name, c.kind, c.relevance_reason, c.url, [c.url], claims,
                _price_from(c.price, claims, c.url), loc, None, None, now, c.kind, _n(loc) if loc else None)
    _apply_region(card, version)
    return card


def _compatible(a: Card, b: Card) -> bool:
    if a._loc_key and b._loc_key and a._loc_key != b._loc_key and a._loc_key not in b._loc_key and b._loc_key not in a._loc_key:
        return False
    return True


def _same(a: Card, b: Card) -> bool:
    if _key(a.business_name) != _key(b.business_name) or not _compatible(a, b):
        return False
    # same outlet: same product or site, or an address source and a product source that both place it in the same area
    return (_key(a.product_name) == _key(b.product_name) or _host(a.url) == _host(b.url)
            or bool(a._loc_key and b._loc_key))


def _merge(into: Card, other: Card, version) -> None:
    into.urls += [u for u in other.urls if u not in into.urls]
    seen = {(x["field"], _n(x["quote"])) for x in into.claims if x["status"] == "didukung"}
    for x in other.claims:
        k = (x["field"], _n(x["quote"]))
        if x["status"] == "didukung" and k in seen:
            continue
        seen.add(k)
        into.claims.append(x)
    into.price = into.price or other.price
    if not into.location and other.location:
        into.location, into._loc_key = other.location, other._loc_key
    _apply_region(into, version)


def verify(raw, pages: dict[str, str], version, meta: dict | None = None, now: datetime | None = None) -> Outcome:
    """Model output + the pages really fetched -> Outcome. Raises ContractError only for a malformed top level."""
    meta = meta or {}
    out = Outcome("none_verified", queries=list(meta.get("queries") or []), notes=list(meta.get("notes") or []))
    scope = meta.get("scope") or "area"
    local = version.industry != "Software/SaaS" and bool((getattr(version, "region", None) or "").strip())
    category = category_of(version) or _clip(version.description, 60)
    area = (version.region or "").strip() if local else None
    out.search = {"area": area, "category": category, "scope": scope, "target": version.target}
    out.diag = {k: meta[k] for k in ("results", "pages_read") if k in meta}
    if meta.get("failure"):
        out.status, out.message = meta["failure"], meta.get("reason")
        out.suggestion = "Coba ulangi riset pesaing; analisis persona tidak diulang."
        return out
    data = parse_json(raw)
    if not isinstance(data, dict) or not isinstance(data.get("candidates"), list):
        raise ContractError(["keluaran riset harus objek JSON dengan daftar 'candidates'"])
    now = now or datetime.now(timezone.utc)
    pages_n = {u: _n(t) for u, t in pages.items()}
    owner = owner_terms(version)
    cards: list[Card] = []
    for item in data["candidates"]:
        label = (item.get("business_name") if isinstance(item, dict) else None) or "(tanpa nama)"
        try:
            c = _Cand.model_validate(item)
        except ValidationError as e:
            out.rejected.append({"business_name": str(label)[:200], "url": item.get("url") if isinstance(item, dict) else None,
                                 "reason": "bentuk kandidat tidak valid: " + "; ".join(
                                     ".".join(str(x) for x in err["loc"]) for err in e.errors()[:3])})
            continue
        got = _verify_one(c, pages_n, version, owner, now)
        if isinstance(got, str):
            out.rejected.append({"business_name": c.business_name, "url": c.url, "reason": got})
            continue
        for prev in cards:
            if _same(prev, got):
                _merge(prev, got, version)
                break
        else:
            cards.append(got)
    out.cards = cards
    allc = [x for c in cards for x in c.claims]
    out.critic = {"diperiksa": len(allc), "didukung": sum(x["status"] == "didukung" for x in allc),
                  "dihapus": sum(x["status"] == "dihapus" for x in allc)}
    if cards:
        out.status = "found"
    else:
        where = f"di {area}" if area else f"untuk segmen {version.target}"
        out.message = f"Belum menemukan pesaing yang dapat diverifikasi untuk {category} {where}."
        if local and scope != "wide":
            out.suggestion = ("Perluas area pencarian ke wilayah sekitar (kota/kabupaten); hasilnya diberi label "
                              "cakupan dan persona tidak diulang. Anda juga bisa memperjelas kategori produk.")
        else:
            out.suggestion = ("Perjelas kategori produk dan lokasi (atau segmen pembeli) pada profil produk, "
                              "lalu ulangi riset.")
    return out


# ---- price comparison and market position (supported claims only) -----------------------------
def to_offer(name, price, currency, size, unit) -> pricing.Offer:
    """A price per month/item needs no size: 'per bulan' is one period. Anything else keeps pricing.py's rules."""
    fam, _ = pricing._family(unit) if unit else (None, None)
    if size is None and fam in ("periode", "jumlah"):
        size = Decimal(1)
    return pricing.Offer(source=name, price=price, currency=currency, size=size, unit=unit)


def rupiah(v: Decimal) -> str:
    """Indonesian rupiah: '.' thousands, ',' decimals only when the value has them (max 2)."""
    q = v.quantize(Decimal("0.01"))
    whole, frac = f"{q:,.2f}".split(".")
    frac = frac.rstrip("0")
    return "Rp" + whole.replace(",", ".") + ("," + frac if frac else "")


def position_summary(own_price, own_unit: str, currency: str, cards) -> dict:
    """Short market-position text from cards that already passed `verify` (each has >=1 supported claim)."""
    # counted by the card's scope (the label on the card), not by kind
    def sc(c):
        return getattr(c, "scope", None) or ("langsung" if c.kind == "langsung" else "alternatif")
    n = {k: sum(1 for c in cards if sc(c) == k) for k in SCOPE_LABEL}
    direct = [c for c in cards if sc(c) == "langsung"]
    parts = [f"{n[k]} {SCOPE_LABEL[k].lower()}" for k in ("langsung", "alternatif", "luas") if n[k]]
    text = (f"{len(cards)} pembanding terverifikasi ({', '.join(parts)}): "
            + ", ".join(c.business_name for c in cards) + ".") if cards else ""
    priced = [c for c in cards if c.price]
    own = pricing.parse_unit(own_unit)
    own_norm = pricing.normalize(Decimal(str(own_price)), own[0], own[1]) if own else None
    if not priced:
        msg = "Belum ada harga pesaing yang terverifikasi; perbandingan harga belum dibuat."
    elif own_norm is None:
        msg = "Satuan harga produk Anda tidak dapat dibandingkan; perbandingan harga belum dibuat."
    else:
        cmp = pricing.compare([to_offer(c.business_name, c.price["amount"], c.price["currency"], c.price["size"],
                                        c.price["unit"]) for c in priced], own[1], currency)
        if cmp.low is None:
            msg = "Belum ada pembanding dengan satuan sepadan; perbandingan harga belum dibuat."
        else:
            n = sum(o.included for o in cmp.offers)
            per = f"{rupiah(own_norm[0])} per {own_norm[1]}"
            # same count as pricing.compare's range note: one offer is a point (indikatif), never "a range"
            who = "satu pembanding sepadan (indikatif, bukan rentang)" if n == 1 else f"{n} pembanding sepadan"
            if own_norm[0] < cmp.low:
                msg = f"Harga Anda ({per}) lebih murah dari {who}."
            elif own_norm[0] > cmp.high:
                msg = f"Harga Anda ({per}) lebih mahal dari {who}."
            else:
                msg = f"Harga Anda ({per}) berada dalam rentang {who}." if n > 1 else f"Harga Anda ({per}) sama dengan {who}."
    return {"text": text, "price": msg, "direct": len(direct), "substitute": len(cards) - len(direct),
            "by_scope": n}


def rows_as_cards(rows, local: bool = False) -> list[SimpleNamespace]:
    """DB rows -> the few attributes position_summary reads (legacy rows without business_name still work)."""
    return [SimpleNamespace(
        business_name=r["business_name"] or r["name"], kind=r["kind"] or "langsung",
        scope=scope_of(r["kind"], r.get("region_match"), local),
        price=None if r["price"] is None else {"amount": r["price"], "currency": r["currency"], "size": r["size"],
                                                "unit": r["unit"]}) for r in rows]


def supported(claims) -> list[dict]:
    return [c for c in (claims or []) if c.get("status") == "didukung"]


def _price(r: dict) -> str:
    if r["price"] is None:
        return "harga belum ditemukan"
    amt = f"{r['price']:,.0f}".replace(",", ".")
    amt = f"Rp{amt}" if r["currency"] in (None, "IDR") else f"{amt} {r['currency']}"
    size = r.get("size") and f"{float(r['size']):g}"
    per = " ".join(str(x) for x in (size, r.get("unit")) if x)
    return "harga " + (f"{amt} per {per}" if per else amt)


def card_text(r: dict) -> str:
    """The evidence text of one card as stored, readable: competitor, product, price; supported claims only.
    The source link is a separate field (`url`), shown by the client as "Buka sumber"."""
    claims = supported(r.get("claims"))
    price = _price(r)
    if not claims and not r.get("business_name"):
        bits = [r["name"], price, r["snippet"], r["benefit"]]
    else:
        biz = r.get("business_name") or r["name"]
        bits = [biz, r.get("product_name") if r.get("product_name") != biz else None, price,
                *[f'{c["field"]}: "{c["quote"]}"' for c in claims]]
    return ". ".join(str(b) for b in bits if b)
