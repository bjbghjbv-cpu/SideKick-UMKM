"""T6a data access for F10-F12: stored sales, stock, supply, usage and parameters -> the pure modules.

Everything here reads inside the caller's transaction (RLS already bound to the acting user). `None` is an unknown
value and `0` a confirmed one all the way through. Append-only tables: the newest row of a scope wins, older rows stay.
"""
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from . import sales

PARAM_FIELDS = ("reserve", "batch", "shelf_life_days", "capacity", "lead_time_days", "cover_days")
SECTOR = {"F&B": "fnb", "Ritel/D2C": "retail", "Software/SaaS": "saas"}
MAX_CAL_DAYS = 400


def plain(x) -> str | None:
    """Decimal -> text without exponent or trailing zeros ('7.000' -> '7'); None stays None."""
    if x is None:
        return None
    d = Decimal(x)
    return format(d.normalize(), "f") if d else "0"


def variants(conn, p) -> list[dict]:
    return conn.execute("SELECT id, key, name FROM product_variants WHERE product_id=%s ORDER BY name", (p,)).fetchall()


def parse_variant(conn, p, raw: str | None) -> tuple[str | None, str | None]:
    """(product_variant_id or None, name). None / 'tanpa' = sales recorded without a variant. Raises ValueError."""
    if raw in (None, "", "tanpa"):
        return None, None
    try:
        vid = str(uuid.UUID(str(raw)))
    except ValueError:
        raise ValueError("Varian tidak dikenal pada produk ini") from None
    r = conn.execute("SELECT id, name FROM product_variants WHERE id=%s AND product_id=%s", (vid, p)).fetchone()
    if not r:
        raise ValueError("Varian tidak dikenal pada produk ini")
    return str(r["id"]), r["name"]


# ---- revisions: the data a result was built from (append-only tables only ever grow) ----------------
def _n(conn, table: str, p, vid, extra: str = "") -> int:
    return conn.execute(f"SELECT count(*) AS n FROM {table} WHERE product_id=%s AND product_variant_id IS NOT DISTINCT FROM %s::uuid {extra}",
                        (p, vid)).fetchone()["n"]


def sales_revision(conn, p, vid) -> int:
    return _n(conn, "transactions", p, vid) + _n(conn, "stock_snapshots", p, vid, "AND stockout")


def plan_revision(conn, p, vid) -> int:
    return (_n(conn, "transactions", p, vid) + _n(conn, "stock_snapshots", p, vid) + _n(conn, "confirmed_supply", p, vid)
            + _n(conn, "usage_metrics", p, vid) + _n(conn, "sector_params", p, vid))


# ---- till vs CSV: one sale must not count twice -----------------------------------------------------
# Owner-changeable rule (T8b): for one product and day, if any till (kasir) transaction exists, that day's CSV/manual
# rows stay stored but are not counted. Days without till data keep CSV. Every sales aggregate filters with COUNTED.
TILL_COUNTED = ("NOT (NOT t.till AND EXISTS (SELECT 1 FROM transactions k WHERE "
                "k.product_id=t.product_id AND k.sold_on=t.sold_on AND k.till))")
# Correction (V1): a row flagged replaces_day is the value of its day (product, variant, day). Non-till rows of a strictly
# older transaction on that day stay stored but are not counted; rows of the same import (same created_at) all count.
REPLACED_COUNTED = ("NOT (NOT t.till AND EXISTS (SELECT 1 FROM transactions r WHERE r.replaces_day AND NOT r.till "
                    "AND r.product_id=t.product_id AND r.sold_on=t.sold_on "
                    "AND r.product_variant_id IS NOT DISTINCT FROM t.product_variant_id AND r.created_at > t.created_at))")
COUNTED = f"{TILL_COUNTED} AND {REPLACED_COUNTED}"


def superseded_days(conn, p) -> list[dict]:
    return conn.execute(f"SELECT t.sold_on AS date, count(*) AS rows, sum(t.units) AS units FROM transactions t WHERE t.product_id=%s "
                        f"AND NOT ({TILL_COUNTED}) GROUP BY 1 ORDER BY 1", (p,)).fetchall()


# ---- calendar ---------------------------------------------------------------------------------------
def data_range(conn, p) -> tuple[date, date] | None:
    r = conn.execute(f"SELECT min(sold_on) AS a, max(sold_on) AS z FROM transactions t WHERE product_id=%s AND {COUNTED}", (p,)).fetchone()
    return (r["a"], r["z"]) if r["a"] else None


