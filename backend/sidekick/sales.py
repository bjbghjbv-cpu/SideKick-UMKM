"""F10/U07: daily calendar, trend, eligible Exponential Smoothing forecast, evaluation."""
from datetime import date, timedelta
from decimal import Decimal
from enum import Enum

from pydantic import BaseModel

MIN_DAYS = 30
HW_MIN_DAYS = 28          # two full weeks of a weekly pattern before a seasonal fit is trusted
HORIZON = 7               # the owner-facing forecast is always the next 7 local days
MAX_STALE_DAYS = 7        # older data than this (last sale before today-7) gives no forecast
SPIKE_RATIO = 1.25        # a weekday's recent average must reach this multiple of the daily mean
METHOD = "Exponential Smoothing (Holt, tren teredam)"   # fallback and what older stored forecasts say
METHOD_HW = "Exponential Smoothing (Holt-Winters, pola mingguan)"
WEEKDAYS = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]
_BLN = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"]


def tgl(d: date) -> str:
    return f"{d.day} {_BLN[d.month - 1]} {d.year}"


class DayStatus(str, Enum):
    SOLD = "terjual"
    ZERO = "nol terkonfirmasi"
    STOCKOUT = "stok habis"  # demand censored by supply
    MISSING = "hilang"  # not reconciled; never treated as zero


class Sale(BaseModel):
    day: date
    units: Decimal | None = None
    variant_id: str = ""  # a calendar covers exactly one variant/package
    stockout: bool = False
    zero_confirmed: bool = False


class Day(BaseModel):
    day: date
    status: DayStatus
    units: Decimal | None = None


def build_calendar(sales: list[Sale], start: date, end: date, *, variant_id: str) -> list[Day]:
    by_day: dict[date, list[Sale]] = {}
    for s in sales:
        if s.variant_id == variant_id:
            by_day.setdefault(s.day, []).append(s)
    out = []
    for i in range((end - start).days + 1):
        d = start + timedelta(days=i)
        rows = by_day.get(d, [])
        known = [r.units for r in rows if r.units is not None]
        total = sum(known, Decimal(0)) if known else None
        if any(r.stockout for r in rows):  # demand censored by supply, even without units
            out.append(Day(day=d, status=DayStatus.STOCKOUT, units=total))
        elif not rows or len(known) < len(rows):
            out.append(Day(day=d, status=DayStatus.MISSING))
        elif total == 0:  # an unconfirmed zero is a gap, not an observation
            confirmed = any(r.zero_confirmed for r in rows)
            out.append(Day(day=d, status=DayStatus.ZERO if confirmed else DayStatus.MISSING,
                           units=total if confirmed else None))
        else:
            out.append(Day(day=d, status=DayStatus.SOLD, units=total))
    return out


class Trend(BaseModel):
    current: tuple[date, date]
    previous: tuple[date, date]
    current_units: Decimal
    previous_units: Decimal
    unit: str
    change_units: Decimal
    change_pct: Decimal | None  # None when base is zero: show the unit change
    missing_days: int
    stockout_days: int
    complete: bool  # False: percentage rests on gaps or censored days; do not show it clean


def trend(cal: list[Day], window: int, unit: str) -> Trend:
    """Two equal periods ending at the last calendar day. Needs 2*window days."""
    if len(cal) < 2 * window:
        raise ValueError("kalender kurang dari dua periode setara")
    cur, prev = cal[-window:], cal[-2 * window:-window]
    s = lambda p: sum((d.units or Decimal(0) for d in p), Decimal(0))
    c, p = s(cur), s(prev)
    bad = cur + prev
    return Trend(current=(cur[0].day, cur[-1].day), previous=(prev[0].day, prev[-1].day),
                 current_units=c, previous_units=p, unit=unit, change_units=c - p,
                 change_pct=None if p == 0 else (c - p) / p * 100,
                 missing_days=sum(d.status == DayStatus.MISSING for d in bad),
                 stockout_days=sum(d.status == DayStatus.STOCKOUT for d in bad),
                 complete=all(d.status in (DayStatus.SOLD, DayStatus.ZERO) for d in bad))


class Forecast(BaseModel):
    available: bool
    reason: str | None = None
    cutoff: date | None
    horizon: int
    unit: str
    method: str = METHOD
    eligible_days: int
    run_start: date | None = None
    values: list[tuple[date, float]] = []
    note: str | None = None
    summary: dict | None = None


