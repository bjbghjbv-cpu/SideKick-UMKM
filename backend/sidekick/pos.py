"""T7c (F15): kasir adapters, bounded retry and reconciliation. Pure code: no database, no network.

Only the local CSV adapter exists. It is a simulation of a till export, not a vendor connection; a real vendor adapter
would subclass PosAdapter and raise PosError(transient=True) for timeouts/5xx and PosError(transient=False) for 4xx.
"""
import time
from collections import defaultdict
from datetime import date
from decimal import Decimal

from . import ingest

STATUS_LABEL = {"csv_generik": "Adapter lokal (simulasi), bukan koneksi vendor"}
MAX_ATTEMPTS = 3
BACKOFF = 0.5          # seconds; doubles per retry (0.5, 1.0): bounded, no unbounded waiting


class PosError(Exception):
    def __init__(self, message: str, transient: bool = False):
        super().__init__(message)
        self.transient, self.attempts = transient, 1


# shortcut: pos_sources.credential is stored as plain text (server-side only, never returned or logged); encrypt it
# (KMS or pgcrypto with a server key) before the first real vendor adapter stores a live till token.
class PosAdapter:
    def fetch(self) -> list[dict]:
        raise NotImplementedError


class CsvKasirAdapter(PosAdapter):
    """Reads a stored CSV export of the till. The credential is accepted (a vendor adapter would send it) and never echoed."""
    def __init__(self, payload: str, credential: str | None = None):
        self.payload, self.credential = payload, credential

    def fetch(self) -> list[dict]:
        try:
            table = ingest.read_table(self.payload.encode("utf-8"), "csv")
        except ingest.IngestError as e:
            raise PosError(str(e)) from None
        if "id_transaksi" not in table[0][1]["__header__"]:
            raise PosError("Ekspor kasir harus punya kolom id_transaksi (ID unik dari kasir).")
        return [r for _, r in table[1:]]


def fetch_with_retry(adapter: PosAdapter, attempts: int = MAX_ATTEMPTS, base: float = BACKOFF, sleep=time.sleep):
    """(records, attempts). Transient errors are retried with doubling waits, permanent ones never."""
    for n in range(1, attempts + 1):
        try:
            return adapter.fetch(), n
        except PosError as e:
            e.attempts = n
            if not e.transient or n == attempts:
                raise
            sleep(base * 2 ** (n - 1))


def redact(msg: str, secret: str | None) -> str:
    return msg.replace(secret, "***") if secret else msg


def prepare(kind: str, records: list[dict]) -> tuple[list[dict], list[dict]]:
    """Prefix each till id with the adapter kind (unique per source) and drop rows without an id."""
    rows, rejects = [], []
    for i, rec in enumerate(records, start=2):
        ext = None if "__error__" in rec else ingest._pick("transaksi", rec, "id_transaksi")
        if ext is None:
            rejects.append({"row": i, "reason": rec.get("__error__") or "ID transaksi dari kasir kosong"})
        else:
            rows.append({**rec, "id_transaksi": f"{kind}:{str(ext).strip()}"})
    return rows, rejects


def _val(units, price) -> Decimal:
    return Decimal(units) * (Decimal(price) if price is not None else 0)


def reconcile(rows: list[ingest.Parsed], stored: list[dict], kind: str) -> dict:
    """Per day: till total vs stored total (count, value = units x price) with the reason of each difference.

    diff = till - stored. Reason values are signed contributions to that diff. beda_nilai changes value, not count.
    """
    days: dict[date, dict] = defaultdict(lambda: {"pos": [0, Decimal(0)], "stored": [0, Decimal(0)], "why": defaultdict(lambda: [0, Decimal(0)])})

    def why(day, reason, v):
        w = days[day]["why"][reason]
        w[0] += 1
        w[1] += v

    first, rejected = {}, 0
    for r in rows:
        if r.status == "ditolak":
            rejected += 1
            continue
        x = r.rec
        v = _val(x["units"], x["unit_price"])
        d = days[x["sold_on"]]
        d["pos"][0] += 1
        d["pos"][1] += v
        if r.status == "duplikat":
            why(x["sold_on"], "duplikat_ditolak", v)
        else:
            first[x["external_id"]] = (x["sold_on"], v)
    have = {}
    for s in stored:
        v = _val(s["units"], s["unit_price"])
        d = days[s["sold_on"]]
        d["stored"][0] += 1
        d["stored"][1] += v
        have[s["external_id"]] = (s["sold_on"], v)
    for ext, (day, v) in first.items():
        if ext not in have or have[ext][0] != day:
            why(day, "hilang", v)
        elif have[ext][1] != v:
            why(day, "beda_nilai", v - have[ext][1])
    for ext, (day, v) in have.items():
        if ext not in first:
            why(day, "tidak_ada_di_kasir", -v)
    out = []
    for day in sorted(days):
        d = days[day]
        out.append({"date": str(day), "pos": {"count": d["pos"][0], "value": ingest._plain(d["pos"][1])},
                    "stored": {"count": d["stored"][0], "value": ingest._plain(d["stored"][1])},
                    "diff_count": d["pos"][0] - d["stored"][0], "diff_value": ingest._plain(d["pos"][1] - d["stored"][1]),
                    "reasons": [{"reason": k, "count": c, "value": ingest._plain(v)} for k, (c, v) in sorted(d["why"].items())]})
    return {"kind": kind, "days": out, "rejected_rows": rejected, "matched": all(not x["reasons"] for x in out)}
