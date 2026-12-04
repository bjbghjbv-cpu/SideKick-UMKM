"""Typed contracts (PRD section 6). Pure data; no I/O."""
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Industry(str, Enum):
    FNB = "F&B"
    RETAIL = "Ritel/D2C"
    SAAS = "Software/SaaS"


class Stage(str, Enum):
    PRARILIS = "Prarilis"
    SUDAH_DIJUAL = "Sudah dijual"


class Origin(str, Enum):
    DATA_AKTUAL = "Data Aktual"
    SIMULASI_AI = "Simulasi AI"
    DATA_DEMO = "Data Demo"


class Attitude(str, Enum):
    TERTARIK = "Tertarik"
    RAGU = "Ragu"
    MENOLAK = "Menolak"


class CriticVerdict(str, Enum):
    TERKONFIRMASI = "Terkonfirmasi"
    TURUNKAN = "Turunkan keyakinan"
    PERLU_DATA = "Perlu data tambahan"


class Readiness(str, Enum):
    REVISI = "Revisi Dulu"
    UJI_TERBATAS = "Siap Uji Pasar Terbatas"
    DILUNCURKAN = "Siap Diluncurkan"


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True)


class ProductVersion(_Model):
    """One analysed version. Identity of business, product and version stay distinct."""
    business_id: Text
    product_id: Text
    version_id: Text
    stage: Stage = Stage.PRARILIS
    industry: Industry
    name: Text
    description: Text
    price: Decimal = Field(ge=0)
    currency: Text = "IDR"
    unit: Text  # unit or billing period, e.g. "pouch 250 g", "pelanggan/bulan"
    target: Text


class Evidence(_Model):
    evidence_id: Text
    origin: Origin  # per item, so one report can cite several origins
    kind: Text
    source_ref: Text
    observed_at: datetime
    version_id: str | None = None
    period: tuple[date, date] | None = None


class PersonaReaction(_Model):
    persona_id: Text
    cohort_id: Text
    version_id: Text
    attitude: Attitude
    reason: Text
    origin: Origin = Origin.SIMULASI_AI


class OwnerCriteria(_Model):
    """Recorded before assessment: min participants and min share interested."""
    version_id: Text
    recorded_at: datetime
    min_participants: int = Field(ge=1)
    min_interested_share: Decimal = Field(ge=0, le=1)


class RealWorldTest(_Model):
    test_id: Text
    version_id: Text
    origin: Origin
    observed_at: datetime
    participants: int = Field(ge=1)
    interested: int = Field(ge=0)
    evidence_id: str | None = None


class Review(_Model):
    """Review outcome for a version. `completed_at` None means not finished."""
    version_id: Text
    verdict: CriticVerdict
    completed_at: datetime | None = None
