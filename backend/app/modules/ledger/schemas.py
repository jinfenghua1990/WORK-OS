from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.precision import parse_decimal


class AccountCreateRequest(BaseModel):
    code: str = Field(min_length=2, max_length=32)
    name: str = Field(min_length=1, max_length=128)
    category: Literal["asset", "liability", "equity", "cost", "revenue", "expense", "suspense"]
    normal_side: Literal["debit", "credit"]
    parent_code: str | None = Field(default=None, max_length=32)
    requires_party: bool = False
    requires_business_line: bool = False
    requires_project: bool = False


class AccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    code: str
    name: str
    category: str
    normal_side: str
    parent_code: str | None
    requires_party: bool
    requires_business_line: bool
    requires_project: bool
    is_system: bool
    is_active: bool
    created_at: datetime


class PeriodCreateRequest(BaseModel):
    entity_id: int
    period_ym: str = Field(pattern=r"^\d{4}-\d{2}$")
    is_opening: bool = False


class PeriodOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    entity_id: int
    period_ym: str
    status: str
    is_opening: bool
    locked_at: datetime | None
    locked_by: int | None
    close_checklist_json: dict[str, Any]
    created_at: datetime


class CloseCheckItem(BaseModel):
    code: str
    title: str
    passed: bool
    blocking: bool = True
    detail: str


class PeriodCloseCheckOut(BaseModel):
    period_id: int
    entity_id: int
    period_ym: str
    status: str
    can_close: bool
    checks: list[CloseCheckItem]


class PeriodCloseRequestIn(BaseModel):
    note: str = Field(default="月结核对无误，申请关账锁定", max_length=500)
    auto_approve: bool = False


class JournalLineIn(BaseModel):
    account_id: int
    business_line_id: int | None = None
    project_id: int | None = None
    party_id: int | None = None
    memo: str = Field(default="", max_length=255)
    currency_code: str = Field(default="CNY", min_length=3, max_length=3)
    orig_debit: Any = "0"
    orig_credit: Any = "0"
    exchange_rate: Any = "1"
    rate_date: date | None = None
    rate_source: str | None = Field(default=None, max_length=64)

    @field_validator("orig_debit", "orig_credit", "exchange_rate")
    @classmethod
    def reject_binary_float(cls, v: Any) -> Decimal:
        return parse_decimal(v, field_name="decimal_field")


class JournalEntryCreateRequest(BaseModel):
    entity_id: int
    entry_date: date
    entry_type: Literal["opening", "auto", "manual"] = "manual"
    description: str = Field(min_length=2, max_length=500)
    source_type: str | None = Field(default=None, max_length=64)
    source_id: str | None = Field(default=None, max_length=64)
    idempotency_key: str | None = Field(default=None, max_length=128)
    evidence_file_id: int | None = None
    lines: list[JournalLineIn] = Field(min_length=2)


class JournalLineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    line_no: int
    account_id: int
    account_code: str | None = None
    account_name: str | None = None
    business_line_id: int | None
    project_id: int | None
    party_id: int | None
    party_name: str | None = None
    memo: str
    currency_code: str
    orig_debit: str
    orig_credit: str
    exchange_rate: str
    rate_date: date | None
    rate_source: str | None
    base_debit: str
    base_credit: str


class JournalEntryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    entry_no: str
    entity_id: int
    entry_date: date
    period_ym: str
    entry_type: str
    description: str
    source_type: str | None
    source_id: str | None
    idempotency_key: str | None
    status: str
    total_base_debit: str
    total_base_credit: str
    evidence_file_id: int | None
    reversed_by_entry_id: int | None
    reverses_entry_id: int | None
    created_by: int
    posted_by: int | None
    posted_at: datetime | None
    created_at: datetime
    lines: list[JournalLineOut] = Field(default_factory=list)


class JournalSubmitApprovalRequest(BaseModel):
    note: str = Field(default="请复核凭证明细并批准过账", max_length=500)


class JournalReverseRequest(BaseModel):
    reversal_date: date
    reason: str = Field(min_length=2, max_length=500)


class SubledgerItemCreateRequest(BaseModel):
    item_type: Literal["ar", "ap", "employee_ap", "advance_in", "advance_out"]
    entity_id: int
    business_line_id: int | None = None
    party_id: int
    account_id: int | None = None
    counter_account_id: int | None = None
    doc_date: date
    due_date: date | None = None
    currency_code: str = Field(default="CNY", min_length=3, max_length=3)
    orig_amount: Any
    exchange_rate: Any = "1"
    memo: str = Field(default="", max_length=500)
    source_type: str | None = Field(default=None, max_length=64)
    source_id: str | None = Field(default=None, max_length=64)
    idempotency_key: str | None = Field(default=None, max_length=128)
    auto_post_journal: bool = False

    @field_validator("orig_amount", "exchange_rate")
    @classmethod
    def reject_binary_float(cls, v: Any) -> Decimal:
        return parse_decimal(v, field_name="decimal_field")


class SubledgerItemOut(BaseModel):
    id: int
    item_no: str
    item_type: str
    entity_id: int
    business_line_id: int | None
    party_id: int
    party_name: str | None = None
    account_id: int
    account_code: str | None = None
    account_name: str | None = None
    source_type: str | None
    source_id: str | None
    doc_date: date
    due_date: date | None
    currency_code: str
    orig_amount: str
    exchange_rate: str
    base_amount: str
    settled_orig_amount: str
    settled_base_amount: str
    remaining_orig_amount: str
    remaining_base_amount: str
    status: str
    journal_entry_id: int | None
    memo: str
    created_at: datetime


class SubledgerSettleRequest(BaseModel):
    settlement_date: date
    settled_orig_amount: Any
    settlement_rate: Any = "1"
    cash_account_id: int | None = None
    fx_account_id: int | None = None
    memo: str = Field(default="", max_length=500)

    @field_validator("settled_orig_amount", "settlement_rate")
    @classmethod
    def reject_binary_float(cls, v: Any) -> Decimal:
        return parse_decimal(v, field_name="decimal_field")


class SubledgerSettlementOut(BaseModel):
    journal_status: str | None = None
    id: int
    settlement_no: str
    subledger_item_id: int
    entity_id: int
    settlement_date: date
    period_ym: str
    currency_code: str
    settled_orig_amount: str
    settlement_rate: str
    bank_base_amount: str
    book_base_amount: str
    realized_fx_diff: str
    cash_account_id: int
    fx_account_id: int | None
    journal_entry_id: int | None
    memo: str
    created_by: int
    created_at: datetime


class ApprovalDecisionRequest(BaseModel):
    note: str = Field(default="", max_length=500)


class ApprovalRequestOut(BaseModel):
    id: int
    request_no: str
    entity_id: int | None
    approval_type: str
    target_type: str
    target_id: str
    status: str
    requested_by: int
    requested_by_name: str | None = None
    requested_at: datetime
    request_note: str
    approved_by: int | None
    approved_by_name: str | None = None
    approved_at: datetime | None
    decision_note: str | None
    payload_json: dict[str, Any]


class TrialBalanceRowOut(BaseModel):
    account_id: int
    account_code: str
    account_name: str
    category: str
    normal_side: str
    debit_total: str
    credit_total: str
    net_balance: str


class TrialBalanceOut(BaseModel):
    entity_id: int
    period_ym: str | None
    total_debit: str
    total_credit: str
    balanced: bool
    rows: list[TrialBalanceRowOut]
