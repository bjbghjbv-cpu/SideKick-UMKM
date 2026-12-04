"""F03/U02: unit price normalization. No invented range."""
import re
from decimal import Decimal

from pydantic import BaseModel, Field

# family -> unit -> factor to the family's base unit
_UNITS = {
    "massa": {"mg": Decimal("0.001"), "g": Decimal(1), "kg": Decimal(1000)},
    "volume": {"ml": Decimal(1), "l": Decimal(1000)},
    "jumlah": {"pcs": Decimal(1), "buah": Decimal(1), "lusin": Decimal(12)},
    "periode": {"bulan": Decimal(1), "kuartal": Decimal(3), "tahun": Decimal(12)},
}
_BASE = {"massa": "g", "volume": "ml", "jumlah": "pcs", "periode": "bulan"}


# spelled-out forms, canonical symbol (longest first when matched in text)
_ALIAS = {"miligram": "mg", "kilogram": "kg", "gram": "g", "mililiter": "ml", "liter": "l"}
_NAMES = sorted([*_ALIAS, *(u for t in _UNITS.values() for u in t)], key=len, reverse=True)
_QTY = re.compile(r"(?<![\w.,])(?:(\d+)\s*x\s*)?(\d+(?:[.,]\d+)?)\s*(" + "|".join(_NAMES) + r")\b")


def _family(unit: str):
    u = unit.strip().lower()
    u = _ALIAS.get(u, u)
    for fam, table in _UNITS.items():
        if u in table:
            return fam, table[u]
    return None, None


class Offer(BaseModel):
    source: str
    price: Decimal = Field(ge=0)
    currency: str = "IDR"
    size: Decimal | None = None
    unit: str | None = None


class NormalizedOffer(BaseModel):
    source: str
    origin_price: Decimal
    price_per_base: Decimal | None = None
    base_unit: str | None = None
    included: bool
    reason: str | None = None


class PriceComparison(BaseModel):
    offers: list[NormalizedOffer]
    low: Decimal | None = None
    high: Decimal | None = None
    indicative: bool = False  # exactly one comparator
    note: str


def compare(offers: list[Offer], target_unit: str, currency: str = "IDR") -> PriceComparison:
    """target_unit: the product's own comparison unit (e.g. 'g', 'bulan'). No exchange rates."""
    tfam, _ = _family(target_unit)
    out: list[NormalizedOffer] = []
    for o in offers:
        def skip(why, o=o):
            return NormalizedOffer(source=o.source, origin_price=o.price, included=False, reason=why)
        if o.currency != currency:
            out.append(skip(f"Mata uang {o.currency} berbeda dari {currency}; tidak dikonversi."))
        elif o.size is None or not o.unit:
            out.append(skip("Ukuran atau satuan tidak tersedia; harga asal dipertahankan."))
        elif o.size <= 0:
            out.append(skip("Ukuran tidak valid."))
        else:
            fam, factor = _family(o.unit)
            if fam is None:
                out.append(skip(f"Satuan '{o.unit}' tidak dapat dikonversi."))
            elif fam != tfam:
                out.append(skip(f"Satuan '{o.unit}' berbeda jenis dari satuan produk; tidak sepadan."))
            else:
                out.append(NormalizedOffer(source=o.source, origin_price=o.price, included=True,
                                           price_per_base=o.price / (o.size * factor),
                                           base_unit=_BASE[fam]))
    ok = [x.price_per_base for x in out if x.included]
    if not ok:
        return PriceComparison(offers=out, note="Tidak ada pembanding sepadan; minta sumber atau detail ukuran.")
    if len(ok) == 1:
        return PriceComparison(offers=out, indicative=True, low=ok[0], high=ok[0],
                               note="Satu pembanding saja: bersifat indikatif, bukan rentang.")
    return PriceComparison(offers=out, low=min(ok), high=max(ok),
                           note=f"Rentang dari {len(ok)} pembanding sepadan.")


def parse_unit(unit: str) -> tuple[Decimal, str] | None:
    """'pouch 250 g' -> (250, 'g'); '12 x 500 ml' -> (6000, 'ml'); 'buah' -> (1, 'buah');
    'pelanggan/bulan' -> (1, 'bulan'). None when unknown or ambiguous (e.g. '2 pcs 250 g')."""
    u = unit.strip().lower()
    found = list(_QTY.finditer(u))
    if len(found) > 1:
        return None  # two separate sizes: no single unambiguous total
    if found:
        m = found[0]
        size = Decimal(m.group(2).replace(",", ".")) * (Decimal(m.group(1)) if m.group(1) else 1)
        return size, _ALIAS.get(m.group(3), m.group(3))
    m = re.search(r"(?:^|[\s/])(" + "|".join(_NAMES) + r")$", u)
    return (Decimal(1), _ALIAS.get(m.group(1), m.group(1))) if m else None


def normalize(price: Decimal, size: Decimal, unit: str) -> tuple[Decimal, str] | None:
    """Price per base unit of the unit's family (g, ml, pcs, bulan); None if the unit is unknown."""
    fam, factor = _family(unit)
    return None if fam is None or size <= 0 else (price / (size * factor), _BASE[fam])