def calendar(conn, p, vid, end: date | None = None) -> tuple[list[sales.Day], dict]:
    """Daily calendar of ONE variant (None = no variant) from the product's first sale day to `end` (default: the
    product's last sale day, the data cut-off). A day without a row is missing, never zero."""
    rng = data_range(conn, p)
    if not rng:
        return [], {"first": None, "last": None, "import_ids": []}
    first, last = rng[0], end or rng[1]
    first = max(first, last - timedelta(days=MAX_CAL_DAYS - 1))
    rows = [sales.Sale(day=r["sold_on"], units=r["units"], stockout=r["stockout"], zero_confirmed=r["zero_confirmed"])
            for r in conn.execute(f"SELECT sold_on, units, stockout, zero_confirmed FROM transactions t WHERE product_id=%s "
                                  f"AND product_variant_id IS NOT DISTINCT FROM %s::uuid AND sold_on <= %s AND {COUNTED}", (p, vid, last))]
    rows += [sales.Sale(day=r["d"], units=None, stockout=True)    # an out-of-stock reading censors that day's demand
             for r in conn.execute("SELECT (measured_at AT TIME ZONE 'UTC')::date AS d FROM stock_snapshots WHERE product_id=%s "
                                   "AND product_variant_id IS NOT DISTINCT FROM %s::uuid AND stockout", (p, vid))]
    imports = [str(r["import_id"]) for r in conn.execute(
        f"SELECT DISTINCT import_id FROM transactions t WHERE product_id=%s AND product_variant_id IS NOT DISTINCT FROM %s::uuid AND {COUNTED}", (p, vid))]
    return sales.build_calendar(rows, first, last, variant_id=""), {"first": first, "last": last, "import_ids": sorted(imports)}


def quality(cal: list[sales.Day]) -> dict:
    c = {s.value: 0 for s in sales.DayStatus}
    for d in cal:
        c[d.status.value] += 1
    return c


def demand_values(f: sales.Forecast) -> list[tuple[date, Decimal]]:
    """Forecast values as 2-decimal Decimals: a float like 30.000000000000004 must not become 26 batches."""
    return [(d, Decimal(str(round(v, 2))).quantize(Decimal("0.01"))) for d, v in f.values]


# ---- stock, supply, usage, parameters ---------------------------------------------------------------
def latest_stock(conn, p, vid) -> dict | None:
    return conn.execute("SELECT id, quantity, unit, stockout, import_id, (measured_at AT TIME ZONE 'UTC')::date AS measured_on, created_at "
                        "FROM stock_snapshots WHERE product_id=%s AND product_variant_id IS NOT DISTINCT FROM %s::uuid "
                        "ORDER BY measured_at DESC, created_at DESC, id DESC LIMIT 1", (p, vid)).fetchone()


def stock_history(conn, p, vid) -> list[dict]:
    return conn.execute("SELECT id, quantity, unit, stockout, import_id, (measured_at AT TIME ZONE 'UTC')::date AS measured_on, created_at "
                        "FROM stock_snapshots WHERE product_id=%s AND product_variant_id IS NOT DISTINCT FROM %s::uuid "
                        "ORDER BY measured_at, created_at, id", (p, vid)).fetchall()


def supply_rows(conn, p, vid) -> list[dict]:
    return conn.execute("SELECT id, quantity, unit, zero_confirmed, import_id, (arrives_at AT TIME ZONE 'UTC')::date AS arrives_on, created_at "
                        "FROM confirmed_supply WHERE product_id=%s AND product_variant_id IS NOT DISTINCT FROM %s::uuid "
                        "ORDER BY arrives_at, created_at, id", (p, vid)).fetchall()


def usage_history(conn, p, vid) -> list[dict]:
    return conn.execute("SELECT id, peak_usage, capacity, usage_unit, capacity_unit, measured_on, import_id, created_at "
                        "FROM usage_metrics WHERE product_id=%s AND product_variant_id IS NOT DISTINCT FROM %s::uuid "
                        "ORDER BY measured_on, created_at, id", (p, vid)).fetchall()


def param_rows(conn, p, vid) -> list[dict]:
    return conn.execute("SELECT * FROM sector_params WHERE product_id=%s AND product_variant_id IS NOT DISTINCT FROM %s::uuid "
                        "ORDER BY created_at, id", (p, vid)).fetchall()


def effective_params(conn, p, vid) -> dict | None:
    """The variant's own newest row, else the product-level one."""
    rows = param_rows(conn, p, vid) or (param_rows(conn, p, None) if vid else [])
    return rows[-1] if rows else None


def params_out(r: dict | None) -> dict:
    base = {k: None for k in PARAM_FIELDS}
    if not r:
        return {**base, "id": None, "recorded_at": None, "scope": None}
    return {"id": str(r["id"]), "recorded_at": r["created_at"], "scope": "varian" if r["product_variant_id"] else "produk",
            **{k: (plain(r[k]) if k in ("reserve", "batch", "capacity") else r[k]) for k in PARAM_FIELDS}}


def now_utc() -> datetime:
    return datetime.now(timezone.utc)