def eligible_run(cal: list[Day]) -> list[Day]:
    """Trailing consecutive days that are sold or confirmed zero; restarts after any interruption."""
    run: list[Day] = []
    for d in reversed(cal):
        if d.status not in (DayStatus.SOLD, DayStatus.ZERO):
            break
        run.append(d)
    return run[::-1]


def forecast(cal: list[Day], horizon: int, unit: str) -> Forecast:
    """Independent of any chart window (e.g. 7-day filter)."""
    cutoff = cal[-1].day if cal else None
    run = eligible_run(cal)
    base = dict(cutoff=cutoff, horizon=horizon, unit=unit, eligible_days=len(run))
    if not cal:
        return Forecast(available=False, reason="Kalender penjualan kosong.", **base)
    if len(run) < MIN_DAYS:
        return Forecast(available=False, run_start=run[0].day if run else None, reason=_gap_reason(cal, run), **base)
    y = [float(d.units) for d in run]
    vals, method = _fit(y, horizon)
    return Forecast(available=True, run_start=run[0].day, method=method,
                    values=[(cutoff + timedelta(days=i + 1), v) for i, v in enumerate(vals)], **base)


def _gap_reason(cal: list[Day], run: list[Day]) -> str:
    """Name the date that breaks the run so the owner knows what to fill in. A missing day is never filled with zero."""
    if len(run) < len(cal):
        gap = cal[-1 - len(run)]
        window = cal[-MIN_DAYS:]
        others = [d for d in window if d.status not in (DayStatus.SOLD, DayStatus.ZERO) and d.day != gap.day]
        what = (f"Lengkapi penjualan tanggal {tgl(gap.day)}" if gap.status == DayStatus.MISSING
                else f"Tanggal {tgl(gap.day)} ditandai stok habis; lengkapi atau konfirmasi penjualannya")
        more = f" (dan {len(others)} tanggal kosong lain sejak {tgl(window[0].day)})" if others else ""
        return f"{what}{more}. Perlu {MIN_DAYS} hari lengkap berurutan sampai tanggal penjualan terakhir {tgl(cal[-1].day)}."
    first = run[0].day
    return (f"Baru {len(run)} hari lengkap berurutan sejak {tgl(first)}; perlu minimal {MIN_DAYS}. "
            f"Tambahkan penjualan sebelum {tgl(first)}.")


def _fit(y: list[float], horizon: int) -> tuple[list[float], str]:
    """Holt-Winters (weekly) when there is enough history and the series varies; otherwise the plain damped Holt."""
    import warnings

    import numpy as np
    from statsmodels.tsa.holtwinters import ExponentialSmoothing
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        if len(y) >= HW_MIN_DAYS and np.ptp(y) > 0:
            try:
                got = ExponentialSmoothing(y, trend="add", damped_trend=True, seasonal="add", seasonal_periods=7,
                                           initialization_method="estimated").fit().forecast(horizon)
                if np.all(np.isfinite(got)):
                    return [max(0.0, float(v)) for v in got], METHOD_HW
            except Exception:  # noqa: BLE001  any failed fit falls back to Holt
                pass
        fit = ExponentialSmoothing(y, trend="add", damped_trend=True, initialization_method="estimated").fit()
    return [max(0.0, float(v)) for v in fit.forecast(horizon)], METHOD


def forecast_week(cal: list[Day], unit: str, today: date) -> Forecast:
    """Exactly T+1..T+7 for the owner, or unavailable with the dates to fill in. `today` is the business's local day."""
    if not cal:
        return Forecast(available=False, reason="Kalender penjualan kosong.", cutoff=None, horizon=HORIZON, unit=unit, eligible_days=0)
    last = cal[-1].day
    lag = (today - last).days
    if lag < 0 or lag > MAX_STALE_DAYS:
        reason = ("Ada penjualan bertanggal setelah hari ini; periksa tanggalnya." if lag < 0 else
                  f"Penjualan terakhir tercatat {tgl(last)}. Lengkapi penjualan {tgl(last + timedelta(days=1))} "
                  f"sampai {tgl(today - timedelta(days=1))} agar prediksi 7 hari ke depan bisa dibuat.")
        return Forecast(available=False, reason=reason, cutoff=last, horizon=HORIZON, unit=unit, eligible_days=len(eligible_run(cal)))
    f = forecast(cal, lag + HORIZON, unit)
    if not f.available:
        return f.model_copy(update={"horizon": HORIZON})
    vals = [(d, v) for d, v in f.values if d > today]
    gap_note = (f"Penjualan {tgl(last + timedelta(days=1))}–{tgl(today - timedelta(days=1))} belum tercatat; "
                "prediksi dihitung dari data sampai " + tgl(last) + "." if lag >= 2 else None)
    dec = [(d, Decimal(str(round(v, 2))).quantize(Decimal("0.01"))) for d, v in vals]
    return f.model_copy(update={"horizon": HORIZON, "values": vals, "note": gap_note, "summary": summarize(cal, dec)})


