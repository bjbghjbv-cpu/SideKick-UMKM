"""Request bodies. Validation messages are Indonesian and reported per field."""
from decimal import Decimal
from typing import Annotated

from email_validator import EmailNotValidError, validate_email
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from .contracts import Industry, Stage, Text

Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Long = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


def _email(v: str) -> str:
    try:
        return validate_email(v, check_deliverability=False).normalized.lower()
    except EmailNotValidError:
        raise ValueError("Format email tidak valid")


class RegisterIn(BaseModel):
    owner_name: Short
    business_name: Short
    email: str
    password: Annotated[str, Field(min_length=8, max_length=128)]
    consent: bool

    _e = field_validator("email")(_email)

    @field_validator("consent")
    @classmethod
    def _consent(cls, v: bool) -> bool:
        if not v:
            raise ValueError("Persetujuan wajib diberikan")
        return v


class LoginIn(BaseModel):
    email: str
    password: Annotated[str, Field(min_length=1, max_length=128)]


class ResetRequestIn(BaseModel):
    email: str

    _e = field_validator("email")(_email)


class ResetConfirmIn(BaseModel):
    token: Annotated[str, Field(min_length=1, max_length=200)]
    new_password: Annotated[str, Field(min_length=8, max_length=128)]


class VariantIn(BaseModel):
    name: Short
    price: Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)] | None = None
    unit: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None


class ProductIn(BaseModel):
    """Order follows PRD 02.1: name/description, industry, price and unit, target."""
    stage: Stage
    name: Short
    description: Long
    industry: Industry
    price: Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)]
    currency: Annotated[str, StringConstraints(min_length=3, max_length=3)] = "IDR"
    unit: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    target: Long
    region: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None  # F03: service area
    variants: Annotated[list[VariantIn], Field(max_length=20)] = []


class ProductEditIn(ProductIn):
    base_version: Annotated[int, Field(ge=1)]


class VersionPatchIn(BaseModel):
    """Edit a version in place (stage, variants, id and number stay). Only the fields sent change."""
    model_config = ConfigDict(extra="forbid")
    name: Short | None = None
    description: Long | None = None
    industry: Industry | None = None
    price: Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)] | None = None
    unit: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)] | None = None
    target: Long | None = None
    region: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None  # "" clears it

    @model_validator(mode="after")
    def _some(self):
        if not self.model_fields_set:
            raise ValueError("Kirim minimal satu isian yang diubah")
        return self


class DraftIn(BaseModel):
    data: dict
