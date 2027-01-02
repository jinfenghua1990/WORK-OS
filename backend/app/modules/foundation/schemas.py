from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.precision import quantize_tax_rate


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=8, max_length=128)


class UserCreateRequest(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    display_name: str = Field(min_length=1, max_length=64)
    email: str | None = Field(default=None, max_length=128)
    phone: str | None = Field(default=None, max_length=32)
    password: str = Field(min_length=8, max_length=128)
    roles: list[str] = Field(min_length=1)


class UserUpdateRequest(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    display_name: str = Field(min_length=1, max_length=64)
    email: str | None = Field(default=None, max_length=128)
    phone: str | None = Field(default=None, max_length=32)
    is_active: bool = True
    roles: list[str] = Field(min_length=1)


class PasswordResetRequest(BaseModel):
    password: str = Field(min_length=8, max_length=128)
    reason: str = Field(min_length=1, max_length=500)


class UserOut(BaseModel):
    id: int
    username: str
    display_name: str
    email: str | None
    phone: str | None = None
    is_active: bool
    roles: list[str]
    created_at: datetime
    solo_owner_mode: bool = False


class RoleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    code: str
    name: str
    description: str


class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    actor_user_id: int | None
    actor_username: str
    action: str
    resource_type: str
    resource_id: str
    before_snapshot: dict[str, Any] | None
    after_snapshot: dict[str, Any] | None
    ip_address: str | None
    created_at: datetime


class EntityCreateRequest(BaseModel):
    code: str | None = Field(default=None, min_length=2, max_length=32)
    name: str = Field(min_length=1, max_length=128)
    tax_id: str | None = Field(default=None, max_length=64)
    taxpayer_type: Literal["general", "small_scale"] = "general"
    base_currency: str = Field(default="CNY", min_length=3, max_length=3)

    @field_validator("code")
    @classmethod
    def clean_code(cls, v: str | None) -> str | None:
        return v.strip().upper() if v is not None else None

    @field_validator("base_currency")
    @classmethod
    def clean_currency(cls, v: str) -> str:
        return v.strip().upper()


class EntityOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    code: str
    name: str
    tax_id: str | None
    taxpayer_type: str
    base_currency: str
    is_active: bool
    created_at: datetime


class BusinessLineCreateRequest(BaseModel):
    code: str = Field(min_length=2, max_length=32)
    name: str = Field(min_length=1, max_length=64)

    @field_validator("code")
    @classmethod
    def clean_code(cls, v: str) -> str:
        return v.strip().lower()


class BusinessLineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    code: str
    name: str
    is_active: bool


class PartyCreateRequest(BaseModel):
    entity_id: int | None = None
    code: str = Field(min_length=2, max_length=40)
    name: str = Field(min_length=1, max_length=128)
    party_roles: list[Literal["customer", "supplier", "platform", "employee", "other"]] = Field(min_length=1)
    tax_id: str | None = Field(default=None, max_length=64)
    default_currency: str = Field(default="CNY", min_length=3, max_length=3)

    @field_validator("code")
    @classmethod
    def clean_code(cls, v: str) -> str:
        return v.strip().upper()

    @field_validator("default_currency")
    @classmethod
    def clean_curr(cls, v: str) -> str:
        return v.strip().upper()


class PartyOut(BaseModel):
    employee_user_id: int | None = None
    model_config = ConfigDict(from_attributes=True)
    id: int
    entity_id: int | None
    code: str
    name: str
    party_roles: list[str]
    tax_id: str | None
    normalized_tax_id: str | None
    default_currency: str
    is_active: bool
    created_at: datetime


class CurrencyCreateRequest(BaseModel):
    code: str = Field(min_length=3, max_length=3)
    name: str = Field(min_length=1, max_length=64)
    symbol: str = Field(min_length=1, max_length=8)
    minor_unit: int = Field(ge=0, le=4, default=2)

    @field_validator("code")
    @classmethod
    def clean_code(cls, v: str) -> str:
        return v.strip().upper()


class CurrencyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    code: str
    name: str
    symbol: str
    minor_unit: int
    is_active: bool


class UomCreateRequest(BaseModel):
    code: str = Field(min_length=1, max_length=16)
    name: str = Field(min_length=1, max_length=32)
    category: str = Field(default="unit", max_length=32)
    decimal_places: int = Field(ge=0, le=4, default=0)

    @field_validator("code")
    @classmethod
    def clean_code(cls, v: str) -> str:
        return v.strip().lower()


class UomOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    code: str
    name: str
    category: str
    decimal_places: int
    is_active: bool


class TaxRateCreateRequest(BaseModel):
    code: str = Field(min_length=2, max_length=32)
    name: str = Field(min_length=1, max_length=64)
    rate: str = Field(description="Decimal string like '0.13' (binary float rejected)")
    tax_basis: str = Field(default="", max_length=128)
    effective_from: date
    effective_to: date | None = None

    @field_validator("code")
    @classmethod
    def clean_code(cls, v: str) -> str:
        return v.strip().upper()

    @field_validator("rate", mode="before")
    @classmethod
    def validate_rate_strict(cls, v: object) -> str:
        return str(quantize_tax_rate(v, field_name="rate"))


class TaxRateOut(BaseModel):
    id: int
    code: str
    name: str
    rate: str
    tax_basis: str
    effective_from: date
    effective_to: date | None
    is_active: bool
