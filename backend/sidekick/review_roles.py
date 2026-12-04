"""Role contracts for T4a: Reporting Agent, Critic Agent, Chatbot Konsultasi Bisnis (every provider mode).

Same discipline as roles.py: strict validation, anything invalid raises ContractError and is never stored.
A claim cites typed refs; a claim without support must say so (supported=False + a note).
"""
import logging
from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .contracts import CriticVerdict, Readiness
from .roles import ContractError, _parse, parse_json  # noqa: F401  (re-exported for callers)

log = logging.getLogger("sidekick.review")
# Identity of the request context is never taken from the model: these keys are dropped from model output before
# validation (the model sees them in `version` and may echo them). The target version always comes from the run.
IDENTITY_KEYS = ("version_id", "version_no", "product_id", "business_id")

REF_TYPES = ("pesaing", "reaksi", "pesan", "hipotesis", "uji_nyata", "kriteria", "hitungan", "ulasan", "skenario", "prakiraan",
             "rencana")
RefType = Literal["pesaing", "reaksi", "pesan", "hipotesis", "uji_nyata", "kriteria", "hitungan", "ulasan", "skenario", "prakiraan",
                  "rencana"]
PRODUCT_SCOPED = ("ulasan", "skenario", "prakiraan", "rencana")   # bound to the product, not to one version
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=3000)]


class _Out(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RefOut(_Out):
    type: RefType
    id: str
    quote: str | None = None  # must be an exact piece of the ORIGINAL text; checked in Python


class PersonaCount(_Out):
    attitude: Literal["Tertarik", "Ragu", "Menolak"]
    n: int = Field(ge=0)
    of: int = Field(ge=1)


class Claim(_Out):
    claim_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
    text: Text
    kind: Literal["umum", "keluhan_utama", "persona"] = "umum"
    theme: str | None = None
    period: tuple[date, date] | None = None
    persona_count: PersonaCount | None = None
    refs: list[RefOut] = []
    figures: dict[str, str | int] = {}   # interpretation of a scenario/plan: name -> number quoted, checked against the stored result
    supported: bool = True
    support_note: str | None = None
    # Set only by the Critic step on a published claim: `text` stays the original wording, `correction` is the
    # Critic's, `lowered` marks the lowered confidence. Stripped from model output when a draft is stored.
    original_text: str | None = None
    reason: str | None = None
    correction: str | None = None
    lowered: bool = False

    @model_validator(mode="after")
    def _support(self):
        if self.supported and not self.refs:
            raise ValueError(f"klaim {self.claim_id} tanpa rujukan harus ditandai supported=false")
        if not self.supported and not (self.support_note or "").strip():
            raise ValueError(f"klaim {self.claim_id} tanpa dukungan wajib menjelaskan alasannya (support_note)")
        if self.kind == "keluhan_utama" and not (self.theme or "").strip():
            raise ValueError(f"klaim {self.claim_id} keluhan_utama wajib menyebut theme")
        return self


class ActionOut(_Out):
    """A structured next step: what to do, why (from the evidence cited in refs), and how the result will be known."""
    what: Annotated[str, StringConstraints(strip_whitespace=True, min_length=12, max_length=240)]
    why: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
    measure: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    refs: list[RefOut] = Field(min_length=1, max_length=4)


class ReportingOutput(_Out):
    summary: Text
    status: Readiness
    claims: list[Claim] = Field(min_length=1)
    actions: list[str | ActionOut] = []   # old drafts and plain strings stay valid
    assumptions: list[str] = []

    @model_validator(mode="after")
    def _unique(self):
        ids = [c.claim_id for c in self.claims]
        if len(set(ids)) != len(ids):
            raise ValueError("claim_id harus unik")
        return self


class Finding(_Out):
    claim_id: str
    ok: bool
    issue: str | None = None


class CorrectedClaim(_Out):
    claim_id: str
    text: Text


class Objection(_Out):
    text: Text
    important: bool = False
    ref: RefOut | None = None


class CriticOutput(_Out):
    verdict: CriticVerdict
    reasons: list[str] = []
    findings: list[Finding] = []
    corrected_claims: list[CorrectedClaim] = []
    objections: list[Objection] = []
    data_question: str | None = None
    status: Readiness | None = None  # the critic's opinion; it can only lower, never raise (enforced later)

    @model_validator(mode="after")
    def _question(self):
        if self.verdict == CriticVerdict.PERLU_DATA and not (self.data_question or "").strip():
            raise ValueError("putusan Perlu data tambahan wajib memuat satu pertanyaan data yang spesifik")
        return self


class ConsultOutput(_Out):
    answer: Text
    refs: list[RefOut] = []
    insufficient: bool = False
    question: str | None = None

    @model_validator(mode="after")
    def _shape(self):
        if self.insufficient and not (self.question or "").strip():
            raise ValueError("bukti kurang: wajib menyertakan satu pertanyaan yang spesifik")
        return self


# ---- inputs (what providers and the personal export receive) ---------------------------------
class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReportingInput(_In):
    role: str = "reporting"
    version: dict[str, Any]
    question: str | None = None
    facts: list[dict[str, Any]]          # every citable item: {type, id, origin, date, polarity, text}
    calculations: list[dict[str, Any]]   # deterministic results, citable as type 'hitungan'
    criteria: dict[str, Any] | None = None
    readiness_ceiling: str               # readiness.assess result: the draft status may not exceed it
    subject: dict[str, str] | None = None  # {type: skenario|rencana, id}: interpret that stored result only


class ReportingRevisionInput(ReportingInput):
    role: str = "reporting_revision"
    draft: dict[str, Any]
    review: dict[str, Any]               # critic findings, corrected_claims, objections, deterministic checks


class CriticInput(_In):
    role: str = "critic"
    version: dict[str, Any]
    draft: dict[str, Any]
    sources: list[dict[str, Any]]        # the ORIGINAL text of every cited ref, not the draft's paraphrase
    calculations: list[dict[str, Any]]
    criteria: dict[str, Any] | None = None
    readiness_ceiling: str
    attempt: int
    subject: dict[str, str] | None = None


class ConsultInput(_In):
    role: str = "consult"
    version: dict[str, Any]
    question: str
    history: list[dict[str, Any]]
    evidence: list[dict[str, Any]]       # retrieved items; negative evidence is always present
    backend_facts: list[dict[str, Any]] = []   # numbers computed by the backend; the model must not restate other numbers
    readiness: dict[str, Any]


def _clean(raw, version_id: str | None = None):
    """Parse model output and drop harmless identity keys (top level only); other unknown fields still fail validation."""
    data = parse_json(raw)
    if isinstance(data, dict):
        dropped = {k: data.pop(k) for k in IDENTITY_KEYS if k in data}
        if dropped:
            bad = version_id is not None and "version_id" in dropped and str(dropped["version_id"]) != str(version_id)
            log.warning("model output carried identity fields %s (ignored)%s", sorted(dropped),
                        "; its version_id differs from the request context" if bad else "")
    return data


def validate_reporting(raw, version_id: str | None = None) -> ReportingOutput:
    return _parse(ReportingOutput, _clean(raw, version_id))


def validate_critic(raw, version_id: str | None = None) -> CriticOutput:
    return _parse(CriticOutput, _clean(raw, version_id))


def validate_consult(raw, version_id: str | None = None) -> ConsultOutput:
    return _parse(ConsultOutput, _clean(raw, version_id))
