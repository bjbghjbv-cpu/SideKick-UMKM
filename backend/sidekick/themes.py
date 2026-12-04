"""F09/U04/U06: unique review counting per theme and role."""
from collections import Counter, defaultdict
from datetime import date

from pydantic import BaseModel, model_validator


class ReviewItem(BaseModel):
    source: str  # ids are only unique within one source
    source_id: str | None = None
    import_ref: str | None = None
    role: str  # e.g. "pelanggan", "calon pembeli"
    day: date
    themes: list[str]
    quote: str = ""

    @model_validator(mode="after")
    def _needs_key(self):
        if not (self.source_id or self.import_ref):
            raise ValueError("ulasan butuh source_id atau import_ref")
        return self


class ThemeCounts(BaseModel):
    period: tuple[date, date]
    unique_total: int
    duplicates_dropped: int
    by_role: dict[str, dict[str, int]]  # role -> theme -> unique reviews
    role_totals: dict[str, int]
    totals: dict[str, int]  # theme -> unique reviews, all roles


def count_themes(reviews: list[ReviewItem], start: date, end: date) -> ThemeCounts:
    seen_ids: set[tuple[str, str]] = set()
    seen_refs: set[str] = set()
    dup = unique = 0
    by_role: dict[str, Counter] = defaultdict(Counter)
    totals: Counter = Counter()
    roles: Counter = Counter()
    for r in reviews:
        if not start <= r.day <= end:
            continue
        sid = (r.source, r.source_id) if r.source_id else None
        if (sid and sid in seen_ids) or (r.import_ref and r.import_ref in seen_refs):  # similar text under other ids is kept
            dup += 1
            continue
        if sid:
            seen_ids.add(sid)
        if r.import_ref:
            seen_refs.add(r.import_ref)
        unique += 1
        roles[r.role] += 1
        for t in set(r.themes):  # once per theme per review
            by_role[r.role][t] += 1
            totals[t] += 1
    return ThemeCounts(period=(start, end), unique_total=unique, duplicates_dropped=dup,
                       by_role={k: dict(v) for k, v in by_role.items()}, role_totals=dict(roles),
                       totals=dict(totals))


def main_complaint_supported(counts: ThemeCounts, theme: str, min_count: int = 3) -> tuple[bool, str]:
    # min_count=3 is an assumption, not from the PRD (see docs/CHECKPOINT.md)
    """A 'main complaint' claim needs the strictly highest unique count and >= min_count."""
    n = counts.totals.get(theme, 0)
    rivals = {t: c for t, c in counts.totals.items() if t != theme and c >= n}
    lead = max(rivals, key=rivals.get) if rivals else None
    if lead:
        return False, f"'{theme}' {n} ulasan unik, tidak tertinggi: '{lead}' {rivals[lead]}."
    if n < min_count:
        return False, f"'{theme}' hanya {n} ulasan unik (minimum {min_count})."
    return True, f"'{theme}' tertinggi dengan {n} ulasan unik dari {counts.unique_total}."