def summarize(cal: list[Day], vals: list[tuple[date, Decimal]]) -> dict:
    """Backend-computed facts about the 7 forecast values: total, peak, change against the last 7 calendar days, spike hint."""
    last = cal[-1].day
    total = sum((v for _, v in vals), Decimal(0))
    pk_day, pk_units = max(vals, key=lambda x: (x[1], -x[0].toordinal()))   # ties: earliest day
    base = cal[-7:]
    ok = [d for d in base if d.status in (DayStatus.SOLD, DayStatus.ZERO)]
    complete, base_units = len(ok) == 7, sum((d.units for d in ok), Decimal(0))
    out = {"period": {"from": str(vals[0][0]), "to": str(vals[-1][0])}, "total": str(total),
           "peak": {"date": str(pk_day), "units": str(pk_units), "weekday": WEEKDAYS[pk_day.weekday()]},
           "last_sale_date": str(last),
           "baseline": {"from": str(base[0].day), "to": str(last), "units": format(base_units.normalize(), "f") if base_units else "0",
                        "complete": complete, "missing_days": 7 - len(ok)},
           "change_units": None, "change_pct": None, "baseline_note": None, "spike": None, "suggestion": None}
    if complete:
        out["change_units"] = str(total - base_units)
        if base_units > 0:
            out["change_pct"] = str(round((total - base_units) / base_units * 100, 1))
        else:
            out["baseline_note"] = "Pembanding nol: lihat selisih unit"
    else:
        out["baseline_note"] = f"Pembanding belum lengkap: {7 - len(ok)} hari kosong"
    # spike only with historical basis: the last 4 occurrences of the peak weekday inside the last 28 run days
    run = eligible_run(cal)[-HW_MIN_DAYS:]
    if len(run) == HW_MIN_DAYS:
        mean = sum((d.units for d in run), Decimal(0)) / HW_MIN_DAYS
        same = [d.units for d in run if d.day.weekday() == pk_day.weekday()]
        avg = sum(same, Decimal(0)) / len(same)
        hits = sum(u > mean for u in same)
        if mean > 0 and avg >= Decimal(str(SPIKE_RATIO)) * mean and hits >= 3:
            name, h = WEEKDAYS[pk_day.weekday()], f"{hits} dari {len(same)}"
            out["spike"] = {"weekday": name, "ratio": round(float(avg / mean), 2), "hits": h}
            out["suggestion"] = (f"Periksa kesiapan tim untuk {name}, {tgl(pk_day)} karena penjualan pada {h} {name} terakhir "
                                 "lebih tinggi dari rata-rata harian.")
    return out


class Evaluation(BaseModel):
    n: int
    mape: float | None  # positive actuals only, percent
    mae: float  # includes zero days
    baseline_mae: float
    baseline_mape: float | None


def evaluate(actual: list[float], predicted: list[float], last_observed: float) -> Evaluation:
    """Baseline repeats the last observed value before the evaluated period."""
    if len(actual) != len(predicted) or not actual:
        raise ValueError("panjang aktual dan prediksi harus sama dan tidak kosong")
    def mape(pred):
        pos = [(a, p) for a, p in zip(actual, pred) if a > 0]
        return sum(abs(a - p) / a for a, p in pos) / len(pos) * 100 if pos else None
    def mae(pred):
        return sum(abs(a - p) for a, p in zip(actual, pred)) / len(actual)
    base = [last_observed] * len(actual)
    return Evaluation(n=len(actual), mape=mape(predicted), mae=mae(predicted),
                      baseline_mae=mae(base), baseline_mape=mape(base))
