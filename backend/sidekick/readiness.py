"""F07/U05: deterministic readiness status."""
from datetime import datetime

from pydantic import BaseModel

from .contracts import (CriticVerdict, Origin, OwnerCriteria, ProductVersion,
                        Readiness, RealWorldTest, Review)


class Assessment(BaseModel):
    status: Readiness
    reasons: list[str] = []
    missing: list[str] = []


def meets(c: OwnerCriteria, t: RealWorldTest) -> bool:
    return (t.interested <= t.participants and t.participants >= c.min_participants
            and t.interested >= c.min_interested_share * t.participants)


def _label(t: RealWorldTest) -> str:  # people read this: never the internal id
    return f"Uji nyata ({t.interested} dari {t.participants} tertarik, {t.observed_at:%Y-%m-%d})"


def assess(version: ProductVersion, assessed_at: datetime, *, concept_ready: bool,
           criteria: OwnerCriteria | None = None, tests: list[RealWorldTest] = (),
           review: Review | None = None) -> Assessment:
    """concept_ready: concept clear and hypothesis testable (judged upstream).
    Simulation alone caps at Siap Uji Pasar Terbatas."""
    if not concept_ready:
        return Assessment(status=Readiness.REVISI,
                          reasons=["Konsep belum cukup jelas atau ada keberatan penting."])
    reasons = ["Dukungan simulasi hanya membuka uji pasar terbatas."]
    missing: list[str] = []
    vid = version.version_id

    # PRD: criteria recorded before the ASSESSMENT; they need not predate the test. The approving review
    # must have completed after them (checked below), so criteria changed after a review need a new review.
    ok_criteria = (criteria is not None and criteria.version_id == vid
                   and criteria.recorded_at <= assessed_at)
    if not ok_criteria:
        missing.append("Kriteria pemilik untuk versi ini, tercatat sebelum penilaian")
    good = []
    if ok_criteria:
        for t in tests:
            if t.version_id != vid:
                reasons.append(f"{_label(t)} milik versi lain, tidak dihitung.")
            elif t.origin != Origin.DATA_AKTUAL:
                reasons.append(f"{_label(t)} berasal dari {t.origin.value}, tidak dihitung.")
            elif t.observed_at > assessed_at:
                reasons.append(f"{_label(t)} diamati setelah penilaian, tidak dihitung.")
            elif not meets(criteria, t):
                reasons.append(f"{_label(t)} belum memenuhi kriteria pemilik.")
            else:
                good.append(t)
    ok_review = (review is not None and review.version_id == vid and review.completed_at is not None
                 and review.verdict == CriticVerdict.TERKONFIRMASI and review.completed_at <= assessed_at)
    stale_review = ok_review and ok_criteria and criteria.recorded_at > review.completed_at
    if stale_review:
        ok_review = False
        reasons.append("Kriteria pemilik diubah setelah tinjauan selesai; diperlukan tinjauan baru.")
    if ok_review:  # a review finished before a test existed cannot approve it
        late = [t for t in good if t.observed_at > review.completed_at]
        good = [t for t in good if t.observed_at <= review.completed_at]
        reasons += [f"{_label(t)} diamati setelah tinjauan selesai, belum disetujui." for t in late]
    if not good:
        missing.append("Uji nyata (Data Aktual) pada versi ini yang memenuhi kriteria pemilik")
    if not ok_review:
        missing.append("Tinjauan selesai (setelah uji diamati dan kriteria tercatat) yang menyetujui dasar klaim pada versi ini")

    if not missing:
        return Assessment(status=Readiness.DILUNCURKAN,
                          reasons=[f"{_label(t)} memenuhi kriteria pemilik." for t in good])
    return Assessment(status=Readiness.UJI_TERBATAS, reasons=reasons, missing=missing)
