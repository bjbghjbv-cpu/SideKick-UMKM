"""S1: what the backend, not the model, states in a consultation reply.

Numbers (persona attitude counts, verified competitor count, active price) come from structured data and are
inserted by the backend. The model writes interpretation only; a number it states that contradicts these is flagged
(never fails the answer). Quotes are the ORIGINAL text of a ref, resolved by refs.resolve, never the model's copy.
"""
import re
from decimal import Decimal

from . import review_core as rc
from . import store

ATT = ("Menolak", "Ragu", "Tertarik")
_UNITS = r"per\s+(?:pcs|unit|porsi|buah|kg|gram|botol|kantong|bungkus|paket|bulan)"
_CMP = r"lebih|melebihi|mahal|murah|di atas|di bawah|terlalu|tidak sebanding|sama dengan"


def rp(x) -> str:
    return "Rp" + f"{Decimal(str(x)):,.0f}".replace(",", ".")


def backend_facts(conn, v: dict) -> list[dict]:
    """Active-version price, persona attitude counts of the CURRENT run, verified competitor count of that run."""
    out = [{"key": "harga", "label": "Harga versi aktif", "value": f"{rp(v['price'])} / {v['unit']}", "origin": None,
            "source": None}]
    run = rc.current_run(conn, v["id"])   # the current analysis run of THIS content (never an older one)
    if run:
        rx = [r for r in store.reactions_of(conn, run["id"]) if r["status"] == "ok"]
        counts = {a: sum(1 for r in rx if r["attitude"] == a) for a in ATT}
        out.append({"key": "persona", "label": f"Reaksi persona ({len(rx)} dinilai)",
                    "value": ", ".join(f"{a}: {counts[a]}" for a in ATT),
                    "origin": rx[0]["origin"] if rx else "Simulasi AI", "source": None})
        comps = store.competitors(conn, run["id"])
        out.append({"key": "pembanding", "label": "Pembanding terverifikasi",
                    "value": f"{len(comps)} pembanding" if comps else "0 pembanding: harga pasar belum dapat dibandingkan",
                    "origin": "Data Aktual" if comps else None, "source": None})
    return out


def _amounts(text: str) -> set[int]:
    return {int(re.sub(r"\D", "", m)) for m in re.findall(r"\d[\d.,]*\d|\d", text) if re.sub(r"\D", "", m)}


def check_answer(answer: str, facts: list[dict], evidence_texts: list[str]) -> list[dict]:
    """Corrections for numbers/comparisons in the model's prose that contradict backend data. Heuristic (regex)."""
    f = {x["key"]: x for x in facts}
    out, seen = [], set()

    def add(kind, snippet, backend, new=None):
        # new: the backend value that replaces `snippet` in place; None drops the whole sentence `snippet`
        if (kind, snippet) not in seen:
            seen.add((kind, snippet))
            out.append({"kind": kind, "text": snippet.strip()[:160], "backend": backend, "span": snippet, "new": new})
    if "persona" in f:
        counts = dict(p.split(": ") for p in f["persona"]["value"].split(", "))
        for a in ATT:
            for m in re.finditer(rf"\b{a}\b\s*[:=]?\s*(\d+)|(\d+)\s+(?:dari\s+\d+\s+)?persona\s+{a.lower()}", answer, re.I):
                n = m.group(1) or m.group(2)
                if n != counts[a]:
                    add("angka", m.group(0), f"{a}: {counts[a]}", f"{a}: {counts[a]}")
    if "pembanding" in f:
        n = f["pembanding"]["value"].split()[0]
        for m in re.finditer(r"jumlah_pembanding\s*[:=]?\s*(\d+)|(\d+)\s+pembanding", answer, re.I):
            if (m.group(1) or m.group(2)) != n:
                add("angka", m.group(0), f"pembanding terverifikasi: {n}", f"pembanding terverifikasi: {n}")
    allowed = {int(Decimal(re.search(r"\d[\d.]*", f["harga"]["value"].replace(".", "")).group(0)))} if "harga" in f else set()
    for t in evidence_texts:
        allowed |= _amounts(t)
    for sent in re.split(r"(?<=[.!?])\s+|\n", answer):
        if re.search(r"\bharga\b", sent, re.I):
            for m in re.finditer(r"Rp\s*([\d.]+)", sent):
                val = int(re.sub(r"\D", "", m.group(1)) or 0)
                if val not in allowed and "harga" in f:
                    add("angka", sent, f"harga versi aktif {f['harga']['value']}")
        if re.search(r"per\s+hari", sent, re.I) and re.search(_UNITS, sent, re.I) and re.search(_CMP, sent, re.I):
            add("perbandingan_tidak_sah", sent, "Anggaran per hari tidak dapat dibandingkan dengan harga per satuan "
                                                 "tanpa jumlah pembelian.")
    return out


def apply(answer: str, corrections: list[dict]) -> str:
    """The answer with contradicting numbers replaced by the backend's (or the sentence dropped); original stays in meta."""
    for c in corrections:
        answer = answer.replace(c["span"], c["new"] if c["new"] is not None else "")
    return re.sub(r"[ ]{2,}", " ", answer).strip()


def note(corrections: list[dict], dropped: int) -> str:
    lines = []
    if corrections:
        lines.append("Angka disesuaikan dengan data sistem.")
    if dropped:
        lines.append(f"{dropped} rujukan model dibuang karena tidak ada, milik data lain, atau sudah usang.")
    return ("\n\n" + " ".join(lines)) if lines else ""
