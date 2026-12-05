"""Role contracts shared by every provider mode (live, personal, fixture).

Market Research Agent and Customer Simulation Agent (cohort, initial reaction, interview).
Output is validated strictly; anything invalid raises ContractError and never reaches results.
"""
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, field_validator

from .contracts import Attitude

log = logging.getLogger("sidekick.review")

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class ContractError(ValueError):
    """Model/provider output broke the role contract. `.problems` are safe, field-level messages."""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("; ".join(problems))


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Out(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---- inputs (what export emits and providers receive) ----------------------------------------
class VersionIn(_In):
    version_id: str
    name: str
    description: str
    industry: str
    price: str
    currency: str
    unit: str
    target: str
    region: str | None = None  # service area / market ("Bandung", "Indonesia; UMKM warung"); optional


class CompetitorRef(_In):
    evidence_id: str
    name: str
    url: str
    price: str | None = None  # None: the page did not prove a price
    currency: str
    product_name: str | None = None
    kind: str | None = None
    claims: list[dict[str, str]] = []  # supported quotes only: [{field, quote}]
    size: str | None = None
    unit: str | None = None
    benefit: str | None = None


class MarketResearchInput(_In):
    role: str = "market_research"
    version: VersionIn
    max_offers: int = 8
    scope: Literal["area", "wide"] = "area"   # U1: "wide" = the surrounding city/regency, asked by the owner


class BuyerContext(_In):
    """All a cohort is formed from: who buys, never what is sold (a persona outlives the product text of its first version)."""
    industry: str
    target: str
    region: str | None = None


class CohortInput(_In):
    role: str = "cohort"
    version: VersionIn  # for fixture providers only; the live prompt gets `buyer` (see providers.form_cohort)
    buyer: BuyerContext
    count: int
    existing_labels: list[str] = []


class PersonaRef(_In):
    persona_id: str
    profile: dict[str, Any]


class ReactionInput(_In):
    role: str = "customer_simulation_reaction"
    version: VersionIn
    persona: PersonaRef
    competitors: list[CompetitorRef]


class ChatTurn(_In):
    role: str
    content: str


class InterviewInput(_In):
    role: str = "customer_simulation_interview"
    version: VersionIn
    persona: PersonaRef
    initial_reaction: dict[str, Any]
    competitors: list[CompetitorRef]
    history: list[ChatTurn]
    message: str


# ---- outputs ---------------------------------------------------------------------------------
class OfferOut(_Out):
    name: Text
    url: Text
    accessed_at: datetime
    price: Decimal = Field(ge=0, max_digits=14, decimal_places=2)
    currency: Text = "IDR"
    size: Decimal | None = Field(default=None, gt=0)
    unit: str | None = None
    benefit: str | None = None
    snippet: str | None = None

    @field_validator("url")
    @classmethod
    def _url(cls, v: str) -> str:
        p = urlsplit(v)
        if p.scheme not in ("http", "https") or not p.netloc or " " in v:
            raise ValueError("harus URL http(s) yang valid")
        return v

    @field_validator("accessed_at")
    @classmethod
    def _when(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            raise ValueError("tanggal akses wajib memuat zona waktu")
        if v > datetime.now(timezone.utc) + timedelta(minutes=5):
            raise ValueError("tanggal akses tidak boleh di masa depan")
        return v


class MarketResearchOutput(_Out):
    offers: list[OfferOut]
    limitations: str | None = None
    unavailable_reason: str | None = None
    rejected: list[str] = []  # set by validate_research only: offers dropped for a failed citation check


class PersonaProfile(_Out):
    label: Text
    age: int | None = Field(default=None, ge=10, le=100)
    occupation: Text
    budget: Text
    habits: Text
    needs: Text


class CohortOutput(_Out):
    personas: list[PersonaProfile]


class ReactionOutput(_Out):
    persona_id: Text
    attitude: Attitude
    reason: Text
    evidence_ids: list[str] = []
    quote: str | None = None
    assumption: str | None = None


class InterviewOutput(_Out):
    persona_id: Text
    reply: Text
    evidence_ids: list[str] = []


# ---- validation ------------------------------------------------------------------------------
def parse_json(raw: str | dict | list) -> Any:
    if not isinstance(raw, str):
        return raw
    s = raw.strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", s, re.S)
    try:
        return json.loads(m.group(1) if m else s)
    except json.JSONDecodeError as e:
        raise ContractError([f"keluaran bukan JSON yang valid ({e.msg})"]) from None


IDENTITY_KEYS = ("version_id", "version_no", "product_id", "business_id")


def _clean(raw, version_id: str | None = None):
    """Parse model output and drop harmless identity keys (top level only); other unknown fields still fail validation."""
    data = parse_json(raw)
    if isinstance(data, dict):
        data = dict(data)  # never mutate the caller's object
        dropped = {k: data.pop(k) for k in IDENTITY_KEYS if k in data}
        if dropped:
            bad = version_id is not None and "version_id" in dropped and str(dropped["version_id"]) != str(version_id)
            log.warning("model output carried identity fields %s (ignored)%s", sorted(dropped),
                        "; its version_id differs from the request context" if bad else "")
    return data


def _parse(model: type[BaseModel], raw) -> Any:
    try:
        return model.model_validate(_clean(raw))
    except ValidationError as e:
        raise ContractError([f"{'.'.join(str(x) for x in err['loc']) or 'isi'}: {err['msg']}"
                             for err in e.errors()]) from None


def _ws(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _price_in(snippet: str, price: Decimal) -> bool:
    """The stated price must be a whole number in the snippet ('Rp50.000' has 50000, not 150000)."""
    want = {str(int(price))} if price == price.to_integral_value() else {f"{price:.2f}".replace(".", ""),
                                                                           f"{price.normalize():f}".replace(".", "")}
    found = set()
    for tok in re.findall(r"\d[\d.,]*\d|\d", snippet):
        found.add(re.sub(r"[.,]", "", tok))
        m = re.fullmatch(r"(.*\d)[.,]\d{1,2}", tok)  # trailing decimals: '50.000,00'
        if m:
            found.add(re.sub(r"[.,]", "", m.group(1)))
    return bool(want & found)


def validate_research(raw, max_offers: int = 8, allowed_urls: set[str] | None = None,
                      sources: dict[str, str] | None = None, require_snippet: bool = False) -> MarketResearchOutput:
    """`sources` (live): url -> returned page content. Each offer then needs a snippet that is a
    whitespace-normalized substring of its own page and that contains the stated price; an offer that
    fails is dropped with a reason (kept in `.rejected`), valid ones stay. `require_snippet` (personal
    import) only demands a non-empty snippet: the owner's link is recorded, not checked by the system."""
    out = _parse(MarketResearchOutput, raw)
    problems = []
    if not out.offers and not (out.unavailable_reason or "").strip():
        problems.append("tanpa pembanding wajib menyertakan unavailable_reason")
    if len(out.offers) > max_offers:
        problems.append(f"pembanding melebihi batas {max_offers}")
    if allowed_urls is not None:  # live: offers may only cite pages the search really returned
        problems += [f"url tidak berasal dari hasil pencarian: {o.url}" for o in out.offers
                     if o.url not in allowed_urls]
    if require_snippet:
        problems += [f"{o.name}: cuplikan wajib diisi (kutipan teks dari halaman sumber)" for o in out.offers
                     if not _ws(o.snippet or "")]
    if problems:
        raise ContractError(problems)
    kept, rejected = [], []
    for o in out.offers:
        sn, why = _ws(o.snippet or ""), None
        if sources is not None:
            if not sn:
                why = "tanpa cuplikan dari halaman"
            elif sn not in _ws(sources.get(o.url, "")):
                why = "cuplikan tidak ditemukan pada halaman hasil pencarian"
            elif not _price_in(sn, o.price):
                why = f"harga {o.price:f} tidak tertulis pada cuplikan"
        (rejected.append(f"{o.name}: ditolak, {why}") if why else kept.append(o))
    reason = out.unavailable_reason
    if not kept and rejected and not (reason or "").strip():
        reason = "Semua pembanding ditolak karena kutipannya tidak cocok dengan halaman sumber."
    return out.model_copy(update={"offers": kept, "rejected": rejected, "unavailable_reason": reason})


def leak_terms(name: str) -> list[str]:
    """What a reusable persona profile must not repeat: the product name. (A price-like figure can be a legitimate
    budget, so prices are kept out by the prompt, not by a word match.) shortcut: whole-name match only; a paraphrase
    of the product passes, a very short name (< 6 chars) is not checked because it would also match plain words."""
    n = name.strip().lower()
    return [n] if len(n) >= 6 else []


def validate_cohort(raw, count: int, forbidden: list[str] = ()) -> CohortOutput:
    out = _parse(CohortOutput, raw)
    if len(out.personas) != count:
        raise ContractError([f"jumlah persona harus {count}, diterima {len(out.personas)}"])
    for pe in out.personas:  # a profile is reused by every later version: buyer attributes only
        text = " ".join(str(x) for x in pe.model_dump().values()).lower()
        hit = next((t for t in forbidden if t and t in text), None)
        if hit:
            raise ContractError([f"profil persona {pe.label} menyebut produk ('{hit}'); "
                                 "profil hanya memuat atribut pembeli"])
    return out


def _check_ids(persona_id: str, expected: str, evidence_ids: list[str], valid_evidence: set[str],
               cohort_ids: set[str]) -> list[str]:
    problems = []
    bad_ev = [e for e in dict.fromkeys(evidence_ids) if e not in valid_evidence]
    if persona_id not in cohort_ids:
        problems.append("persona_id bukan bagian dari cohort produk ini")
    elif persona_id != expected:
        problems.append("persona_id bukan persona yang diminta")
    if bad_ev:
        problems.append(f"{len(bad_ev)} evidence_id tidak ada untuk produk/versi ini")
    if problems:  # raw ids go to the log only; the owner sees plain text
        log.warning("model output rejected: persona=%s expected=%s unknown_evidence=%s", persona_id, expected, bad_ev)
    return problems


def validate_reaction(raw, *, expected_persona: str, cohort_ids: set[str], valid_evidence: set[str]) -> ReactionOutput:
    out = _parse(ReactionOutput, raw)
    problems = _check_ids(out.persona_id, expected_persona, out.evidence_ids, valid_evidence, cohort_ids)
    if problems:
        raise ContractError(problems)
    return out.model_copy(update={"evidence_ids": list(dict.fromkeys(out.evidence_ids))})


def validate_interview(raw, *, expected_persona: str, cohort_ids: set[str], valid_evidence: set[str]) -> InterviewOutput:
    out = _parse(InterviewOutput, raw)
    problems = _check_ids(out.persona_id, expected_persona, out.evidence_ids, valid_evidence, cohort_ids)
    if problems:
        raise ContractError(problems)
    return out.model_copy(update={"evidence_ids": list(dict.fromkeys(out.evidence_ids))})
