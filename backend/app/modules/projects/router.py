"""Exhibition project business workspace.

This module is the single entry for the exhibition business domain: project
archives, members, contracts, budget, funding, payments, expenses and tasks.
Accounting facts stay in the finance modules; invoices are claimed through the
business bridge and only linked here.
"""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Literal

from fastapi import APIRouter, Depends, File, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import and_, case, cast, func, insert, literal, null, Numeric, or_, select, union_all
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import AppError
from app.modules.business_bridge.models import (
    alloc as biz_alloc,
    classify as biz_classify,
    scope as biz_scope,
    targets as biz_targets,
)
from app.modules.foundation.deps import CurrentUser, get_current_user
from app.modules.foundation.models import BusinessLine, Entity, Party, User
from app.modules.foundation.service import write_audit_log
from app.modules.ledger.models import Account, JournalEntry, JournalLine
from app.modules.treasury.models import Invoice, InvoiceLine
from . import finance_links as fin
from . import cost_claims as costs
from . import operating_report
from . import contract_attachments as attachments
from . import expense_references as refs
from . import detail_previews as previews
from . import funding_settlement as funding_close
from . import auto_match as exhibition_auto_match
from app.modules.evidence.router import get_storage
from app.core.storage import StorageBackend
from .models import (
    BUDGET_CATEGORIES,
    ExhibitionBudgetLine,
    ExhibitionContract,
    ExhibitionContractMilestone,
    ExhibitionExpense,
    ExhibitionExpensePayerSplit,
    ExhibitionFunding,
    ExhibitionFundingReceipt,
    ExhibitionInvoiceLink,
    ExhibitionPayment,
    ExhibitionProject,
    ExhibitionProjectMember,
    ExhibitionProjectSession,
    ExhibitionTargetLink,
    ExhibitionTask,
)

router = APIRouter(prefix="/api/v1/projects/exhibitions", tags=["exhibition-projects"])

FINANCE_ROLES = {"finance_approver", "finance_clerk"}
AUDIT_ROLES = {"viewer"}
PROJECT_FIELDS = (
    "id",
    "entity_id",
    "business_line_id",
    "project_no",
    "name",
    "project_type",
    "meeting_mode",
    "start_time",
    "end_time",
    "customer_name",
    "association_name",
    "organizer_party_id",
    "owner_user_id",
    "starts_on",
    "ends_on",
    "city",
    "venue",
    "status",
    "budget_currency",
    "note",
    "created_at",
    "updated_at",
)


def fail(code: str, message: str, status: int = 422) -> None:
    raise AppError(code, message, status_code=status)


def to_money(value: Decimal | int | str | None, field: str = "金额", *, allow_negative: bool = False) -> Decimal:
    if value is None or value == "":
        fail("AMOUNT_REQUIRED", f"{field}不能为空")
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        fail("AMOUNT_INVALID", f"{field}格式无效")
    if not amount.is_finite():
        fail("AMOUNT_INVALID", f"{field}格式无效")
    if not allow_negative and amount < 0:
        fail("AMOUNT_NEGATIVE", f"{field}不能为负数")
    return amount


def plain(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    return value


def as_dict(obj) -> dict:
    return {column.key: plain(getattr(obj, column.key)) for column in obj.__table__.columns}


def next_no(prefix: str, existing: list[str]) -> str:
    seq = 0
    for value in existing:
        tail = value[len(prefix):] if value.startswith(prefix) else ""
        if tail.isdigit():
            seq = max(seq, int(tail))
    return f"{prefix}{seq + 1:02d}"


def meeting_no_base(starts_on: date | None) -> str:
    """Meeting numbers follow the conference start date: ZH-YYYYMMDD."""
    day = starts_on or date.today()
    return f"ZH-{day.strftime('%Y%m%d')}"


def allocate_meeting_no(base: str, existing: list[str]) -> str:
    """Keep the readable ZH-YYYYMMDD code and suffix only same-day duplicates."""
    if base not in existing:
        return base
    used: set[int] = set()
    for value in existing:
        if value == base:
            used.add(1)
        elif value.startswith(base + "-") and value[len(base) + 1:].isdigit():
            used.add(int(value[len(base) + 1:]))
    seq = 2
    while seq in used:
        seq += 1
    return f"{base}-{seq:02d}"


def sync_main_contract_amount(db: Session, project: ExhibitionProject, amount, user: CurrentUser):
    """Record the contract amount entered with the project on its income main contract.

    The contract is the accounting source of truth; the project form only offers a
    convenient way to create or update that single main contract.
    """
    gross = to_money(amount, "合同金额")
    contract = db.execute(
        select(ExhibitionContract).where(
            ExhibitionContract.project_id == project.id,
            ExhibitionContract.contract_role == "income_main",
        )
    ).scalar_one_or_none()
    if contract:
        if contract.gross_amount == gross:
            return contract
        before = as_dict(contract)
        contract.gross_amount = gross
        audit(
            db, user, "exhibition.contract.update", "exhibition_contract", contract.id,
            before=before, after=as_dict(contract),
        )
        return contract
    if gross == 0:
        return None
    prefix = f"{project.project_no}-HT"
    existing = db.execute(
        select(ExhibitionContract.contract_no).where(
            ExhibitionContract.project_id == project.id,
            ExhibitionContract.contract_no.like(prefix + "%"),
        )
    ).scalars().all()
    contract = ExhibitionContract(
        project_id=project.id,
        contract_no=next_no(prefix, list(existing)),
        name="项目主合同",
        direction="income",
        contract_role="income_main",
        budget_category="other",
        gross_amount=gross,
        status="signed",
        note="新建项目时录入的合同金额；请在合同页补充往来单位和签署日期。",
        created_by=user.id,
    )
    db.add(contract)
    db.flush()
    audit(db, user, "exhibition.contract.create", "exhibition_contract", contract.id, after=as_dict(contract))
    return contract


def line_grants(db: Session, user_id: int) -> list[tuple[int, int]]:
    rows = db.execute(
        select(biz_scope.c.entity_id, biz_scope.c.business_line_id).where(biz_scope.c.user_id == user_id)
    ).all()
    return [(row[0], row[1]) for row in rows]


def member_role(db: Session, project_id: int, user_id: int) -> str | None:
    return db.execute(
        select(ExhibitionProjectMember.role).where(
            ExhibitionProjectMember.project_id == project_id,
            ExhibitionProjectMember.user_id == user_id,
        )
    ).scalar_one_or_none()


def get_project(db: Session, project_id: int) -> ExhibitionProject:
    project = db.get(ExhibitionProject, project_id)
    if not project:
        fail("PROJECT_NOT_FOUND", "会务项目不存在", 404)
    return project


def get_project_for_write(db, project_id):
    project=db.execute(select(ExhibitionProject).where(ExhibitionProject.id==project_id)
        .with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
    if not project: fail("PROJECT_NOT_FOUND","会务项目不存在",404)
    fin.guard_project(project)
    return project


def find_line(db: Session, code: str) -> BusinessLine:
    line = db.execute(
        select(BusinessLine).where(BusinessLine.code == code, BusinessLine.is_active.is_(True))
    ).scalar_one_or_none()
    if not line:
        fail("BUSINESS_LINE_MISSING", f"业务线 {code} 未启用", 422)
    return line


def can_view(db: Session, user: CurrentUser, project: ExhibitionProject) -> bool:
    if "owner" in user.roles or user.roles & (FINANCE_ROLES | AUDIT_ROLES):
        return True
    if member_role(db, project.id, user.id):
        return True
    return (project.entity_id, project.business_line_id) in line_grants(db, user.id)


def ensure_view(db: Session, user: CurrentUser, project: ExhibitionProject) -> None:
    if not can_view(db, user, project):
        fail("FORBIDDEN", "无权查看该会务项目", 403)


def can_manage_line(db: Session, user: CurrentUser, project: ExhibitionProject) -> bool:
    if "owner" in user.roles:
        return True
    return "ops_clerk" in user.roles and (project.entity_id, project.business_line_id) in line_grants(db, user.id)


def ensure_edit(db: Session, user: CurrentUser, project: ExhibitionProject, area: str = "general") -> None:
    if can_manage_line(db, user, project):
        return
    role = member_role(db, project.id, user.id)
    if role in ("lead", "manager"):
        return
    if role == "finance" and area in {"budget", "funding", "payment", "expense", "invoice"}:
        return
    if role == "staff" and area in {"contract", "task", "expense"}:
        return
    fail("FORBIDDEN", "无权修改该会务项目的业务数据", 403)


def ensure_member_admin(db: Session, user: CurrentUser, project: ExhibitionProject) -> None:
    if can_manage_line(db, user, project):
        return
    if member_role(db, project.id, user.id) in ("lead", "manager"):
        return
    fail("FORBIDDEN", "仅项目负责人或项目经理可维护项目成员", 403)


def permission_flags(db: Session, user: CurrentUser, project: ExhibitionProject) -> dict:
    """Mirror of ensure_edit for the frontend; the backend stays authoritative."""
    if can_manage_line(db, user, project):
        return {key: True for key in ("manage", "members", "contract", "budget", "funding", "payment", "expense", "invoice", "task")}
    role = member_role(db, project.id, user.id)
    if role in ("lead", "manager"):
        return {key: True for key in ("manage", "members", "contract", "budget", "funding", "payment", "expense", "invoice", "task")}
    return {
        "manage": False,
        "members": False,
        "contract": role == "staff",
        "budget": role == "finance",
        "funding": role == "finance",
        "payment": role == "finance",
        "expense": role in ("finance", "staff"),
        "invoice": role == "finance",
        "task": role == "staff",
    }


def ensure_team_edit(db: Session, user: CurrentUser, entity_id: int, business_line_id: int) -> None:
    if "owner" in user.roles or user.roles & FINANCE_ROLES:
        return
    if "ops_clerk" in user.roles and (entity_id, business_line_id) in line_grants(db, user.id):
        return
    fail("FORBIDDEN", "无权维护会务团队公共费用", 403)


def audit(db: Session, user: CurrentUser, action: str, resource: str, resource_id, before=None, after=None):
    write_audit_log(
        db,
        actor_user_id=user.id,
        actor_username=user.username,
        action=action,
        resource_type=resource,
        resource_id=str(resource_id),
        before_snapshot=before,
        after_snapshot=after,
        ip_address=user.ip_address,
    )


def ensure_target(db: Session, project: ExhibitionProject) -> int:
    target = db.execute(
        select(biz_targets).where(
            biz_targets.c.entity_id == project.entity_id,
            biz_targets.c.business_line_id == project.business_line_id,
            biz_targets.c.code == project.project_no,
        )
    ).mappings().first()
    if target:
        link = db.execute(
            select(ExhibitionTargetLink).where(ExhibitionTargetLink.target_id == target["id"])
        ).scalar_one_or_none()
        if link and link.project_id != project.id:
            fail("TARGET_CONFLICT", "发票领取目标编号已被其他项目占用")
        if not link:
            db.add(ExhibitionTargetLink(target_id=target["id"], project_id=project.id))
        if not target["active"]:
            db.execute(biz_targets.update().where(biz_targets.c.id == target["id"]).values(active=True))
        return target["id"]
    result = db.execute(
        insert(biz_targets)
        .values(
            entity_id=project.entity_id,
            business_line_id=project.business_line_id,
            code=project.project_no,
            name=project.name,
            kind="meeting",
            active=True,
        )
        .returning(biz_targets.c.id)
    )
    target_id = result.scalar_one()
    db.add(ExhibitionTargetLink(target_id=target_id, project_id=project.id))
    return target_id


def sync_target_name(db: Session, project: ExhibitionProject) -> None:
    db.execute(
        biz_targets.update()
        .where(
            biz_targets.c.entity_id == project.entity_id,
            biz_targets.c.business_line_id == project.business_line_id,
            biz_targets.c.code == project.project_no,
        )
        .values(name=project.name)
    )


# ---------------------------------------------------------------- schemas

class ProjectIn(BaseModel):
    entity_id: int
    business_line_id: int | None = None
    project_no: str | None = Field(default=None, max_length=32)
    name: str = Field(min_length=1, max_length=200)
    project_type: Literal["exhibition", "meeting", "activity"] = "meeting"
    meeting_mode: Literal["online", "offline"] | None = None
    contract_amount: Decimal | None = None
    customer_name: str = Field(default="", max_length=128)
    association_name: str = Field(default="", max_length=128)
    organizer_party_id: int | None = None
    owner_user_id: int | None = None
    starts_on: date | None = None
    ends_on: date | None = None
    start_time: time | None = None
    end_time: time | None = None
    city: str = Field(default="", max_length=64)
    venue: str = Field(default="", max_length=200)
    status: Literal["preparing", "executing", "closing", "settled", "archived", "cancelled"] = "preparing"
    budget_currency: str = Field(default="CNY", pattern="^CNY$")
    note: str = ""


class ProjectPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    project_no: str | None = Field(default=None, max_length=32)
    project_type: Literal["exhibition", "meeting", "activity"] | None = None
    meeting_mode: Literal["online", "offline"] | None = None
    contract_amount: Decimal | None = None
    customer_name: str | None = Field(default=None, max_length=128)
    association_name: str | None = Field(default=None, max_length=128)
    organizer_party_id: int | None = None
    owner_user_id: int | None = None
    starts_on: date | None = None
    ends_on: date | None = None
    start_time: time | None = None
    end_time: time | None = None
    city: str | None = Field(default=None, max_length=64)
    venue: str | None = Field(default=None, max_length=200)
    status: Literal["preparing", "executing", "closing", "settled", "archived", "cancelled"] | None = None
    budget_currency: str | None = Field(default=None, pattern="^CNY$")
    note: str | None = None


class SessionIn(BaseModel):
    session_on: date
    start_time: time | None = None
    end_time: time | None = None
    meeting_mode: Literal["online", "offline"] | None = None
    city: str = Field(default="", max_length=64)
    venue: str = Field(default="", max_length=200)
    note: str = ""


class SessionPatch(BaseModel):
    session_on: date | None = None
    start_time: time | None = None
    end_time: time | None = None
    meeting_mode: Literal["online", "offline"] | None = None
    city: str | None = Field(default=None, max_length=64)
    venue: str | None = Field(default=None, max_length=200)
    note: str | None = None


class MemberIn(BaseModel):
    user_id: int
    role: Literal["lead", "manager", "finance", "staff", "viewer"] = "staff"


class MilestoneIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    due_on: date | None = None
    amount: Decimal
    status: Literal["pending", "partial", "done"] = "pending"
    note: str = ""


class ContractIn(BaseModel):
    contract_no: str | None = Field(default=None, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    party_id: int | None = None
    direction: Literal["income", "expense"]
    contract_role: Literal["income_main", "income_amendment", "expense"] | None = None
    parent_contract_id: int | None = None
    budget_category: str = "other"
    signed_on: date | None = None
    gross_amount: Decimal
    status: Literal["draft", "signed", "performing", "completed", "terminated"] = "draft"
    evidence_file_id: int | None = None
    note: str = ""
    milestones: list[MilestoneIn] = Field(default_factory=list, max_length=50)


class ContractPatch(BaseModel):
    contract_no: str | None = Field(default=None, max_length=64)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    party_id: int | None = None
    direction: Literal["income", "expense"] | None = None
    contract_role: Literal["income_main", "income_amendment", "expense"] | None = None
    parent_contract_id: int | None = None
    budget_category: str | None = None
    signed_on: date | None = None
    gross_amount: Decimal | None = None
    status: Literal["draft", "signed", "performing", "completed", "terminated"] | None = None
    evidence_file_id: int | None = None
    note: str | None = None
    milestones: list[MilestoneIn] | None = Field(default=None, max_length=50)


class BudgetLineIn(BaseModel):
    category: str
    initial_amount: Decimal
    approved_adjustment: Decimal = Decimal("0")
    note: str = ""


class BudgetIn(BaseModel):
    lines: list[BudgetLineIn] = Field(max_length=50)


class ReceiptIn(BaseModel):
    amount: Decimal
    received_on: date
    account_name: str = ""
    evidence_file_id: int | None = None
    note: str = ""


class FundingIn(BaseModel):
    investor_name: str = Field(min_length=1, max_length=128)
    investor_party_id: int | None = None
    committed_amount: Decimal
    share_note: str = ""
    agreement_file_id: int | None = None
    note: str = ""
    receipts: list[ReceiptIn] = Field(default_factory=list, max_length=50)


class FundingPatch(BaseModel):
    investor_name: str | None = Field(default=None, min_length=1, max_length=128)
    investor_party_id: int | None = None
    committed_amount: Decimal | None = None
    share_note: str | None = None
    agreement_file_id: int | None = None
    note: str | None = None
    receipts: list[ReceiptIn] | None = None


class PaymentIn(BaseModel):
    contract_id: int | None = None
    session_id: int | None = None
    direction: Literal["in", "out"]
    amount: Decimal
    paid_on: date
    payer_type: Literal["company", "project_fund", "employee", "other"] = "company"
    payer_user_id: int | None = None
    counterparty: str = Field(default="", max_length=128)
    account_name: str = Field(default="", max_length=128)
    note: str = ""


class PaymentPatch(BaseModel):
    contract_id: int | None = None
    session_id: int | None = None
    direction: Literal["in", "out"] | None = None
    amount: Decimal | None = None
    paid_on: date | None = None
    payer_type: Literal["company", "project_fund", "employee", "other"] | None = None
    payer_user_id: int | None = None
    counterparty: str | None = Field(default=None, max_length=128)
    account_name: str | None = Field(default=None, max_length=128)
    note: str | None = None


class ExpenseIn(BaseModel):
    project_id: int | None = None
    entity_id: int | None = None
    session_id: int | None = None
    category: str = "other"
    amount: Decimal
    incurred_on: date
    description: str = Field(default="", max_length=300)
    payer_type: Literal["company", "project_fund", "employee", "other"] = "company"
    payer_user_id: int | None = None
    reimbursement_status: Literal["none", "pending", "reimbursed", "self_paid"] = "none"
    evidence_file_id: int | None = None
    note: str = ""


class ExpensePatch(BaseModel):
    session_id: int | None = None
    category: str | None = None
    amount: Decimal | None = None
    incurred_on: date | None = None
    description: str | None = Field(default=None, max_length=300)
    payer_type: Literal["company", "project_fund", "employee", "other"] | None = None
    payer_user_id: int | None = None
    reimbursement_status: Literal["none", "pending", "reimbursed", "self_paid"] | None = None
    evidence_file_id: int | None = None
    note: str | None = None


class ExpensePayerSplitIn(BaseModel):
    payer_type: Literal["company", "project_fund", "employee", "other"]
    payer_user_id: int | None = None
    amount: Decimal
    reimbursement_intent: Literal["none", "pending", "self_paid"] = "none"
    note: str = ""


class ExpensePayerSplitsIn(BaseModel):
    splits: list[ExpensePayerSplitIn] = Field(min_length=2, max_length=20)


class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    assignee_user_id: int | None = None
    due_on: date | None = None
    status: Literal["todo", "doing", "done", "blocked"] = "todo"
    note: str = ""


class TaskPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    assignee_user_id: int | None = None
    due_on: date | None = None
    status: Literal["todo", "doing", "done", "blocked"] | None = None
    note: str | None = None


class InvoiceLinkIn(BaseModel):
    contract_id: int | None = None
    expense_id: int | None = None
    account_id: int | None = None
    note: str = ""
    payer_type: Literal["company", "project_fund", "employee", "other"] | None = None
    payer_user_id: int | None = None
    reimbursement_intent: Literal["none", "pending", "self_paid"] | None = None


class InvoiceExpenseFromIn(BaseModel):
    category: str = "other"
    session_id: int | None = None


# ---------------------------------------------------------------- aggregates

def aggregate(
    db: Session,
    project_ids: list[int],
    *,
    include_accounting: bool = False,
    projects: list[ExhibitionProject] | None = None,
) -> dict[int, dict]:
    result = {
        pid: {
            "contract_income": "0.0000",
            "contract_expense": "0.0000",
            "contract_amount": None,
            "budget_total": "0.0000",
            "budget_line_count": 0,
            "accounting_currency": None,
            "accounting_revenue": None,
            "accounting_expense": None,
            "accounting_profit": None,
            "accounting_line_count": 0,
            "actual_expense": "0.0000",
            "payments_in": "0.0000",
            "payments_out": "0.0000",
            "funding_committed": "0.0000",
            "funding_received": "0.0000",
            "verified_funding_received": "0.0000",
            "verified_payments_in": "0.0000",
            "verified_payments_out": "0.0000",
            "invoice_count": 0,
            "invoice_net": "0.0000",
            "invoice_tax": "0.0000",
            "contract_count": 0,
        }
        for pid in project_ids
    }
    if not project_ids:
        return result

    def total(expr):
        return cast(func.coalesce(expr, 0), Numeric)

    def empty():
        return cast(null(), Numeric)

    C = ExhibitionContract
    B = ExhibitionBudgetLine
    E = ExhibitionExpense
    P = ExhibitionPayment
    F = ExhibitionFunding
    R = ExhibitionFundingReceipt
    # One round trip for every per-project total. Each branch aggregates its
    # own table before the UNION so joining related rows never multiplies sums.
    summary = union_all(
        select(
            literal("contract").label("kind"),
            C.project_id.label("pid"),
            total(func.sum(case((C.direction == "income", C.gross_amount), else_=0))).label("v1"),
            total(func.sum(case((C.direction == "expense", C.gross_amount), else_=0))).label("v2"),
            cast(func.sum(case((C.contract_role == "income_main", C.gross_amount), else_=None)), Numeric).label("v3"),
            cast(func.count(C.id), Numeric).label("v4"),
        ).where(C.project_id.in_(project_ids)).group_by(C.project_id),
        select(
            literal("budget"),
            B.project_id,
            total(func.sum(B.initial_amount + B.approved_adjustment)),
            cast(func.count(B.id), Numeric),
            empty(),
            empty(),
        ).where(B.project_id.in_(project_ids)).group_by(B.project_id),
        select(
            literal("expense"),
            E.project_id,
            total(func.sum(E.amount)),
            empty(), empty(), empty(),
        ).where(E.project_id.in_(project_ids)).group_by(E.project_id),
        select(
            literal("payment"),
            P.project_id,
            total(func.sum(case((P.direction == "in", P.amount), else_=0))),
            total(func.sum(case((P.direction == "out", P.amount), else_=0))),
            empty(), empty(),
        ).where(P.project_id.in_(project_ids)).group_by(P.project_id),
        select(
            literal("funding"),
            F.project_id,
            total(func.sum(F.committed_amount)),
            empty(), empty(), empty(),
        ).where(F.project_id.in_(project_ids)).group_by(F.project_id),
        select(
            literal("receipt"),
            F.project_id,
            total(func.sum(R.amount)),
            empty(), empty(), empty(),
        ).join(F, F.id == R.funding_id)
         .where(F.project_id.in_(project_ids)).group_by(F.project_id),
        select(
            literal("invoice"),
            ExhibitionTargetLink.project_id,
            total(func.count(biz_classify.c.id)),
            total(func.sum(biz_classify.c.net)),
            total(func.sum(biz_classify.c.tax)),
            empty(),
        ).select_from(biz_classify)
         .join(ExhibitionTargetLink, ExhibitionTargetLink.target_id == biz_classify.c.target_id)
         .where(ExhibitionTargetLink.project_id.in_(project_ids), biz_classify.c.active.is_(True))
         .group_by(ExhibitionTargetLink.project_id),
    )
    for kind, pid, v1, v2, v3, v4 in db.execute(summary).all():
        row = result.get(pid)
        if row is None:
            continue
        if kind == "contract":
            row["contract_income"] = str(v1)
            row["contract_expense"] = str(v2)
            if v3 is not None:
                row["contract_amount"] = str(v3)
            row["contract_count"] = int(v4 or 0)
        elif kind == "budget":
            row["budget_total"] = str(v1)
            row["budget_line_count"] = int(v2 or 0)
        elif kind == "expense":
            row["actual_expense"] = str(v1)
        elif kind == "payment":
            row["payments_in"] = str(v1)
            row["payments_out"] = str(v2)
        elif kind == "funding":
            row["funding_committed"] = str(v1)
        elif kind == "receipt":
            row["funding_received"] = str(v1)
        elif kind == "invoice":
            row["invoice_count"] = int(v1 or 0)
            row["invoice_net"] = str(v2)
            row["invoice_tax"] = str(v3)

    # Derive cash confirmation from live effective links, never from manual receipt rows.
    active_links = db.execute(
        select(fin.Link).where(
            fin.Link.released_at.is_(None),
            or_(
                fin.Link.funding_id.in_(select(F.id).where(F.project_id.in_(project_ids))),
                fin.Link.payment_id.in_(select(P.id).where(P.project_id.in_(project_ids))),
                fin.Link.expense_id.in_(select(E.id).where(E.project_id.in_(project_ids))),
            ),
        )
    ).scalars().all()
    if active_links:
        projects_by_id = {p.id: p for p in (projects or [])}
        if not projects_by_id:
            projects_by_id = {
                p.id: p for p in db.execute(
                    select(ExhibitionProject).where(ExhibitionProject.id.in_(project_ids))
                ).scalars()
            }
        funding_ids = {link.funding_id for link in active_links if link.funding_id is not None}
        payment_ids = {link.payment_id for link in active_links if link.payment_id is not None}
        expense_ids = {
            link.expense_id for link in active_links
            if link.expense_id is not None and link.bank_tx_id is not None
        }
        targets: dict[tuple[str, int], object] = {}
        if funding_ids:
            targets.update({("funding", m.id): m for m in db.scalars(select(F).where(F.id.in_(funding_ids)))})
        if payment_ids:
            targets.update({("payment", m.id): m for m in db.scalars(select(P).where(P.id.in_(payment_ids)))})
        if expense_ids:
            targets.update({("expense", m.id): m for m in db.scalars(select(E).where(E.id.in_(expense_ids)))})
        for link in active_links:
            if link.funding_id is not None:
                kind, tid = "funding", link.funding_id
            elif link.payment_id is not None:
                kind, tid = "payment", link.payment_id
            elif link.expense_id is not None and link.bank_tx_id is not None:
                kind, tid = "expense", link.expense_id
            else:
                continue
            item = targets.get((kind, tid))
            project = projects_by_id.get(item.project_id) if item is not None else None
            if item is None or project is None or item.project_id not in result:
                continue
            view = fin.link_view(db, link, kind, item, project)
            if view["state"] != "verified":
                continue
            key = ("verified_funding_received" if kind == "funding" else
                   "verified_payments_in" if kind == "payment" and item.direction == "in" else
                   "verified_payments_out")
            row = result[item.project_id]
            row[key] = str(Decimal(row[key]) + Decimal(view["amount"]))

    if include_accounting:
        # Use posted GL entries for project revenue/profit; contracts and expense
        # registrations are operational facts, not accounting profit.
        project_currency = (
            select(ExhibitionProject.id.label("pid"), Entity.base_currency.label("currency"))
            .join(Entity, Entity.id == ExhibitionProject.entity_id)
            .where(ExhibitionProject.id.in_(project_ids))
            .cte()
        )
        posted = (
            select(
                JournalLine.project_id.label("pid"),
                Account.category.label("category"),
                func.coalesce(func.sum(JournalLine.base_debit), 0).label("debit"),
                func.coalesce(func.sum(JournalLine.base_credit), 0).label("credit"),
                func.count(JournalLine.id).label("line_count"),
            )
            .select_from(JournalLine)
            .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
            .join(Account, Account.id == JournalLine.account_id)
            .join(ExhibitionProject, ExhibitionProject.id == JournalLine.project_id)
            .join(Entity, Entity.id == ExhibitionProject.entity_id)
            .where(
                JournalLine.project_id.in_(project_ids),
                JournalEntry.entity_id == ExhibitionProject.entity_id,
                JournalLine.business_line_id == ExhibitionProject.business_line_id,
                JournalEntry.status.in_(("posted", "reversed")),
                JournalEntry.entry_type != "opening",
                Account.category.in_(("revenue", "expense")),
            )
            .group_by(JournalLine.project_id, Account.category)
            .cte()
        )
        for pid, currency, category, debit, credit, line_count in db.execute(
            select(
                project_currency.c.pid,
                project_currency.c.currency,
                posted.c.category,
                posted.c.debit,
                posted.c.credit,
                posted.c.line_count,
            ).select_from(project_currency.outerjoin(posted, posted.c.pid == project_currency.c.pid))
        ).all():
            row = result.get(pid)
            if row is None:
                continue
            row["accounting_currency"] = currency
            if category is None:
                continue
            if row["accounting_line_count"] == 0:
                row["accounting_revenue"] = "0.0000"
                row["accounting_expense"] = "0.0000"
            field = "accounting_revenue" if category == "revenue" else "accounting_expense"
            amount = (Decimal(credit or 0) - Decimal(debit or 0) if category == "revenue"
                      else Decimal(debit or 0) - Decimal(credit or 0))
            row[field] = str(Decimal(row[field]) + amount)
            row["accounting_line_count"] += int(line_count or 0)
            row["accounting_profit"] = str(Decimal(row["accounting_revenue"]) - Decimal(row["accounting_expense"]))
    return result


def project_payload(project: ExhibitionProject, agg: dict) -> dict:
    data = as_dict(project)
    data.update(agg)
    return data


def session_rows(db: Session, project_id: int) -> list[dict]:
    rows = db.execute(
        select(ExhibitionProjectSession)
        .where(ExhibitionProjectSession.project_id == project_id)
        .order_by(
            ExhibitionProjectSession.session_on,
            ExhibitionProjectSession.start_time.nullslast(),
            ExhibitionProjectSession.id,
        )
    ).scalars().all()
    return [as_dict(row) for row in rows]


def session_counts(db: Session, project_ids: list[int]) -> dict[int, int]:
    if not project_ids:
        return {}
    return {
        int(pid): int(count)
        for pid, count in db.execute(
            select(ExhibitionProjectSession.project_id, func.count())
            .where(ExhibitionProjectSession.project_id.in_(project_ids))
            .group_by(ExhibitionProjectSession.project_id)
        ).all()
    }


def check_session(db: Session, project_id: int | None, session_id: int | None) -> int | None:
    """Money records may only point at a session of their own project."""
    if session_id is None:
        return None
    if project_id is None:
        fail("SESSION_SCOPE", "团队公共费用不能归属场次")
    session = db.get(ExhibitionProjectSession, session_id)
    if not session or session.project_id != project_id:
        fail("SESSION_NOT_FOUND", "场次不属于该项目", 404)
    return session.id


def sync_project_schedule(db: Session, project: ExhibitionProject) -> None:
    """Mirror the sessions on the project row.

    The ledger, calendar and meeting number keep reading the project row, so the
    project always carries the first and last session instead of a second source
    of schedule truth.
    """
    sessions = db.execute(
        select(ExhibitionProjectSession)
        .where(ExhibitionProjectSession.project_id == project.id)
        .order_by(
            ExhibitionProjectSession.session_on,
            ExhibitionProjectSession.start_time.nullslast(),
            ExhibitionProjectSession.id,
        )
    ).scalars().all()
    if not sessions:
        return
    first, last = sessions[0], sessions[-1]
    project.starts_on = first.session_on
    project.ends_on = last.session_on
    project.start_time = first.start_time
    project.end_time = first.end_time
    if project.project_type == "meeting" and first.meeting_mode:
        project.meeting_mode = first.meeting_mode
    if first.city:
        project.city = first.city
    if first.venue:
        project.venue = first.venue


def with_names(db: Session, rows: list[dict]) -> list[dict]:
    """Attach display names so the ledger never shows raw ids for entity or owner."""
    entity_ids = {int(row["entity_id"]) for row in rows if row.get("entity_id")}
    user_ids = {int(row["owner_user_id"]) for row in rows if row.get("owner_user_id")}
    entities: dict[int, str] = {}
    users: dict[int, str] = {}
    lookups = []
    if entity_ids:
        lookups.append(select(literal("entity").label("kind"), Entity.id, Entity.name).where(Entity.id.in_(entity_ids)))
    if user_ids:
        lookups.append(select(literal("user").label("kind"), User.id, User.display_name).where(User.id.in_(user_ids)))
    if lookups:
        combined = lookups[0] if len(lookups) == 1 else union_all(*lookups)
        for kind, item_id, name in db.execute(combined).all():
            if kind == "entity":
                entities[item_id] = name
            else:
                users[item_id] = name
    for row in rows:
        row["entity_name"] = entities.get(int(row["entity_id"])) if row.get("entity_id") else None
        row["owner_name"] = users.get(int(row["owner_user_id"])) if row.get("owner_user_id") else None
    return rows


def visible_filter(db: Session, user: CurrentUser):
    if "owner" in user.roles or user.roles & (FINANCE_ROLES | AUDIT_ROLES):
        return None
    member_projects = select(ExhibitionProjectMember.project_id).where(ExhibitionProjectMember.user_id == user.id)
    grants = line_grants(db, user.id)
    pairs = [and_(ExhibitionProject.entity_id == entity, ExhibitionProject.business_line_id == line) for entity, line in grants]
    conditions = [ExhibitionProject.id.in_(member_projects)]
    conditions.extend(pairs)
    return or_(*conditions)


# ---------------------------------------------------------------- projects

@router.get("/overview")
def overview(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    query = select(ExhibitionProject).order_by(ExhibitionProject.starts_on.desc().nullslast(), ExhibitionProject.id.desc())
    condition = visible_filter(db, user)
    if condition is not None:
        query = query.where(condition)
    projects = db.execute(query).scalars().all()
    aggs = aggregate(db, [p.id for p in projects], projects=projects)
    rows = with_names(db, [project_payload(p, aggs[p.id]) for p in projects])
    totals = {
        "projects": len(rows),
        "contract_income": str(sum(Decimal(r["contract_income"]) for r in rows)),
        "contract_expense": str(sum(Decimal(r["contract_expense"]) for r in rows)),
        "budget_total": str(sum(Decimal(r["budget_total"]) for r in rows)),
        "actual_expense": str(sum(Decimal(r["actual_expense"]) for r in rows)),
        "funding_received": str(sum(Decimal(r["funding_received"]) for r in rows)),
        "payments_in": str(sum(Decimal(r["payments_in"]) for r in rows)),
        "payments_out": str(sum(Decimal(r["payments_out"]) for r in rows)),
        "invoice_count": sum(int(r["invoice_count"]) for r in rows),
    }
    return {"projects": rows, "totals": totals}


@router.get("/calendar")
def calendar(
    from_on: date = Query(alias="from"),
    to_on: date = Query(alias="to"),
    entity_id: int | None = Query(default=None),
    project_type: str = Query(default="", max_length=16),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Calendar window: projects overlapping [from, to], each with auto-aggregated content.

    Content (contracts, budget, expenses, invoices, tasks, members) is pulled from the
    existing project records so the calendar needs no separate meeting table.
    """
    if to_on < from_on:
        raise AppError("DATE_RANGE_INVALID", "结束日期不能早于开始日期", status_code=422)
    if (to_on - from_on).days > 400:
        raise AppError("DATE_RANGE_TOO_LONG", "查询区间不能超过 400 天", status_code=422)
    query = (
        select(ExhibitionProject)
        .where(
            ExhibitionProject.starts_on.is_not(None),
            ExhibitionProject.starts_on <= to_on,
            func.coalesce(ExhibitionProject.ends_on, ExhibitionProject.starts_on) >= from_on,
        )
        .order_by(ExhibitionProject.starts_on, ExhibitionProject.id)
    )
    condition = visible_filter(db, user)
    if condition is not None:
        query = query.where(condition)
    if entity_id:
        query = query.where(ExhibitionProject.entity_id == entity_id)
    if project_type.strip():
        query = query.where(ExhibitionProject.project_type == project_type.strip())
    projects = db.execute(query).scalars().all()
    ids = [project.id for project in projects]
    aggs = aggregate(db, ids, projects=projects)

    task_stats: dict[int, dict[str, int]] = {pid: {"total": 0, "open": 0} for pid in ids}
    member_counts: dict[int, int] = {pid: 0 for pid in ids}
    member_names: dict[int, list[str]] = {pid: [] for pid in ids}
    if ids:
        for pid, status in db.execute(
            select(ExhibitionTask.project_id, ExhibitionTask.status).where(ExhibitionTask.project_id.in_(ids))
        ).all():
            bucket = task_stats.setdefault(pid, {"total": 0, "open": 0})
            bucket["total"] += 1
            if status != "done":
                bucket["open"] += 1
        for pid, name in db.execute(
            select(ExhibitionProjectMember.project_id, User.display_name)
            .join(User, User.id == ExhibitionProjectMember.user_id)
            .where(ExhibitionProjectMember.project_id.in_(ids))
            .order_by(ExhibitionProjectMember.project_id, ExhibitionProjectMember.id)
        ).all():
            member_counts[pid] = member_counts.get(pid, 0) + 1
            names = member_names.setdefault(pid, [])
            if name and len(names) < 20:
                names.append(name)

    rows = with_names(db, [project_payload(project, aggs[project.id]) for project in projects])
    by_id = {project.id: project for project in projects}
    for row in rows:
        pid = int(row["id"])
        bucket = task_stats.get(pid, {"total": 0, "open": 0})
        row["task_total"] = bucket["total"]
        row["task_open"] = bucket["open"]
        row["member_count"] = member_counts.get(pid, 0)
        row["members"] = member_names.get(pid, [])
        project = by_id.get(pid)
        # payload 已把档期序列化为字符串，日期差值必须回到 ORM 记录上算
        row["duration_days"] = (
            (project.ends_on - project.starts_on).days + 1
            if project is not None and project.starts_on and project.ends_on
            else 1
        )
    return {
        "from": from_on.isoformat(),
        "to": to_on.isoformat(),
        "items": rows,
        "totals": {
            "meetings": len(rows),
            "contract_income": str(sum(Decimal(row["contract_income"]) for row in rows)),
            "contract_expense": str(sum(Decimal(row["contract_expense"]) for row in rows)),
            "budget_total": str(sum(Decimal(row["budget_total"]) for row in rows)),
            "actual_expense": str(sum(Decimal(row["actual_expense"]) for row in rows)),
            "invoice_count": sum(int(row["invoice_count"]) for row in rows),
            "task_open": sum(int(row["task_open"]) for row in rows),
        },
    }


@router.get("/projects")
def list_projects(
    keyword: str = Query(default="", max_length=100),
    status: str = Query(default=""),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    query = select(ExhibitionProject)
    condition = visible_filter(db, user)
    if condition is not None:
        query = query.where(condition)
    if keyword.strip():
        like = f"%{keyword.strip()}%"
        query = query.where(or_(ExhibitionProject.name.ilike(like), ExhibitionProject.project_no.ilike(like)))
    if status.strip():
        query = query.where(ExhibitionProject.status == status.strip())
    query = query.order_by(ExhibitionProject.starts_on.desc().nullslast(), ExhibitionProject.id.desc())
    projects = db.execute(query).scalars().all()
    aggs = aggregate(db, [p.id for p in projects], include_accounting=True, projects=projects)
    rows = with_names(db, [project_payload(p, aggs[p.id]) for p in projects])
    counts = session_counts(db, [int(row["id"]) for row in rows])
    for row in rows:
        row["session_count"] = counts.get(int(row["id"]), 0)
    return rows


@router.get("/projects/{project_id}")
def project_detail(project_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    project = get_project(db, project_id)
    ensure_view(db, user, project)
    aggs = aggregate(db, [project.id], include_accounting=True, projects=[project])
    data = project_payload(project, aggs[project.id])
    with_names(db, [data])
    data["members"] = member_rows(db, project.id)
    data["permissions"] = permission_flags(db, user, project)
    data["sessions"] = session_rows(db, project.id)
    data["session_count"] = len(data["sessions"])
    data["target_id"] = db.execute(
        select(ExhibitionTargetLink.target_id).where(ExhibitionTargetLink.project_id == project.id)
    ).scalar_one_or_none()
    return data


@router.get("/projects/{project_id}/sessions")
def list_sessions(project_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    project = get_project(db, project_id)
    ensure_view(db, user, project)
    return session_rows(db, project.id)


@router.post("/projects/{project_id}/sessions")
def create_session(
    project_id: int,
    payload: SessionIn,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    project = get_project_for_write(db, project_id)
    ensure_edit(db, user, project)
    if project.status in {"settled", "archived", "cancelled"}:
        fail("PROJECT_CLOSED", "已结清、归档或取消的会议不可新增场次", 409)
    if payload.start_time and payload.end_time and payload.start_time >= payload.end_time:
        fail("TIME_RANGE_INVALID", "结束时间必须晚于开始时间")
    session = ExhibitionProjectSession(
        project_id=project.id,
        session_on=payload.session_on,
        start_time=payload.start_time,
        end_time=payload.end_time,
        meeting_mode=payload.meeting_mode,
        city=payload.city.strip(),
        venue=payload.venue.strip(),
        note=payload.note,
    )
    db.add(session)
    db.flush()
    sync_project_schedule(db, project)
    audit(db, user, "exhibition.session.create", "exhibition_project_session", session.id, after=as_dict(session))
    db.commit()
    return session_rows(db, project.id)


@router.put("/projects/{project_id}/sessions/{session_id}")
def update_session(
    project_id: int,
    session_id: int,
    payload: SessionPatch,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    project = get_project_for_write(db, project_id)
    ensure_edit(db, user, project)
    if project.status in {"settled", "archived", "cancelled"}:
        fail("PROJECT_CLOSED", "已结清、归档或取消的会议不可修改场次", 409)
    session = db.get(ExhibitionProjectSession, session_id)
    if not session or session.project_id != project.id:
        fail("SESSION_NOT_FOUND", "场次不存在", 404)
    before = as_dict(session)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(session, field, value)
    if session.start_time and session.end_time and session.start_time >= session.end_time:
        fail("TIME_RANGE_INVALID", "结束时间必须晚于开始时间")
    sync_project_schedule(db, project)
    audit(db, user, "exhibition.session.update", "exhibition_project_session", session.id, before=before, after=as_dict(session))
    db.commit()
    return session_rows(db, project.id)


@router.delete("/projects/{project_id}/sessions/{session_id}")
def delete_session(
    project_id: int,
    session_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    project = get_project_for_write(db, project_id)
    ensure_edit(db, user, project)
    if project.status in {"settled", "archived", "cancelled"}:
        fail("PROJECT_CLOSED", "已结清、归档或取消的会议不可删除场次", 409)
    session = db.get(ExhibitionProjectSession, session_id)
    if not session or session.project_id != project.id:
        fail("SESSION_NOT_FOUND", "场次不存在", 404)
    attached = db.execute(
        select(ExhibitionExpense.id).where(ExhibitionExpense.session_id == session.id).limit(1)
    ).first() or db.execute(
        select(ExhibitionPayment.id).where(ExhibitionPayment.session_id == session.id).limit(1)
    ).first()
    if attached:
        fail("SESSION_IN_USE", "该场次已有费用或收付款记录，请先改挂到其他场次", 409)
    before = as_dict(session)
    db.delete(session)
    db.flush()
    sync_project_schedule(db, project)
    audit(db, user, "exhibition.session.delete", "exhibition_project_session", session_id, before=before)
    db.commit()
    return session_rows(db, project.id)


@router.get("/projects/{project_id}/sessions/{session_id}/overview")
def session_overview(
    project_id: int,
    session_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Everything spent or received around one session.

    Contracts stay at project level, so the income main contract is always shown;
    every other contract, invoice, bank transaction and reimbursement follows the
    expenses and payments that belong to this session.
    """
    project = get_project(db, project_id)
    ensure_view(db, user, project)
    session = db.get(ExhibitionProjectSession, session_id)
    if not session or session.project_id != project.id:
        fail("SESSION_NOT_FOUND", "场次不存在", 404)
    expenses = expense_rows(db, project.id, session_id=session.id)
    payments = payment_rows(db, project.id, session_id=session.id)
    project_income_contracts = [
        row for row in contracts_with_progress(db, project) if row["direction"] == "income"
    ]
    project_income_payments = [
        row for row in payment_rows(db, project.id) if row["direction"] == "in"
    ]
    contract_ids = {int(row["contract_id"]) for row in expenses + payments if row.get("contract_id")}
    contracts = [
        row
        for row in contract_rows(db, project.id)
        if int(row["id"]) in contract_ids or row["contract_role"] == "income_main"
    ]
    expense_ids = {int(row["id"]) for row in expenses}
    invoices = [
        row
        for row in invoice_rows(db, project.id)
        if (row.get("expense_id") is not None and int(row["expense_id"]) in expense_ids)
        or (row.get("contract_id") is not None and int(row["contract_id"]) in contract_ids)
    ]
    bank: dict[int, dict] = {}

    def collect(links: list[dict], source: dict) -> None:
        for link in links:
            tx_id = link.get("bank_tx_id")
            if tx_id is None:
                continue
            item = bank.setdefault(
                int(tx_id),
                {
                    "bank_tx_id": int(tx_id),
                    "reference": link.get("bank_reference") or link.get("reference"),
                    "amount": link.get("amount"),
                    "currency": link.get("currency"),
                    "date": link.get("date"),
                    "counterparty": link.get("counterparty"),
                    "state": link.get("state"),
                    "accounts": link.get("accounts", []),
                    "sources": [],
                },
            )
            item["sources"].append(source)

    for row in payments:
        collect(
            row["finance_links"],
            {"kind": "payment", "id": int(row["id"]), "label": row.get("counterparty") or "", "amount": row["amount"], "date": row["paid_on"]},
        )
    for row in expenses:
        collect(
            row["finance_links"],
            {"kind": "expense", "id": int(row["id"]), "label": row.get("description") or "", "amount": row["amount"], "date": row["incurred_on"]},
        )
    reimbursements = [
        {
            "expense_id": int(row["id"]),
            "incurred_on": row["incurred_on"],
            "description": row["description"],
            "amount": row["amount"],
            "payer_user_name": row.get("payer_user_name"),
            "reimbursement_status": row["reimbursement_status"],
            "finance_state": row["finance_state"],
            "advances": [link for link in row["finance_links"] if not link.get("inherited_payment")],
        }
        for row in expenses
        if row["payer_type"] == "employee"
    ]

    def total(rows: list[dict], keep=lambda row: True) -> str:
        return str(sum((Decimal(row["amount"]) for row in rows if keep(row)), Decimal("0")))

    summary = {
        "expense_total": total(expenses),
        "payment_in_total": total(payments, lambda row: row["direction"] == "in"),
        "payment_out_total": total(payments, lambda row: row["direction"] == "out"),
        "reimbursement_count": len(reimbursements),
        "reimbursement_pending": total(reimbursements, lambda row: row["finance_state"] not in {"reimbursed", "self_paid"}),
        "reimbursement_done": total(reimbursements, lambda row: row["finance_state"] == "reimbursed"),
        "reimbursement_self_paid": total(reimbursements, lambda row: row["finance_state"] == "self_paid"),
    }
    return {
        "session": as_dict(session),
        "expenses": expenses,
        "payments": payments,
        "project_income_contracts": project_income_contracts,
        "project_income_payments": project_income_payments,
        "contracts": contracts,
        "invoices": invoices,
        "bank_transactions": sorted(bank.values(), key=lambda item: (item["date"] or "", item["bank_tx_id"])),
        "reimbursements": reimbursements,
        "summary": summary,
    }


@router.post("/projects")
def create_project(payload: ProjectIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    if payload.status in {"settled","archived","cancelled"}:
        fail("PROJECT_CLOSED_STATUS","新建会议不能直接设为结清、归档或取消",422)
    entity = db.get(Entity, payload.entity_id)
    if not entity or not entity.is_active:
        fail("ENTITY_INVALID", "经营主体无效", 422)
    line = find_line(db, "exhibition")
    if payload.business_line_id is not None and payload.business_line_id != line.id:
        fail("BUSINESS_LINE_INVALID", "会务项目只能归属会务业务线", 422)
    if "owner" not in user.roles and not ("ops_clerk" in user.roles and (entity.id, line.id) in line_grants(db, user.id)):
        fail("FORBIDDEN", "仅负责人或已授权会务业务岗可新建项目", 403)
    if payload.starts_on and payload.ends_on and payload.ends_on < payload.starts_on:
        fail("DATE_RANGE_INVALID", "结束日期不能早于开始日期")
    if payload.start_time and payload.end_time and payload.start_time >= payload.end_time:
        fail("TIME_RANGE_INVALID", "结束时间必须晚于开始时间")
    base = meeting_no_base(payload.starts_on)
    no = (payload.project_no or "").strip()
    if no.upper().startswith("EX-COST-"):fail("RESERVED_CODE","该编号为系统费用归属保留编号",422)
    if no:
        exists = db.execute(
            select(ExhibitionProject.id).where(ExhibitionProject.entity_id == entity.id, ExhibitionProject.project_no == no)
        ).scalar_one_or_none()
        if exists:
            if no != base:
                fail("PROJECT_NO_DUPLICATE", "会议编号已存在", 409)
            same_day = db.execute(
                select(ExhibitionProject.project_no).where(
                    ExhibitionProject.entity_id == entity.id,
                    ExhibitionProject.project_no.like(base + "%"),
                )
            ).scalars().all()
            no = allocate_meeting_no(base, list(same_day))
    else:
        same_day = db.execute(
            select(ExhibitionProject.project_no).where(
                ExhibitionProject.entity_id == entity.id,
                ExhibitionProject.project_no.like(base + "%"),
            )
        ).scalars().all()
        no = allocate_meeting_no(base, list(same_day))
    meeting_mode = payload.meeting_mode if payload.project_type == "meeting" else None
    if payload.project_type == "meeting" and not meeting_mode:
        meeting_mode = "offline"
    project = ExhibitionProject(
        entity_id=entity.id,
        business_line_id=line.id,
        project_no=no,
        name=payload.name.strip(),
        project_type=payload.project_type,
        meeting_mode=meeting_mode,
        start_time=payload.start_time,
        end_time=payload.end_time,
        customer_name=payload.customer_name.strip(),
        association_name=payload.association_name.strip(),
        organizer_party_id=payload.organizer_party_id,
        owner_user_id=payload.owner_user_id or user.id,
        starts_on=payload.starts_on,
        ends_on=payload.ends_on,
        city=payload.city,
        venue=payload.venue,
        status=payload.status,
        budget_currency=payload.budget_currency.upper(),
        note=payload.note,
        created_by=user.id,
    )
    db.add(project)
    db.flush()
    owner_id = project.owner_user_id
    if owner_id:
        db.add(ExhibitionProjectMember(project_id=project.id, user_id=owner_id, role="lead", created_by=user.id))
    ensure_target(db, project)
    if payload.contract_amount is not None:
        sync_main_contract_amount(db, project, payload.contract_amount, user)
    audit(db, user, "exhibition.project.create", "exhibition_project", project.id, after=as_dict(project))
    db.commit()
    db.refresh(project)
    return project_detail(project.id, db, user)


@router.put("/projects/{project_id}")
def update_project(
    project_id: int,
    payload: ProjectPatch,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    project = db.execute(select(ExhibitionProject).where(ExhibitionProject.id==project_id).with_for_update()).scalar_one_or_none()
    if not project: fail("PROJECT_NOT_FOUND","会务项目不存在",404)
    ensure_edit(db, user, project)
    before = as_dict(project)
    changes = payload.model_dump(exclude_unset=True)
    contract_amount_supplied = "contract_amount" in changes
    contract_amount = changes.pop("contract_amount", None)
    has_funding=db.execute(select(ExhibitionFunding.id).where(ExhibitionFunding.project_id==project.id).limit(1)).first()
    new_status=changes.get("status",project.status)
    if project.status in {"settled","archived","cancelled"}:
        if set(changes)-{"status"} or contract_amount_supplied or not (new_status==project.status or (project.status in {"settled","cancelled"} and new_status=="archived")):
            fail("PROJECT_CLOSED","已结清、归档或取消的会议不可直接重开或修改",409)
    elif new_status=="settled":
        if has_funding:
            fail("USE_FUNDING_SETTLEMENT","有合作资金的会议须先完成合作资金最终结算",409)
        if not db.execute(select(ExhibitionContract.id).where(ExhibitionContract.project_id==project.id,
            ExhibitionContract.contract_role=="income_main",ExhibitionContract.status.in_(operating_report.ACTIVE_CONTRACTS))).first():
            fail("PROJECT_MAIN_INCOME_REQUIRED","项目结清前须有有效上游收入主合同",409)
        fail("USE_PROJECT_SETTLEMENT","请通过最终结算确认完成财务检查，不可直接修改结清状态",409)
    elif new_status=="archived":
        fail("PROJECT_SETTLEMENT_REQUIRED","会议须先结清或取消才能归档",409)
    elif new_status=="cancelled":
        if has_funding or any(db.execute(select(model.id).where(model.project_id==project.id).limit(1)).first()
                              for model in (ExhibitionPayment,ExhibitionExpense,ExhibitionInvoiceLink)):
            fail("PROJECT_IN_USE","会议存在资金、支出或发票关联，须先完成财务处理，不可直接取消",409)
        if db.execute(select(ExhibitionContract.id).where(ExhibitionContract.project_id==project.id,
                ExhibitionContract.status.in_(operating_report.ACTIVE_CONTRACTS))).first() or db.execute(
                select(biz_classify.c.id).join(ExhibitionTargetLink,ExhibitionTargetLink.target_id==biz_classify.c.target_id)
                .where(ExhibitionTargetLink.project_id==project.id,biz_classify.c.active.is_(True))).first():
            fail("PROJECT_IN_USE","会议存在有效合同或发票领取，不可直接取消",409)
    if any(changes.get(k,False) is None and k in changes for k in ("name","project_no","project_type","city","venue","status","budget_currency","note")):
        fail("PROJECT_FIELD_REQUIRED","会议必填字段不能为空",422)
    if "project_no" in changes:
        no = (changes["project_no"] or "").strip()
        if not no:
            fail("PROJECT_FIELD_REQUIRED","会议编号不能为空",422)
        if no.upper().startswith("EX-COST-"):
            fail("RESERVED_CODE","该编号为系统费用归属保留编号",422)
        if no != project.project_no:
            exists = db.execute(
                select(ExhibitionProject.id).where(
                    ExhibitionProject.entity_id == project.entity_id,
                    ExhibitionProject.project_no == no,
                    ExhibitionProject.id != project.id,
                )
            ).scalar_one_or_none()
            if exists:
                fail("PROJECT_NO_DUPLICATE", "会议编号已存在", 409)
        changes["project_no"] = no
    if "meeting_mode" in changes or "project_type" in changes:
        target_type = changes.get("project_type", project.project_type)
        if target_type == "meeting":
            changes["meeting_mode"] = changes.get("meeting_mode", project.meeting_mode) or "offline"
        else:
            changes["meeting_mode"] = None
    if "budget_currency" in changes and changes["budget_currency"] != project.budget_currency:
        for model in (ExhibitionFunding,ExhibitionPayment,ExhibitionExpense,ExhibitionBudgetLine,ExhibitionContract):
            if db.execute(select(model.id).where(model.project_id==project.id).limit(1)).first():
                fail("PROJECT_CURRENCY_LOCKED","项目已有金额记录，不可直接更改币种",409)
    for field, value in changes.items():
        setattr(project, field, value)
    if project.starts_on and project.ends_on and project.ends_on < project.starts_on:
        fail("DATE_RANGE_INVALID", "结束日期不能早于开始日期")
    if project.start_time and project.end_time and project.start_time >= project.end_time:
        fail("TIME_RANGE_INVALID", "结束时间必须晚于开始时间")
    if contract_amount is not None:
        sync_main_contract_amount(db, project, contract_amount, user)
    if project.name != before["name"]:
        sync_target_name(db, project)
    audit(db, user, "exhibition.project.update", "exhibition_project", project.id, before=before, after=as_dict(project))
    db.commit()
    db.refresh(project)
    return project_detail(project.id, db, user)


@router.delete("/projects/{project_id}")
def delete_project(project_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    project = get_project(db, project_id)
    if not (can_manage_line(db, user, project) or member_role(db, project.id, user.id) == "lead"):
        fail("FORBIDDEN", "仅负责人或项目负责人可删除项目", 403)
    for model, label in (
        (ExhibitionBudgetLine, "预算"),
        (ExhibitionContract, "合同"),
        (ExhibitionFunding, "投入资金"),
        (ExhibitionPayment, "收付款"),
        (ExhibitionExpense, "费用"),
        (ExhibitionTask, "任务"),
        (ExhibitionInvoiceLink, "发票关联"),
    ):
        count = db.execute(select(func.count(model.id)).where(model.project_id == project.id)).scalar_one()
        if count:
            fail("PROJECT_IN_USE", f"项目已有{label}记录，不能删除，可改为归档")
    links = db.execute(select(ExhibitionTargetLink).where(ExhibitionTargetLink.project_id == project.id)).scalars().all()
    for link in links:
        if db.execute(select(biz_classify.c.id).where(biz_classify.c.target_id==link.target_id)).first():
            fail("PROJECT_IN_USE","项目存在历史发票领取记录，不能删除，可改为归档",409)
        db.execute(biz_targets.update().where(biz_targets.c.id == link.target_id).values(active=False))
        db.delete(link)
    before = as_dict(project)
    db.delete(project)
    audit(db, user, "exhibition.project.delete", "exhibition_project", project_id, before=before)
    db.commit()
    return {"deleted": True}


# ---------------------------------------------------------------- members

def member_rows(db: Session, project_id: int) -> list[dict]:
    rows = db.execute(
        select(
            ExhibitionProjectMember.user_id,
            ExhibitionProjectMember.role,
            User.username,
            User.display_name,
        )
        .join(User, User.id == ExhibitionProjectMember.user_id)
        .where(ExhibitionProjectMember.project_id == project_id)
        .order_by(ExhibitionProjectMember.id)
    ).all()
    return [
        {"user_id": row[0], "role": row[1], "username": row[2], "display_name": row[3]}
        for row in rows
    ]


@router.get("/projects/{project_id}/members")
def list_members(project_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    project = get_project(db, project_id)
    ensure_view(db, user, project)
    return member_rows(db, project_id)


@router.post("/projects/{project_id}/members")
def upsert_member(
    project_id: int,
    payload: MemberIn,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    project = get_project_for_write(db, project_id)
    ensure_member_admin(db, user, project)
    target = db.get(User, payload.user_id)
    if not target or not target.is_active:
        fail("USER_INVALID", "成员账号无效", 422)
    member = db.execute(
        select(ExhibitionProjectMember).where(
            ExhibitionProjectMember.project_id == project.id, ExhibitionProjectMember.user_id == payload.user_id
        )
    ).scalar_one_or_none()
    if member:
        if member.role == "lead" and payload.role != "lead":
            leads = db.execute(
                select(func.count(ExhibitionProjectMember.id)).where(
                    ExhibitionProjectMember.project_id == project.id, ExhibitionProjectMember.role == "lead"
                )
            ).scalar_one()
            if leads <= 1:
                fail("LAST_LEAD", "项目至少保留一名负责人")
        member.role = payload.role
    else:
        db.add(ExhibitionProjectMember(project_id=project.id, user_id=payload.user_id, role=payload.role, created_by=user.id))
    audit(db, user, "exhibition.member.upsert", "exhibition_project", project.id, after={"user_id": payload.user_id, "role": payload.role})
    db.commit()
    return member_rows(db, project.id)


@router.delete("/projects/{project_id}/members/{user_id}")
def remove_member(
    project_id: int, user_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)
):
    project = get_project_for_write(db, project_id)
    ensure_member_admin(db, user, project)
    member = db.execute(
        select(ExhibitionProjectMember).where(
            ExhibitionProjectMember.project_id == project.id, ExhibitionProjectMember.user_id == user_id
        )
    ).scalar_one_or_none()
    if not member:
        fail("MEMBER_NOT_FOUND", "项目成员不存在", 404)
    if member.role == "lead":
        leads = db.execute(
            select(func.count(ExhibitionProjectMember.id)).where(
                ExhibitionProjectMember.project_id == project.id, ExhibitionProjectMember.role == "lead"
            )
        ).scalar_one()
        if leads <= 1:
            fail("LAST_LEAD", "项目至少保留一名负责人")
    db.delete(member)
    audit(db, user, "exhibition.member.remove", "exhibition_project", project.id, before={"user_id": user_id})
    db.commit()
    return member_rows(db, project.id)


# ---------------------------------------------------------------- contracts

def milestone_rows(db: Session, contract_ids: list[int]) -> dict[int, list[dict]]:
    if not contract_ids:
        return {}
    rows = db.execute(
        select(ExhibitionContractMilestone)
        .where(ExhibitionContractMilestone.contract_id.in_(contract_ids))
        .order_by(ExhibitionContractMilestone.due_on)
    ).scalars().all()
    result: dict[int, list[dict]] = {}
    for row in rows:
        result.setdefault(row.contract_id, []).append(as_dict(row))
    return result


def validate_milestones(payload: list[MilestoneIn], gross: Decimal) -> None:
    total = sum((to_money(item.amount, "节点金额") for item in payload), Decimal("0"))
    if total > gross:
        fail("MILESTONE_OVERFLOW", "收付款节点合计不能超过合同金额")
    names = [item.name.strip() for item in payload]
    if len(set(names)) != len(names):
        fail("MILESTONE_DUPLICATE", "收付款节点名称不能重复")


def replace_milestones(db: Session, contract: ExhibitionContract, payload: list[MilestoneIn]) -> None:
    db.execute(
        ExhibitionContractMilestone.__table__.delete().where(ExhibitionContractMilestone.contract_id == contract.id)
    )
    for item in payload:
        db.add(
            ExhibitionContractMilestone(
                contract_id=contract.id,
                name=item.name.strip(),
                due_on=item.due_on,
                amount=to_money(item.amount, "节点金额"),
                status=item.status,
                note=item.note,
            )
        )


def validate_contract_role(
    db: Session, project_id: int, direction: str, role: str, parent_contract_id: int | None,
    *, exclude_contract_id: int | None = None,
) -> tuple[str, str, int | None]:
    expected_direction = "expense" if role == "expense" else "income"
    if direction != expected_direction:
        fail("CONTRACT_ROLE_DIRECTION", "合同类型与收支方向不一致")
    if role == "expense":
        if parent_contract_id is not None:
            fail("CONTRACT_PARENT_INVALID", "支出合同不能设置上游收入主合同")
        return direction, role, None
    if role == "income_main":
        if parent_contract_id is not None:
            fail("CONTRACT_PARENT_INVALID", "上游收入主合同不能设置上级合同")
        query = select(ExhibitionContract.id).where(
            ExhibitionContract.project_id == project_id,
            ExhibitionContract.contract_role == "income_main",
        )
        if exclude_contract_id is not None:
            query = query.where(ExhibitionContract.id != exclude_contract_id)
        if db.execute(query.limit(1)).scalar_one_or_none():
            fail("INCOME_MAIN_EXISTS", "一个会议项目只能有一份上游收入主合同；收入变化请登记补充协议", 409)
        return direction, role, None
    if role == "income_amendment":
        if parent_contract_id is None:
            fail("CONTRACT_PARENT_REQUIRED", "收入补充协议必须关联本项目的上游收入主合同")
        parent = db.get(ExhibitionContract, parent_contract_id)
        if not parent or parent.project_id != project_id or parent.contract_role != "income_main":
            fail("CONTRACT_PARENT_INVALID", "补充协议只能关联当前项目的上游收入主合同")
        if exclude_contract_id is not None and parent.id == exclude_contract_id:
            fail("CONTRACT_PARENT_INVALID", "合同不能关联自身")
        return direction, role, parent.id
    fail("CONTRACT_ROLE_INVALID", "合同类型无效")


def contract_rows(db: Session, project_id: int) -> list[dict]:
    contracts = db.execute(
        select(ExhibitionContract)
        .where(ExhibitionContract.project_id == project_id)
        .order_by(ExhibitionContract.id)
    ).scalars().all()
    contracts.sort(key=lambda item: {"income_main": 0, "income_amendment": 1, "expense": 2}.get(item.contract_role, 3))
    contract_by_id = {item.id: item for item in contracts}
    milestones = milestone_rows(db, [c.id for c in contracts])
    paid = {
        contract_id: total
        for contract_id, total in db.execute(
            select(ExhibitionPayment.contract_id, func.coalesce(func.sum(ExhibitionPayment.amount), 0))
            .where(ExhibitionPayment.project_id == project_id, ExhibitionPayment.contract_id.is_not(None))
            .group_by(ExhibitionPayment.contract_id)
        ).all()
    }
    parties = {
        party.id: party
        for party in db.execute(select(Party).where(Party.id.in_([c.party_id for c in contracts if c.party_id]))).scalars()
    } if any(c.party_id for c in contracts) else {}
    rows = []
    for contract in contracts:
        data = as_dict(contract)
        data["milestones"] = milestones.get(contract.id, [])
        party = parties.get(contract.party_id) if contract.party_id else None
        data["party_name"] = party.name if party else None
        data["party_tax_id"] = party.tax_id if party else None
        parent = contract_by_id.get(contract.parent_contract_id)
        data["parent_contract_no"] = parent.contract_no if parent else None
        data["contract_role_label"] = {
            "income_main": "上游收入主合同",
            "income_amendment": "收入补充协议",
            "expense": "支出合同",
        }.get(contract.contract_role, contract.contract_role)
        data["paid_amount"] = str(paid.get(contract.id, Decimal("0")))
        rows.append(data)
    return rows


def contracts_with_progress(db, project):
    verified = {r["id"]: r for r in operating_report.reconciliations(db, project)["contracts"]}
    return [{**r, **verified.get(r["id"], {})} for r in contract_rows(db, project.id)]


@router.get("/projects/{project_id}/contracts")
def list_contracts(project_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    project = get_project(db, project_id)
    ensure_view(db, user, project)
    return contracts_with_progress(db, project)


def validate_contract_party(db, project, party_id):
    if party_id is None:
        fail("CONTRACT_PARTY_REQUIRED", "合同往来单位和税号为必填项", 422)
    party = db.get(Party, party_id)
    if not party or not party.is_active or party.entity_id not in (None, project.entity_id):
        fail("CONTRACT_PARTY_INVALID", "合同往来单位不属于当前经营主体或已停用", 422)
    if not party.normalized_tax_id:
        fail("CONTRACT_PARTY_TAX_ID_REQUIRED", "请先为该往来单位补充税号", 422)


@router.post("/projects/{project_id}/contracts")
def create_contract(project_id: int, payload: ContractIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    project = db.execute(select(ExhibitionProject).where(ExhibitionProject.id == project_id).with_for_update()).scalar_one_or_none()
    if not project:
        fail("PROJECT_NOT_FOUND", "会议项目不存在", 404)
    fin.guard_project(project)
    ensure_edit(db, user, project, "contract")
    if payload.budget_category not in BUDGET_CATEGORIES:
        fail("BUDGET_CATEGORY_INVALID", "预算分类无效")
    role = payload.contract_role or ("expense" if payload.direction == "expense" else "income_main")
    direction, role, parent_id = validate_contract_role(db, project.id, payload.direction, role, payload.parent_contract_id)
    gross = to_money(payload.gross_amount, "合同金额")
    validate_milestones(payload.milestones, gross)
    no = (payload.contract_no or "").strip()
    if not no:
        prefix = f"{project.project_no}-HT"
        existing = db.execute(select(ExhibitionContract.contract_no).where(
            ExhibitionContract.project_id == project.id,
            ExhibitionContract.contract_no.like(prefix + "%"),
        )).scalars().all()
        no = next_no(prefix, list(existing))
    else:
        exists = db.execute(select(ExhibitionContract.id).where(
            ExhibitionContract.project_id == project.id, ExhibitionContract.contract_no == no
        )).scalar_one_or_none()
        if exists:
            fail("CONTRACT_NO_DUPLICATE", "合同编号已存在", 409)
    validate_contract_party(db, project, payload.party_id)
    attachments.validate_primary(db, project, payload.evidence_file_id)
    contract = ExhibitionContract(
        project_id=project.id, contract_no=no, name=payload.name.strip(), party_id=payload.party_id,
        direction=direction, contract_role=role, parent_contract_id=parent_id,
        budget_category=payload.budget_category, signed_on=payload.signed_on, gross_amount=gross,
        status=payload.status, evidence_file_id=payload.evidence_file_id, note=payload.note, created_by=user.id,
    )
    db.add(contract)
    db.flush()
    replace_milestones(db, contract, payload.milestones)
    audit(db, user, "exhibition.contract.create", "exhibition_contract", contract.id, after=as_dict(contract))
    db.commit()
    return contract_rows(db, project.id)


@router.put("/contracts/{contract_id}")
def update_contract(contract_id: int, payload: ContractPatch, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    contract = db.execute(select(ExhibitionContract).where(ExhibitionContract.id == contract_id).with_for_update()).scalar_one_or_none()
    if not contract:
        fail("CONTRACT_NOT_FOUND", "合同不存在", 404)
    project = get_project_for_write(db, contract.project_id)
    fin.guard_project(project)
    ensure_edit(db, user, project, "contract")
    before = as_dict(contract)
    changes = payload.model_dump(exclude_unset=True, exclude={"milestones", "contract_role", "parent_contract_id", "direction"})
    direction = payload.direction if payload.direction is not None else contract.direction
    role = payload.contract_role or contract.contract_role
    if payload.contract_role is None and payload.direction is not None and payload.direction != contract.direction:
        role = "expense" if payload.direction == "expense" else "income_main"
    parent_id = payload.parent_contract_id if "parent_contract_id" in payload.model_fields_set else contract.parent_contract_id
    if role != contract.contract_role or parent_id != contract.parent_contract_id:
        payments = db.execute(select(func.count(ExhibitionPayment.id)).where(ExhibitionPayment.contract_id == contract.id)).scalar_one()
        invoices = db.execute(select(func.count(ExhibitionInvoiceLink.id)).where(ExhibitionInvoiceLink.contract_id == contract.id)).scalar_one()
        children = db.execute(select(func.count(ExhibitionContract.id)).where(ExhibitionContract.parent_contract_id == contract.id)).scalar_one()
        expenses=db.execute(select(func.count(ExhibitionExpense.id)).where(ExhibitionExpense.contract_id==contract.id)).scalar_one()
        if payments or invoices or children or expenses:
            fail("CONTRACT_ROLE_IN_USE", "合同已有收付款、发票或补充协议关联，不能变更合同类型", 409)
    direction, role, parent_id = validate_contract_role(db, project.id, direction, role, parent_id, exclude_contract_id=contract.id)
    if "budget_category" in changes and changes["budget_category"] not in BUDGET_CATEGORIES:
        fail("BUDGET_CATEGORY_INVALID", "预算分类无效")
    if "gross_amount" in changes:
        changes["gross_amount"] = to_money(changes["gross_amount"], "合同金额")
    if changes.get("contract_no"):
        duplicate = db.execute(select(ExhibitionContract.id).where(
            ExhibitionContract.project_id == project.id, ExhibitionContract.contract_no == changes["contract_no"],
            ExhibitionContract.id != contract.id,
        )).scalar_one_or_none()
        if duplicate:
            fail("CONTRACT_NO_DUPLICATE", "合同编号已存在", 409)
    if "evidence_file_id" in changes and changes["evidence_file_id"] != contract.evidence_file_id:
        if attachments.files(db, contract, project):
            fail("CONTRACT_ATTACHMENT_RETAINED", "已有合同原件，不允许覆盖主附件；请追加附件", 409)
        attachments.validate_primary(db, project, changes["evidence_file_id"])
    if "party_id" in changes:
        validate_contract_party(db, project, changes["party_id"])
    contract.direction, contract.contract_role, contract.parent_contract_id = direction, role, parent_id
    for field, value in changes.items():
        setattr(contract, field, value)
    if payload.milestones is not None:
        validate_milestones(payload.milestones, contract.gross_amount)
        replace_milestones(db, contract, payload.milestones)
    audit(db, user, "exhibition.contract.update", "exhibition_contract", contract.id, before=before, after=as_dict(contract))
    db.commit()
    return contract_rows(db, project.id)


@router.get("/contracts/{contract_id}/attachments")
def list_contract_attachments(contract_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return attachments.list_files(db, user, contract_id)


@router.post("/contracts/{contract_id}/attachments", status_code=201)
async def upload_contract_attachment(contract_id: int, file: UploadFile = File(...),
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
    storage: StorageBackend = Depends(get_storage)):
    attachments.contract_context(db, user, contract_id, write=True)
    data = await file.read(attachments.MAX_BYTES + 1)
    return attachments.upload(db, storage, user, contract_id, data, file.filename or "attachment")


@router.get("/contracts/{contract_id}/attachments/{file_id}")
def download_contract_attachment(contract_id: int, file_id: int, preview: bool = False,
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
    storage: StorageBackend = Depends(get_storage)):
    return attachments.download(db, storage, user, contract_id, file_id, preview)


@router.get("/projects/{project_id}/attachments")
def list_project_attachments(project_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Project archive: every contract attachment of this project, without duplicating files."""
    project = get_project(db, project_id)
    ensure_view(db, user, project)
    contracts = db.execute(
        select(ExhibitionContract).where(ExhibitionContract.project_id == project.id).order_by(ExhibitionContract.id)
    ).scalars().all()
    rows = []
    for contract in contracts:
        for file in attachments.files(db, contract, project):
            rows.append({
                **attachments.metadata(file, contract),
                "contract_id": contract.id,
                "contract_no": contract.contract_no,
                "contract_name": contract.name,
                "contract_role": contract.contract_role,
            })
    return rows


@router.delete("/contracts/{contract_id}")
def delete_contract(contract_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    contract = db.execute(select(ExhibitionContract).where(ExhibitionContract.id == contract_id).with_for_update()).scalar_one_or_none()
    if not contract:
        fail("CONTRACT_NOT_FOUND", "合同不存在", 404)
    project = get_project_for_write(db, contract.project_id)
    fin.guard_project(project)
    ensure_edit(db, user, project, "contract")
    if db.execute(select(func.count(ExhibitionPayment.id)).where(ExhibitionPayment.contract_id == contract.id)).scalar_one():
        fail("CONTRACT_IN_USE", "合同已有收付款记录，不能删除")
    if db.execute(select(func.count(ExhibitionInvoiceLink.id)).where(ExhibitionInvoiceLink.contract_id == contract.id)).scalar_one():
        fail("CONTRACT_IN_USE", "合同已关联发票，不能删除")
    if db.execute(select(func.count(ExhibitionContract.id)).where(ExhibitionContract.parent_contract_id == contract.id)).scalar_one():
        fail("CONTRACT_HAS_AMENDMENTS", "上游收入主合同仍有关联补充协议，不能删除")
    if contract.evidence_file_id is not None or attachments.files(db, contract, project):
        fail("CONTRACT_ATTACHMENT_RETAINED", "合同已有原件，请保留合同并调整状态，不可删除", 409)
    if db.execute(select(ExhibitionExpense.id).where(ExhibitionExpense.contract_id==contract.id)).first():
        fail("CONTRACT_IN_USE","合同已关联支出明细，不能删除",409)
    before = as_dict(contract)
    db.delete(contract)
    audit(db, user, "exhibition.contract.delete", "exhibition_contract", contract_id, before=before)
    db.commit()
    return {"deleted": True}


# ---------------------------------------------------------------- budget# ---------------------------------------------------------------- budget

@router.get("/projects/{project_id}/budgets")
def get_budgets(project_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    project = get_project(db, project_id)
    ensure_view(db, user, project)
    rows = {
        line.category: line
        for line in db.execute(
            select(ExhibitionBudgetLine).where(ExhibitionBudgetLine.project_id == project_id)
        ).scalars()
    }
    committed = {
        category: total
        for category, total in db.execute(
            select(ExhibitionContract.budget_category, func.coalesce(func.sum(ExhibitionContract.gross_amount), 0))
            .where(ExhibitionContract.project_id == project_id, ExhibitionContract.direction == "expense",
                   ExhibitionContract.status.in_(operating_report.ACTIVE_CONTRACTS))
            .group_by(ExhibitionContract.budget_category)
        ).all()
    }
    actual = {
        category: total
        for category, total in db.execute(
            select(ExhibitionExpense.category, func.coalesce(func.sum(ExhibitionExpense.amount), 0))
            .where(ExhibitionExpense.project_id == project_id)
            .group_by(ExhibitionExpense.category)
        ).all()
    }
    result = []
    for category in BUDGET_CATEGORIES:
        line = rows.get(category)
        initial = line.initial_amount if line else Decimal("0")
        adjustment = line.approved_adjustment if line else Decimal("0")
        committed_amount = committed.get(category, Decimal("0"))
        actual_amount = actual.get(category, Decimal("0"))
        result.append(
            {
                "category": category,
                "initial_amount": str(initial),
                "approved_adjustment": str(adjustment),
                "budget_total": str(initial + adjustment),
                "committed_amount": str(committed_amount),
                "actual_amount": str(actual_amount),
                "remaining": str(initial + adjustment - actual_amount),
                "committed_remaining": str(initial + adjustment - committed_amount),
                "budget_configured": line is not None,
                "over_budget": line is not None and ((actual_amount > initial + adjustment) or (committed_amount > initial + adjustment)),
                "note": line.note if line else "",
            }
        )
    return result


@router.put("/projects/{project_id}/budgets")
def save_budgets(
    project_id: int,
    payload: BudgetIn,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    project = db.execute(select(ExhibitionProject).where(ExhibitionProject.id == project_id).with_for_update()).scalar_one_or_none()
    if not project: fail("PROJECT_NOT_FOUND", "会务项目不存在", 404)
    fin.guard_project(project)
    ensure_edit(db, user, project, "budget")
    seen = set()
    normalized = []
    for line in payload.lines:
        if line.category not in BUDGET_CATEGORIES:
            fail("BUDGET_CATEGORY_INVALID", f"预算分类无效：{line.category}")
        if line.category in seen:
            fail("BUDGET_CATEGORY_DUPLICATE", f"预算分类重复：{line.category}")
        seen.add(line.category)
        initial = to_money(line.initial_amount, "初始预算")
        adjustment = to_money(line.approved_adjustment, "预算调整", allow_negative=True)
        if initial + adjustment < 0:
            fail("BUDGET_NEGATIVE", "预算总额不能小于 0")
        normalized.append((line, initial, adjustment))
    existing = {
        row.category: row
        for row in db.execute(
            select(ExhibitionBudgetLine).where(ExhibitionBudgetLine.project_id == project_id)
        ).scalars()
    }
    before = [as_dict(row) for row in existing.values()]
    for line, initial, adjustment in normalized:
        row = existing.get(line.category)
        if row:
            row.initial_amount = initial
            row.approved_adjustment = adjustment
            row.note = line.note
            row.updated_by = user.id
        else:
            db.add(
                ExhibitionBudgetLine(
                    project_id=project_id,
                    category=line.category,
                    initial_amount=initial,
                    approved_adjustment=adjustment,
                    note=line.note,
                    updated_by=user.id,
                )
            )
    audit(db, user, "exhibition.budget.save", "exhibition_project", project_id, before=before, after=[item[0].model_dump() for item in normalized])
    db.commit()
    return get_budgets(project_id, db, user)


# ---------------------------------------------------------------- funding

def funding_rows(db: Session, project_id: int) -> list[dict]:
    fundings = db.execute(
        select(ExhibitionFunding).where(ExhibitionFunding.project_id == project_id).order_by(ExhibitionFunding.id)
    ).scalars().all()
    receipts: dict[int, list[dict]] = {}
    for receipt in db.execute(
        select(ExhibitionFundingReceipt)
        .where(ExhibitionFundingReceipt.funding_id.in_([f.id for f in fundings]))
        .order_by(ExhibitionFundingReceipt.received_on)
    ).scalars():
        receipts.setdefault(receipt.funding_id, []).append(as_dict(receipt))
    parties = {
        party.id: party.name
        for party in db.execute(
            select(Party).where(Party.id.in_([f.investor_party_id for f in fundings if f.investor_party_id]))
        ).scalars()
    } if any(f.investor_party_id for f in fundings) else {}
    result = []
    for funding in fundings:
        data = as_dict(funding)
        data["receipts"] = receipts.get(funding.id, [])
        data["received_amount"] = str(sum(Decimal(item["amount"]) for item in data["receipts"]))
        data["outstanding"] = str(funding.committed_amount - Decimal(data["received_amount"]))
        data["investor_party_name"] = parties.get(funding.investor_party_id) if funding.investor_party_id else None
        project=db.get(ExhibitionProject,project_id)
        result.append(funding_close.decorate(db,funding,project,fin.enrich(db,"funding",funding,project,data)))
    return result


@router.get("/projects/{project_id}/fundings")
def list_fundings(project_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    project = get_project(db, project_id)
    ensure_view(db, user, project)
    return funding_rows(db, project_id)


@router.post("/projects/{project_id}/fundings")
def create_funding(
    project_id: int,
    payload: FundingIn,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    project = db.execute(select(ExhibitionProject).where(ExhibitionProject.id==project_id).with_for_update()).scalar_one_or_none()
    if not project: fail("PROJECT_NOT_FOUND","会务项目不存在",404)
    fin.guard_project(project)
    ensure_edit(db, user, project, "funding")
    if payload.investor_party_id is not None: funding_close.party(db,project,payload.investor_party_id)
    committed = to_money(payload.committed_amount, "约定投入")
    receipts_total = sum((to_money(item.amount, "到账金额") for item in payload.receipts), Decimal("0"))
    if receipts_total > committed:
        fail("FUNDING_OVERFLOW", "实际到账合计不能超过约定投入")
    funding = ExhibitionFunding(
        project_id=project.id,
        investor_name=payload.investor_name.strip(),
        investor_party_id=payload.investor_party_id,
        committed_amount=committed,
        share_note=payload.share_note,
        agreement_file_id=payload.agreement_file_id,
        note=payload.note,
        created_by=user.id,
    )
    db.add(funding)
    db.flush()
    for item in payload.receipts:
        db.add(
            ExhibitionFundingReceipt(
                funding_id=funding.id,
                amount=to_money(item.amount, "到账金额"),
                received_on=item.received_on,
                account_name=item.account_name,
                evidence_file_id=item.evidence_file_id,
                note=item.note,
                created_by=user.id,
            )
        )
    audit(db, user, "exhibition.funding.create", "exhibition_funding", funding.id, after=as_dict(funding))
    db.commit()
    return funding_rows(db, project.id)


@router.put("/fundings/{funding_id}")
def update_funding(
    funding_id: int,
    payload: FundingPatch,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    funding = db.execute(select(ExhibitionFunding).where(ExhibitionFunding.id==funding_id).with_for_update()).scalar_one_or_none()
    if not funding:
        fail("FUNDING_NOT_FOUND", "投入资金记录不存在", 404)
    project = db.execute(select(ExhibitionProject).where(ExhibitionProject.id==funding.project_id).with_for_update()).scalar_one()
    fin.guard_project(project)
    ensure_edit(db, user, project, "funding")
    fin.assert_editable(db,"funding",funding_id,deletion=False)
    if funding_close.rows(db,project.id,funding.id): fail("FUNDING_PAYOUT_EXISTS","已有结算记录，不能直接修改合作资金",409)
    before = as_dict(funding)
    changes = payload.model_dump(exclude_unset=True, exclude={"receipts"})
    if "committed_amount" in changes:
        changes["committed_amount"] = to_money(changes["committed_amount"], "约定投入")
    if changes.get("investor_party_id") is not None: funding_close.party(db,project,changes["investor_party_id"])
    for field, value in changes.items():
        setattr(funding, field, value)
    if payload.receipts is not None:
        receipts_total = sum((to_money(item.amount, "到账金额") for item in payload.receipts), Decimal("0"))
        if receipts_total > funding.committed_amount:
            fail("FUNDING_OVERFLOW", "实际到账合计不能超过约定投入")
        db.execute(
            ExhibitionFundingReceipt.__table__.delete().where(ExhibitionFundingReceipt.funding_id == funding.id)
        )
        for item in payload.receipts:
            db.add(
                ExhibitionFundingReceipt(
                    funding_id=funding.id,
                    amount=to_money(item.amount, "到账金额"),
                    received_on=item.received_on,
                    account_name=item.account_name,
                    evidence_file_id=item.evidence_file_id,
                    note=item.note,
                    created_by=user.id,
                )
            )
    audit(db, user, "exhibition.funding.update", "exhibition_funding", funding.id, before=before, after=as_dict(funding))
    db.commit()
    return funding_rows(db, project.id)


@router.delete("/fundings/{funding_id}")
def delete_funding(funding_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    funding = db.execute(select(ExhibitionFunding).where(ExhibitionFunding.id==funding_id).with_for_update()).scalar_one_or_none()
    if not funding:
        fail("FUNDING_NOT_FOUND", "投入资金记录不存在", 404)
    project = db.execute(select(ExhibitionProject).where(ExhibitionProject.id==funding.project_id).with_for_update()).scalar_one()
    fin.guard_project(project)
    ensure_edit(db, user, project, "funding")
    fin.assert_editable(db,"funding",funding_id,deletion=True)
    if funding_close.rows(db,project.id,funding.id): fail("FUNDING_PAYOUT_EXISTS","有结算历史的合作资金不可删除",409)
    before = as_dict(funding)
    db.delete(funding)
    audit(db, user, "exhibition.funding.delete", "exhibition_funding", funding_id, before=before)
    db.commit()
    return {"deleted": True}


# ---------------------------------------------------------------- payments

def payment_rows(db: Session, project_id: int, *, session_id: int | None = None) -> list[dict]:
    query = (
        select(ExhibitionPayment, ExhibitionContract.contract_no, ExhibitionContract.name)
        .outerjoin(ExhibitionContract, ExhibitionContract.id == ExhibitionPayment.contract_id)
        .where(ExhibitionPayment.project_id == project_id)
        .order_by(ExhibitionPayment.paid_on.desc(), ExhibitionPayment.id.desc())
    )
    if session_id is not None:
        query = query.where(ExhibitionPayment.session_id == session_id)
    rows = db.execute(query).all()
    result = []
    for payment, contract_no, contract_name in rows:
        data = as_dict(payment)
        data["contract_no"] = contract_no
        data["contract_name"] = contract_name
        result.append(fin.enrich(db,"payment",payment,db.get(ExhibitionProject,project_id),data))
    return result


def check_contract_direction(db: Session, project_id: int, contract_id: int | None, direction: str) -> None:
    if contract_id is None:
        return
    contract = db.get(ExhibitionContract, contract_id)
    if not contract or contract.project_id != project_id:
        fail("CONTRACT_NOT_FOUND", "合同不属于该项目", 404)
    expected = "in" if contract.direction == "income" else "out"
    if direction != expected:
        fail("PAYMENT_DIRECTION_MISMATCH", "收付款方向必须与合同收支方向一致")


@router.get("/projects/{project_id}/payments")
def list_payments(project_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    project = get_project(db, project_id)
    ensure_view(db, user, project)
    return payment_rows(db, project_id)


@router.post("/projects/{project_id}/payments")
def create_payment(
    project_id: int,
    payload: PaymentIn,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    project = get_project_for_write(db, project_id)
    fin.guard_project(project)
    ensure_edit(db, user, project, "payment")
    check_contract_direction(db, project.id, payload.contract_id, payload.direction)
    session_id = check_session(db, project.id, payload.session_id)
    amount = to_money(payload.amount, "收付款金额")
    if payload.payer_type == "employee" and not payload.payer_user_id:
        fail("PAYER_REQUIRED", "员工垫付必须选择垫付人")
    payment = ExhibitionPayment(
        project_id=project.id,
        contract_id=payload.contract_id,
        session_id=session_id,
        direction=payload.direction,
        amount=amount,
        paid_on=payload.paid_on,
        payer_type=payload.payer_type,
        payer_user_id=payload.payer_user_id,
        counterparty=payload.counterparty,
        account_name=payload.account_name,
        note=payload.note,
        created_by=user.id,
    )
    db.add(payment)
    db.flush()
    audit(db, user, "exhibition.payment.create", "exhibition_payment", payment.id, after=as_dict(payment))
    db.commit()
    return payment_rows(db, project.id)


@router.put("/payments/{payment_id}")
def update_payment(
    payment_id: int,
    payload: PaymentPatch,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    payment = db.execute(select(ExhibitionPayment).where(ExhibitionPayment.id==payment_id).with_for_update()).scalar_one_or_none()
    if not payment:
        fail("PAYMENT_NOT_FOUND", "收付款记录不存在", 404)
    project = get_project_for_write(db, payment.project_id)
    fin.guard_project(project)
    ensure_edit(db, user, project, "payment")
    if fin.payment_used(db,payment.id):
        fail("PAYMENT_IN_USE","付款已关联支出明细，请先解除支出引用",409)
    fin.assert_editable(db,"payment",payment_id,deletion=False)
    before = as_dict(payment)
    changes = payload.model_dump(exclude_unset=True)
    if "amount" in changes:
        changes["amount"] = to_money(changes["amount"], "收付款金额")
    contract_id = changes.get("contract_id", payment.contract_id)
    direction = changes.get("direction", payment.direction)
    check_contract_direction(db, project.id, contract_id, direction)
    if "session_id" in changes:
        changes["session_id"] = check_session(db, project.id, changes["session_id"])
    payer_type = changes.get("payer_type", payment.payer_type)
    payer_user_id = changes.get("payer_user_id", payment.payer_user_id)
    if payer_type == "employee" and not payer_user_id:
        fail("PAYER_REQUIRED", "员工垫付必须选择垫付人")
    for field, value in changes.items():
        setattr(payment, field, value)
    audit(db, user, "exhibition.payment.update", "exhibition_payment", payment.id, before=before, after=as_dict(payment))
    db.commit()
    return payment_rows(db, project.id)


@router.delete("/payments/{payment_id}")
def delete_payment(payment_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    payment = db.execute(select(ExhibitionPayment).where(ExhibitionPayment.id==payment_id).with_for_update()).scalar_one_or_none()
    if not payment:
        fail("PAYMENT_NOT_FOUND", "收付款记录不存在", 404)
    project = get_project_for_write(db, payment.project_id)
    fin.guard_project(project)
    ensure_edit(db, user, project, "payment")
    if fin.payment_used(db,payment.id):
        fail("PAYMENT_IN_USE","付款已关联支出明细，请先解除支出引用",409)
    fin.assert_editable(db,"payment",payment_id,deletion=True)
    before = as_dict(payment)
    db.delete(payment)
    audit(db, user, "exhibition.payment.delete", "exhibition_payment", payment_id, before=before)
    db.commit()
    return {"deleted": True}


# ---------------------------------------------------------------- expenses

def expense_rows(
    db: Session, project_id: int | None, entity_id: int | None = None, *, session_id: int | None = None
) -> list[dict]:
    query = select(ExhibitionExpense).order_by(ExhibitionExpense.incurred_on.desc(), ExhibitionExpense.id.desc())
    if project_id is None:
        query = query.where(ExhibitionExpense.project_id.is_(None), ExhibitionExpense.entity_id == entity_id)
    else:
        query = query.where(ExhibitionExpense.project_id == project_id)
    if session_id is not None:
        query = query.where(ExhibitionExpense.session_id == session_id)
    rows = db.execute(query).scalars().all()
    users = {
        user.id: user.display_name
        for user in db.execute(
            select(User).where(User.id.in_([row.payer_user_id for row in rows if row.payer_user_id]))
        ).scalars()
    } if any(row.payer_user_id for row in rows) else {}
    result = []
    for row in rows:
        data = as_dict(row)
        data["payer_user_name"] = users.get(row.payer_user_id) if row.payer_user_id else None
        project=db.get(ExhibitionProject,row.project_id) if row.project_id else None
        result.append(refs.decorate(db,row,project,fin.enrich(db,"expense",row,project,data)))
    return result


def resolve_expense_scope(db: Session, project_id: int | None, entity_id: int | None) -> tuple[int, int]:
    if project_id is not None:
        project = get_project(db, project_id)
        return project.entity_id, project.business_line_id
    if entity_id is None:
        fail("ENTITY_REQUIRED", "团队公共费用必须指定经营主体")
    entity = db.get(Entity, entity_id)
    if not entity or not entity.is_active:
        fail("ENTITY_INVALID", "经营主体无效")
    line = find_line(db, "exhibition")
    return entity.id, line.id


def expense_payers(db, user, entity_id, line_id, project_id=None):
    # The named account archive is the authoritative employee/payee list.
    # Project and business-line membership controls who may record the expense,
    # not which employee may be recorded as the person who paid it.
    return db.execute(select(User).where(User.is_active.is_(True))
        .order_by(User.display_name,User.id)).scalars().all()


@router.get("/projects/{project_id}/expense-payers")
def list_expense_payers(project_id: int, db: Session=Depends(get_db), user: CurrentUser=Depends(get_current_user)):
    project=get_project(db,project_id)
    ensure_edit(db,user,project,"expense")
    return [{"id":p.id,"name":p.display_name} for p in expense_payers(db,user,project.entity_id,project.business_line_id,project.id)]


@router.get("/expenses/{expense_id}/payer-splits")
def get_expense_payer_splits(expense_id:int,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    expense,project=refs.scope(db,user,expense_id)
    rows=db.execute(select(ExhibitionExpensePayerSplit).where(ExhibitionExpensePayerSplit.expense_id==expense.id)
        .order_by(ExhibitionExpensePayerSplit.id)).scalars().all()
    return [{"id":r.id,"payer_type":r.payer_type,"payer_user_id":r.payer_user_id,"amount":str(r.amount),
        "reimbursement_intent":r.reimbursement_intent,"note":r.note} for r in rows]


@router.put("/expenses/{expense_id}/payer-splits")
def put_expense_payer_splits(expense_id:int,payload:ExpensePayerSplitsIn,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    expense,project=refs.scope(db,user,expense_id,write=True)
    if not payload.splits or sum((to_money(x.amount,"分摊金额") for x in payload.splits),Decimal("0"))!=expense.amount:
        fail("PAYER_SPLIT_TOTAL","各付款份额合计必须等于费用金额")
    if any(x.amount <= 0 or x.amount != x.amount.quantize(Decimal("0.01")) for x in payload.splits):
        fail("PAYER_SPLIT_AMOUNT", "分摊金额须为正数并精确到分")
    refs.guard_expense_advance(db, expense.id)
    employees = [x.payer_user_id for x in payload.splits if x.payer_type == "employee" and x.reimbursement_intent == "pending"]
    if len(employees) != len(set(employees)):
        fail("DUPLICATE_EMPLOYEE_SHARE", "请合并同一垫付人的待报销份额")
    old=db.execute(select(ExhibitionExpensePayerSplit).where(ExhibitionExpensePayerSplit.expense_id==expense.id)
        .with_for_update()).scalars().all()
    if db.execute(select(fin.Link.id).where(fin.Link.expense_id==expense.id).limit(1)).first():
        fail("PAYER_SPLIT_IN_USE","已有付款或报销核销记录，不能改动分摊；请先按财务更正流程解除")
    before=[{"id":x.id,"payer_type":x.payer_type,"payer_user_id":x.payer_user_id,"amount":str(x.amount),"reimbursement_intent":x.reimbursement_intent} for x in old]
    for x in old:db.delete(x)
    db.flush()
    prepared=[]
    for share in payload.splits:
        amount=to_money(share.amount,"分摊金额")
        if share.payer_type=="employee":
            intent=expense_payment_intent(db,user,expense.entity_id,expense.business_line_id,expense.project_id,
                share.payer_type,share.payer_user_id,share.reimbursement_intent)
        else:
            intent=expense_payment_intent(db,user,expense.entity_id,expense.business_line_id,expense.project_id,
                share.payer_type,None,"none")
        prepared.append(ExhibitionExpensePayerSplit(expense_id=expense.id,payer_type=share.payer_type,
            payer_user_id=share.payer_user_id if share.payer_type=="employee" else None,amount=amount,
            reimbursement_intent=intent,note=share.note,created_by=user.id))
    db.add_all(prepared)
    expense.payer_type="mixed";expense.payer_user_id=None;expense.reimbursement_status="none"
    db.execute(ExhibitionInvoiceLink.__table__.update().where(ExhibitionInvoiceLink.expense_id==expense.id)
        .values(payer_type="mixed",payer_user_id=None,reimbursement_intent="none"))
    audit(db,user,"exhibition.expense.payer_splits","exhibition_expense",expense.id,before=before,
        after=[x.model_dump() for x in payload.splits])
    db.commit()
    return get_expense_payer_splits(expense.id,db,user)


def expense_payment_intent(db,user,entity_id,line_id,project_id,payer_type,payer_user_id,status):
    if payer_type not in {"company","project_fund","employee","other"} or status not in {"none","pending","self_paid","reimbursed"}:
        fail("PAYER_INTENT","请选择有效付款来源和报销要求")
    if status=="reimbursed":
        fail("USE_FINANCE_SETTLEMENT","已报销必须由财务核销事实确认",409)
    if payer_type=="employee":
        if not payer_user_id:
            fail("PAYER_REQUIRED","员工垫付必须选择垫付人")
        if not any(p.id==payer_user_id for p in expense_payers(db,user,entity_id,line_id,project_id)):
            fail("PAYER_SCOPE","请选择已授权本业务或项目的有效垫付人员")
        return "pending" if status=="none" else status
    if payer_user_id is not None or status!="none":
        fail("PAYER_INTENT","非个人付款无需报销，不能指定个人垫付人")
    return "none"


@router.get("/expenses")
def list_expenses(
    project_id: int | None = None,
    scope: Literal["project", "team"] = "project",
    entity_id: int | None = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    if scope == "team":
        entity, line = resolve_expense_scope(db, None, entity_id)
        if not (
            "owner" in user.roles
            or user.roles & (FINANCE_ROLES | AUDIT_ROLES)
            or ("ops_clerk" in user.roles and (entity, line) in line_grants(db, user.id))
        ):
            fail("FORBIDDEN", "无权查看会务团队公共费用", 403)
        return expense_rows(db, None, entity)
    if project_id is None:
        fail("PROJECT_REQUIRED", "请选择会务项目")
    project = get_project(db, project_id)
    ensure_view(db, user, project)
    return expense_rows(db, project.id)


@router.post("/expenses")
def create_expense(payload: ExpenseIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    entity_id, line_id = resolve_expense_scope(db, payload.project_id, payload.entity_id)
    if payload.project_id is not None:
        project=get_project_for_write(db,payload.project_id)
        fin.guard_project(project)
        ensure_edit(db,user,project,"expense")
    else:
        ensure_team_edit(db, user, entity_id, line_id)
    if payload.category not in BUDGET_CATEGORIES:
        fail("BUDGET_CATEGORY_INVALID", "费用分类无效")
    if payload.project_id is None and payload.session_id is not None:
        fail("SESSION_PROJECT_MISMATCH", "团队费用不能归属会务场次", 422)
    status = expense_payment_intent(db,user,entity_id,line_id,payload.project_id,payload.payer_type,
        payload.payer_user_id,payload.reimbursement_status)
    expense = ExhibitionExpense(
        entity_id=entity_id,
        business_line_id=line_id,
        project_id=payload.project_id,
        session_id=check_session(db, payload.project_id, payload.session_id),
        category=payload.category,
        amount=to_money(payload.amount, "费用金额"),
        incurred_on=payload.incurred_on,
        description=payload.description,
        payer_type=payload.payer_type,
        payer_user_id=payload.payer_user_id,
        reimbursement_status=status,
        evidence_file_id=payload.evidence_file_id,
        note=payload.note,
        created_by=user.id,
    )
    db.add(expense)
    db.flush()
    audit(db, user, "exhibition.expense.create", "exhibition_expense", expense.id, after=as_dict(expense))
    db.commit()
    return expense_rows(db, payload.project_id, entity_id)


@router.get("/expenses/{expense_id}/reference-candidates")
def expense_reference_candidates(expense_id:int,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    return refs.candidates(db,user,expense_id)


@router.put("/expenses/{expense_id}/references")
def save_expense_references(expense_id:int,payload:refs.ReferencesIn,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    return refs.save(db,user,expense_id,payload)


@router.put("/expenses/{expense_id}")
def update_expense(
    expense_id: int,
    payload: ExpensePatch,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    expense = db.execute(select(ExhibitionExpense).where(ExhibitionExpense.id==expense_id).with_for_update()).scalar_one_or_none()
    if not expense:
        fail("EXPENSE_NOT_FOUND", "费用记录不存在", 404)
    if expense.project_id is not None:
        project=get_project_for_write(db,expense.project_id)
        fin.guard_project(project)
        ensure_edit(db,user,project,"expense")
    else:
        ensure_team_edit(db, user, expense.entity_id, expense.business_line_id)
    fin.assert_editable(db,"expense",expense_id,deletion=False)
    before = as_dict(expense)
    changes = payload.model_dump(exclude_unset=True)
    if changes.get("reimbursement_status")=="reimbursed":fail("USE_FINANCE_SETTLEMENT","已报销必须由财务核销事实确认",409)
    if fin.expense_payment_ids(db,expense) or db.execute(select(ExhibitionInvoiceLink.id).where(
            ExhibitionInvoiceLink.expense_id==expense.id).limit(1)).first():
        if any(k in changes and changes[k]!=getattr(expense,k) for k in ("amount","payer_type","payer_user_id","reimbursement_status")):
            fail("EXPENSE_REFERENCE_IN_USE","费用已关联发票或付款，请先核对解除关联后再修改金额或付款性质",409)
    if expense.payer_type=="mixed" and any(k in changes for k in ("amount","payer_type","payer_user_id","reimbursement_status")):
        fail("PAYER_SPLITS_REQUIRED","混合付款费用请在付款份额中维护承担方，不能直接修改整笔付款性质")
    if "category" in changes and changes["category"] not in BUDGET_CATEGORIES:
        fail("BUDGET_CATEGORY_INVALID", "费用分类无效")
    if "amount" in changes:
        changes["amount"] = to_money(changes["amount"], "费用金额")
    if "session_id" in changes:
        changes["session_id"] = check_session(db, expense.project_id, changes["session_id"])
    payer_type = changes.get("payer_type", expense.payer_type)
    payer_user_id = changes.get("payer_user_id", expense.payer_user_id)
    if any(k in changes for k in ("payer_type","payer_user_id","reimbursement_status")):
        changes["reimbursement_status"]=expense_payment_intent(db,user,expense.entity_id,expense.business_line_id,
            expense.project_id,payer_type,payer_user_id,changes.get("reimbursement_status",expense.reimbursement_status))
    for field, value in changes.items():
        setattr(expense, field, value)
    audit(db, user, "exhibition.expense.update", "exhibition_expense", expense.id, before=before, after=as_dict(expense))
    db.commit()
    return expense_rows(db, expense.project_id, expense.entity_id)


@router.delete("/expenses/{expense_id}")
def delete_expense(expense_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    expense = db.execute(select(ExhibitionExpense).where(ExhibitionExpense.id==expense_id).with_for_update()).scalar_one_or_none()
    if not expense:
        fail("EXPENSE_NOT_FOUND", "费用记录不存在", 404)
    if expense.project_id is not None:
        project=get_project_for_write(db,expense.project_id)
        fin.guard_project(project)
        ensure_edit(db,user,project,"expense")
    else:
        ensure_team_edit(db, user, expense.entity_id, expense.business_line_id)
    fin.assert_editable(db,"expense",expense_id,deletion=True)
    if fin.expense_payment_ids(db,expense) or db.execute(select(ExhibitionInvoiceLink.id).where(
            ExhibitionInvoiceLink.expense_id==expense.id).limit(1)).first():
        fail("EXPENSE_REFERENCE_IN_USE","已有发票或付款关联，请先解除关联",409)
    before = as_dict(expense)
    db.delete(expense)
    audit(db, user, "exhibition.expense.delete", "exhibition_expense", expense_id, before=before)
    db.commit()
    return {"deleted": True}


# ---------------------------------------------------------------- tasks

@router.get("/projects/{project_id}/tasks")
def list_tasks(project_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    project = get_project(db, project_id)
    ensure_view(db, user, project)
    rows = db.execute(
        select(ExhibitionTask, User.display_name)
        .outerjoin(User, User.id == ExhibitionTask.assignee_user_id)
        .where(ExhibitionTask.project_id == project_id)
        .order_by(ExhibitionTask.status, ExhibitionTask.due_on.nullslast(), ExhibitionTask.id)
    ).all()
    result = []
    for task, assignee in rows:
        data = as_dict(task)
        data["assignee_name"] = assignee
        result.append(data)
    return result


@router.post("/projects/{project_id}/tasks")
def create_task(
    project_id: int,
    payload: TaskIn,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    project = get_project_for_write(db, project_id)
    ensure_edit(db, user, project, "task")
    task = ExhibitionTask(
        project_id=project.id,
        title=payload.title.strip(),
        assignee_user_id=payload.assignee_user_id,
        due_on=payload.due_on,
        status=payload.status,
        note=payload.note,
        created_by=user.id,
    )
    db.add(task)
    db.flush()
    audit(db, user, "exhibition.task.create", "exhibition_task", task.id, after=as_dict(task))
    db.commit()
    return list_tasks(project_id, db, user)


@router.put("/tasks/{task_id}")
def update_task(
    task_id: int,
    payload: TaskPatch,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    task = db.get(ExhibitionTask, task_id)
    if not task:
        fail("TASK_NOT_FOUND", "任务不存在", 404)
    project = get_project_for_write(db, task.project_id)
    ensure_edit(db, user, project, "task")
    before = as_dict(task)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(task, field, value)
    audit(db, user, "exhibition.task.update", "exhibition_task", task.id, before=before, after=as_dict(task))
    db.commit()
    return list_tasks(project.id, db, user)


@router.delete("/tasks/{task_id}")
def delete_task(task_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    task = db.get(ExhibitionTask, task_id)
    if not task:
        fail("TASK_NOT_FOUND", "任务不存在", 404)
    project = get_project_for_write(db, task.project_id)
    ensure_edit(db, user, project, "task")
    before = as_dict(task)
    db.delete(task)
    audit(db, user, "exhibition.task.delete", "exhibition_task", task_id, before=before)
    db.commit()
    return {"deleted": True}


# ---------------------------------------------------------------- invoices

def invoice_rows(db: Session, project_id: int) -> list[dict]:
    statement = (
        select(
            biz_classify.c.id.label("claim_id"),
            biz_classify.c.net,
            biz_classify.c.tax,
            biz_classify.c.created_at.label("claimed_at"),
            Invoice.id.label("invoice_id"),
            Invoice.invoice_no,
            Invoice.issue_date,
            Invoice.counterparty_name,
            Invoice.currency_code.label("currency"),
            Invoice.tax_status,
            Invoice.direction,
            Invoice.entity_id,
            Entity.name.label("entity_name"),
            Invoice.remark.label("invoice_remark"),
            Invoice.is_red,
            Invoice.original_invoice_no,
            Invoice.total_amount.label("invoice_total_amount"),
            (biz_classify.c.net + biz_classify.c.tax).label("total"),
            biz_alloc.c.id.label("allocation_id"),
            biz_alloc.c.business_line_id.label("business_line_id"),
            biz_classify.c.target_id.label("target_id"),
            biz_targets.c.code.label("target_code"),
            biz_targets.c.name.label("target_name"),
            func.coalesce(ExhibitionInvoiceLink.contract_id,ExhibitionExpense.contract_id).label("contract_id"),
            ExhibitionInvoiceLink.expense_id,
            ExhibitionInvoiceLink.account_id,
            func.coalesce(ExhibitionExpense.payer_type,ExhibitionInvoiceLink.payer_type).label("payer_type"),
            func.coalesce(ExhibitionExpense.payer_user_id,ExhibitionInvoiceLink.payer_user_id).label("payer_user_id"),
            User.display_name.label("payer_user_name"),
            func.coalesce(ExhibitionExpense.reimbursement_status,ExhibitionInvoiceLink.reimbursement_intent).label("reimbursement_intent"),
            ExhibitionInvoiceLink.note.label("link_note"),
            Account.code.label("account_code"),
            Account.name.label("account_name"),
        )
        .select_from(biz_classify)
        .join(biz_alloc, biz_alloc.c.id == biz_classify.c.allocation_id)
        .join(Invoice, Invoice.id == biz_alloc.c.invoice_id)
        .join(Entity, Entity.id == Invoice.entity_id)
        .join(biz_targets, biz_targets.c.id == biz_classify.c.target_id)
        .join(ExhibitionTargetLink, ExhibitionTargetLink.target_id == biz_targets.c.id)
        .outerjoin(
            ExhibitionInvoiceLink,
            and_(ExhibitionInvoiceLink.claim_id == biz_classify.c.id, ExhibitionInvoiceLink.project_id == project_id),
        )
        .outerjoin(ExhibitionExpense,ExhibitionExpense.id==ExhibitionInvoiceLink.expense_id)
        .outerjoin(User,User.id==func.coalesce(ExhibitionExpense.payer_user_id,ExhibitionInvoiceLink.payer_user_id))
        .outerjoin(Account, Account.id == ExhibitionInvoiceLink.account_id)
        .where(ExhibitionTargetLink.project_id == project_id, biz_classify.c.active.is_(True), biz_alloc.c.active.is_(True))
        .order_by(biz_classify.c.id.desc())
    )
    raw_rows = db.execute(statement).mappings().all()
    invoice_ids = sorted({int(r["invoice_id"]) for r in raw_rows})
    lines_by_inv: dict[int, list[tuple[str | None, Decimal | None]]] = {}
    red_refs: dict[int, list[tuple[str, Decimal]]] = {}
    if invoice_ids:
        for inv_id, item_name, tax_rate in db.execute(
            select(InvoiceLine.invoice_id, InvoiceLine.item_name, InvoiceLine.tax_rate)
            .where(InvoiceLine.invoice_id.in_(invoice_ids))
            .order_by(InvoiceLine.invoice_id, InvoiceLine.line_no)
        ).all():
            lines_by_inv.setdefault(int(inv_id), []).append((item_name, tax_rate))
        for orig_id, red_no, red_amt in db.execute(
            select(Invoice.original_invoice_id, Invoice.invoice_no, Invoice.total_amount).where(
                Invoice.original_invoice_id.in_(invoice_ids),
                Invoice.is_red.is_(True),
                Invoice.tax_status != "void",
            )
        ).all():
            if orig_id is not None:
                red_refs.setdefault(int(orig_id), []).append((red_no, abs(Decimal(red_amt))))

    result: list[dict] = []
    for row in raw_rows:
        item = {key: plain(value) for key, value in row.items()}
        inv_id = int(row["invoice_id"])
        inv_lines = lines_by_inv.get(inv_id, [])
        item["item_summary"] = "；".join([name for name, _ in inv_lines if name]) or (row["invoice_remark"] or "—")
        item["tax_rates"] = sorted({str(rate) for _, rate in inv_lines if rate is not None})
        refs = red_refs.get(inv_id, [])
        flushed = sum((amt for _, amt in refs), Decimal("0"))
        inv_total = abs(Decimal(row["invoice_total_amount"] or 0))
        if row["is_red"]:
            red_status, red_flushed = "red", inv_total
        elif flushed <= Decimal("0"):
            red_status, red_flushed = "none", Decimal("0")
        elif flushed >= inv_total:
            red_status, red_flushed = "full", flushed
        else:
            red_status, red_flushed = "partial", flushed
        item["red_offset_status"] = red_status
        item["red_flushed_amount"] = str(red_flushed)
        item["red_offset_invoice_nos"] = [no for no, _ in refs]
        item.pop("invoice_remark", None)
        item.pop("invoice_total_amount", None)
        result.append(item)
    return result


@router.get("/projects/{project_id}/invoices")
def list_project_invoices(project_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    project = get_project(db, project_id)
    ensure_view(db, user, project)
    return invoice_rows(db, project_id)


@router.post("/projects/{project_id}/invoices/{claim_id}/register-expense")
def register_invoice_expense(project_id: int, claim_id: int, payload: InvoiceExpenseFromIn,
        db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Explicitly turn a claimed input invoice into one project expense record.

    This creates no journal or bank transaction. It only reuses the invoice as
    the expense's evidence, carrying payer/reimbursement intent into the normal
    expense and finance-reconciliation workflow.
    """
    project = get_project_for_write(db, project_id)
    fin.guard_project(project)
    ensure_edit(db, user, project, "expense")
    if payload.category not in BUDGET_CATEGORIES:
        fail("BUDGET_CATEGORY_INVALID", "费用分类无效")
    claim = db.execute(select(biz_classify).where(
        biz_classify.c.id == claim_id, biz_classify.c.active.is_(True)).with_for_update()).mappings().first()
    if not claim:
        fail("CLAIM_NOT_FOUND", "发票领取记录不存在或已撤回", 404)
    project_target = db.execute(select(ExhibitionTargetLink).where(
        ExhibitionTargetLink.target_id == claim["target_id"], ExhibitionTargetLink.project_id == project_id
    )).scalar_one_or_none()
    if not project_target:
        fail("CLAIM_NOT_IN_PROJECT", "该发票不属于当前项目", 403)
    allocation = db.execute(select(biz_alloc).where(
        biz_alloc.c.id == claim["allocation_id"], biz_alloc.c.active.is_(True))).mappings().first()
    invoice = db.get(Invoice, allocation["invoice_id"]) if allocation else None
    if not allocation or not invoice:
        fail("INVOICE_NOT_FOUND", "原始发票不存在或已失效", 404)
    if invoice.direction != "input" or invoice.is_red or invoice.tax_status == "void":
        fail("EXPENSE_INVOICE_INVALID", "只有有效的取得蓝字发票可以登记项目支出", 409)
    if invoice.currency_code != project.budget_currency:
        fail("EXPENSE_CURRENCY_MISMATCH", "发票币种与项目业务币种不一致", 422)
    from app.modules.business_bridge.router import lock_invoice_families
    lock_invoice_families(db, [invoice.id])
    link = db.execute(select(ExhibitionInvoiceLink).where(
        ExhibitionInvoiceLink.claim_id == claim_id, ExhibitionInvoiceLink.project_id == project_id
    ).with_for_update()).scalar_one_or_none()
    if not link:
        fail("INVOICE_LINK_REQUIRED", "请先将发票领取到本项目", 409)
    if link.expense_id is not None:
        return expense_rows(db, project_id)
    contract_id = link.contract_id
    if contract_id is not None:
        contract = db.get(ExhibitionContract, contract_id)
        if not contract or contract.project_id != project_id or contract.direction != "expense":
            fail("EXPENSE_CONTRACT_SCOPE", "发票关联的合同不是本项目支出合同，不能转为费用", 409)
    payer_status = expense_payment_intent(db, user, project.entity_id, project.business_line_id, project.id,
        link.payer_type, link.payer_user_id, link.reimbursement_intent)
    amount = to_money(claim["net"] + claim["tax"], "发票含税金额")
    description = (f"发票 {invoice.invoice_no} · {invoice.counterparty_name or '往来单位未填写'}")[:300]
    session_id = check_session(db, project.id, payload.session_id)
    expense = ExhibitionExpense(project_id=project.id, entity_id=project.entity_id,
        business_line_id=project.business_line_id, contract_id=contract_id, category=payload.category,
        session_id=session_id, amount=amount, incurred_on=invoice.issue_date, description=description,
        payer_type=link.payer_type, payer_user_id=link.payer_user_id, reimbursement_status=payer_status,
        note=f"由已领取发票 {invoice.invoice_no} 登记；未生成凭证或银行流水", created_by=user.id)
    db.add(expense)
    db.flush()
    refs.set_invoice(db, user, expense, project, claim_id, contract_id)
    audit(db, user, "exhibition.invoice.register_expense", "exhibition_invoice", claim_id,
        after={"expense_id": expense.id, "category": expense.category, "amount": str(expense.amount),
               "payer_type": expense.payer_type, "payer_user_id": expense.payer_user_id})
    db.commit()
    return expense_rows(db, project_id)


def _guard_claim_invoice(db, claim_id):
    from app.modules.business_bridge.router import invoice, guard, version
    iid = db.scalar(select(biz_alloc.c.invoice_id).join_from(
        biz_alloc, biz_classify, biz_classify.c.allocation_id == biz_alloc.c.id
    ).where(biz_classify.c.id == claim_id, biz_classify.c.active.is_(True), biz_alloc.c.active.is_(True)))
    if not iid:
        fail("CLAIM_NOT_FOUND", "发票领取记录不存在或已撤回", 404)
    inv = invoice(db, iid, True)
    db.refresh(inv)
    guard(db, inv, version(db, iid), allow_unopened=True)


@router.put("/projects/{project_id}/invoices/{claim_id}")
def link_project_invoice(project_id: int, claim_id: int, payload: InvoiceLinkIn,
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    ensure_edit(db, user, get_project(db, project_id), "invoice")
    _guard_claim_invoice(db, claim_id)
    return link_project_invoice_impl(project_id, claim_id, payload, db, user)


def link_project_invoice_impl(project_id: int, claim_id: int, payload: InvoiceLinkIn, db: Session, user: CurrentUser, *, commit: bool = True):
    project = get_project(db, project_id)
    fin.guard_project(project)
    ensure_edit(db, user, project, "invoice")
    if payload.contract_id is not None and payload.expense_id is not None:
        fail("INVOICE_LINK_TARGET_CONFLICT", "一张发票只能关联一个本项目合同或一条费用事项")
    claim = db.execute(select(biz_classify).where(
        biz_classify.c.id == claim_id, biz_classify.c.active.is_(True)
    )).mappings().first()
    if not claim:
        fail("CLAIM_NOT_FOUND", "发票领取记录不存在或已撤回", 404)
    target = db.execute(select(ExhibitionTargetLink).where(
        ExhibitionTargetLink.target_id == claim["target_id"], ExhibitionTargetLink.project_id == project_id
    )).scalar_one_or_none()
    if not target:
        fail("CLAIM_NOT_IN_PROJECT", "该发票不属于当前项目", 403)
    invoice = db.execute(
        select(Invoice).select_from(biz_classify)
        .join(biz_alloc, biz_alloc.c.id == biz_classify.c.allocation_id)
        .join(Invoice, Invoice.id == biz_alloc.c.invoice_id)
        .where(biz_classify.c.id == claim_id, biz_classify.c.active.is_(True), biz_alloc.c.active.is_(True))
    ).scalar_one_or_none()
    if not invoice:
        fail("INVOICE_NOT_FOUND", "原始发票不存在或已失效", 404)
    payer_fields = {"payer_type", "payer_user_id", "reimbursement_intent"} & payload.model_fields_set
    payer_values = None
    if payer_fields:
        from .router import expense_payment_intent as validate_expense_payment_intent
        ensure_edit(db, user, project, "expense")
        payer_type = payload.payer_type or "company"
        payer_user_id = payload.payer_user_id
        reimbursement_intent = payload.reimbursement_intent or "none"
        if payer_type == "employee" and invoice.direction != "input":
            fail("PAYER_ONLY_INPUT", "个人垫付及报销登记仅适用于取得发票", 422)
        payer_values = (payer_type, payer_user_id, validate_expense_payment_intent(db,user,project.entity_id,
            project.business_line_id,project.id,payer_type,payer_user_id,reimbursement_intent))
    if payload.contract_id is not None:
        if invoice.tax_status == "void":
            fail("INVOICE_VOID", "作废发票不能关联合同，请先完成财务复核", 409)
        if invoice.currency_code != project.budget_currency:
            fail("INVOICE_CONTRACT_CURRENCY", "发票币种与会议业务币种不一致", 422)
        contract = db.get(ExhibitionContract, payload.contract_id)
        if not contract or contract.project_id != project_id:
            fail("CONTRACT_NOT_FOUND", "合同不属于该项目", 404)
        if contract.status in {"completed", "terminated"}:
            fail("CONTRACT_CLOSED", "合同已完成或终止，不能再领取发票", 409)
        expected = "output" if contract.direction == "income" else "input"
        if invoice.direction != expected:
            fail("INVOICE_CONTRACT_DIRECTION", "开具发票只能关联收入合同，取得发票只能关联支出合同", 422)
    if payload.account_id is not None:
        account = db.get(Account, payload.account_id)
        allowed_categories = {"revenue"} if invoice.direction == "output" else {"cost", "expense"}
        if not account or not account.is_active or account.category not in allowed_categories:
            fail("INVOICE_ACCOUNT_INVALID", "所选科目不存在、已停用或与合同方向不匹配", 422)
        has_active_child = db.execute(select(Account.id).where(
            Account.parent_code == account.code
        ).limit(1)).first()
        if has_active_child:
            fail("INVOICE_ACCOUNT_NOT_POSTABLE", "请选择可记账的末级会计科目", 422)
    if payload.expense_id is not None:
        expense,locked_project=refs.scope(db,user,payload.expense_id,write=True)
        if not locked_project or expense.project_id!=project_id:
            fail("EXPENSE_NOT_FOUND","费用事项不属于该项目",404)
        existing=db.execute(select(ExhibitionInvoiceLink).where(ExhibitionInvoiceLink.expense_id==expense.id)).scalars().all()
        if any(item.claim_id!=claim_id for item in existing):
            fail("EXPENSE_INVOICE_USED","该支出已关联其他发票，请在支出明细中更正",409)
        refs.set_invoice(db,user,expense,locked_project,claim_id,expense.contract_id)
        audit(db,user,"exhibition.invoice.link","exhibition_invoice",claim_id,after=payload.model_dump())
        if commit:
            db.commit()
            return invoice_rows(db,project_id)
        return None
    from app.modules.business_bridge.router import lock_invoice_families
    lock_invoice_families(db,[invoice.id])
    project=get_project_for_write(db,project_id)
    ensure_edit(db,user,project,"invoice")
    # Revalidate the target after acquiring the project lock.
    if payload.contract_id is not None:
        contract=db.execute(select(ExhibitionContract).where(ExhibitionContract.id==payload.contract_id).execution_options(populate_existing=True)).scalar_one_or_none()
        db.refresh(invoice)
        if not contract or contract.project_id!=project_id:
            fail("CONTRACT_NOT_FOUND","合同不属于该项目",404)
        if contract.status in {"completed", "terminated"}:
            fail("CONTRACT_CLOSED", "合同已完成或终止，不能再领取发票", 409)
        if invoice.tax_status=="void" or invoice.currency_code!=project.budget_currency or invoice.direction!=("output" if contract.direction=="income" else "input"):
            fail("INVOICE_CONTRACT_INVALID","发票状态、币种或方向已变化，请重新核对",409)
    if not db.execute(select(biz_classify.c.id).join(biz_alloc,biz_alloc.c.id==biz_classify.c.allocation_id).where(
        biz_classify.c.id==claim_id,biz_classify.c.active.is_(True),biz_alloc.c.active.is_(True))).first():
        fail("CLAIM_NOT_FOUND","发票领取记录已变化，请重新核对",409)
    link = db.execute(select(ExhibitionInvoiceLink).where(
        ExhibitionInvoiceLink.claim_id == claim_id
    )).scalar_one_or_none()
    if link and link.project_id != project_id:
        fail("CLAIM_LINK_CONFLICT", "该发票已关联其他项目", 409)
    if link and link.expense_id is not None:
        fail("EXPENSE_REFERENCE_IN_USE","请从支出明细更正发票关联",409)
    if link:
        link.contract_id, link.expense_id, link.note = payload.contract_id, payload.expense_id, payload.note
        if "account_id" in payload.model_fields_set:
            link.account_id = payload.account_id
        if "payer_type" in payload.model_fields_set:
            link.payer_type = payload.payer_type or "company"
        if "payer_user_id" in payload.model_fields_set:
            link.payer_user_id = payload.payer_user_id
        if "reimbursement_intent" in payload.model_fields_set:
            link.reimbursement_intent = payload.reimbursement_intent or "none"
        if payer_values:
            link.payer_type, link.payer_user_id, link.reimbursement_intent = payer_values
    else:
        db.add(ExhibitionInvoiceLink(project_id=project_id, claim_id=claim_id,
            contract_id=payload.contract_id, expense_id=payload.expense_id,
            account_id=payload.account_id, note=payload.note, created_by=user.id,
            payer_type=payer_values[0] if payer_values else "company",
            payer_user_id=payer_values[1] if payer_values else None,
            reimbursement_intent=payer_values[2] if payer_values else "none"))
    audit(db, user, "exhibition.invoice.link", "exhibition_invoice", claim_id, after=payload.model_dump())
    if commit:
        db.commit()
        return invoice_rows(db, project_id)
    return None


@router.delete("/projects/{project_id}/invoices/{claim_id}")
def unlink_project_invoice(
    project_id: int, claim_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)
):
    ensure_edit(db, user, get_project(db, project_id), "invoice")
    _guard_claim_invoice(db, claim_id)
    project = get_project_for_write(db, project_id)
    ensure_edit(db, user, project, "invoice")
    link = db.execute(
        select(ExhibitionInvoiceLink).where(
            ExhibitionInvoiceLink.claim_id == claim_id, ExhibitionInvoiceLink.project_id == project_id
        )
    ).scalar_one_or_none()
    if not link:
        fail("LINK_NOT_FOUND", "发票关联不存在", 404)
    if link.expense_id is not None:
        fail("EXPENSE_REFERENCE_IN_USE","请从支出明细解除发票关联",409)
    db.delete(link)
    audit(db, user, "exhibition.invoice.unlink", "exhibition_invoice", claim_id)
    db.commit()
    return invoice_rows(db, project_id)


# ---------------------------------------------------------------- settlement

@router.get("/operating-overview")
def meeting_operating_overview(
    period: str | None = Query(None, pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$"),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    query = select(ExhibitionProject).order_by(ExhibitionProject.entity_id, ExhibitionProject.id)
    condition = visible_filter(db, user)
    if condition is not None:
        query = query.where(condition)
    rows = []
    totals = {}
    for project in db.execute(query).scalars():
        entity = db.get(Entity, project.entity_id)
        result = operating_report.accounting(db, project, period)
        row = {
            "id": project.id, "entity_id": entity.id, "entity_name": entity.name,
            "project_no": project.project_no, "name": project.name, "status": project.status,
            "currency": result["currency"], "revenue": result["revenue"],
            "expense": result["expense"], "profit": result["profit"], "line_count": result["line_count"],
        }
        rows.append(row)
        key = (entity.id, result["currency"])
        total = totals.setdefault(key, {"entity_id": entity.id, "entity_name": entity.name,
            "currency": result["currency"], "project_count": 0, "booked_project_count": 0,
            "revenue": Decimal("0"), "expense": Decimal("0"), "profit": Decimal("0")})
        total["project_count"] += 1
        if result["line_count"]:
            total["booked_project_count"] += 1
            for col in ("revenue", "expense", "profit"):
                total[col] += Decimal(result[col])
    return {"period": period, "projects": rows, "totals": [
        {k: (str(v) if t["booked_project_count"] else None) if isinstance(v, Decimal) else v
         for k, v in t.items()} for t in totals.values()]}


@router.get("/projects/{project_id}/dashboard")
def project_dashboard(project_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from . import meeting_dashboard
    project = get_project(db, project_id)
    ensure_view(db, user, project)
    return meeting_dashboard.dashboard(db, project)


@router.get("/projects/{project_id}/operating-report")
def project_operating_report(
    project_id: int,
    period: str | None = Query(None, pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$"),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    project = get_project(db, project_id)
    ensure_view(db, user, project)
    return operating_report.report(db, project, period)


@router.post("/projects/{project_id}/settlement/confirm")
def confirm_project_settlement(project_id:int,payload:funding_close.CloseIn,
    db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    return funding_close.close_ordinary(db,user,project_id,payload)


@router.get("/projects/{project_id}/settlement")
def settlement(project_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    project = get_project(db, project_id)
    ensure_view(db, user, project)
    agg = aggregate(db, [project.id])[project.id]
    income = Decimal(agg["contract_income"])
    expense_commit = Decimal(agg["contract_expense"])
    actual = Decimal(agg["actual_expense"])
    paid_in = Decimal(agg["payments_in"])
    paid_out = Decimal(agg["payments_out"])
    funding_received = Decimal(agg["funding_received"])
    categories = get_budgets(project_id, db, user)
    contracts = contract_rows(db, project_id)
    expense_items = expense_rows(db, project.id)
    expense_categories = {}
    for item in expense_items:
        key = item["category"]
        row = expense_categories.setdefault(key, {"category": key, "amount": Decimal("0"), "company_amount": Decimal("0"), "personal_amount": Decimal("0")})
        amount = Decimal(item["amount"])
        row["amount"] += amount
        if item["payer_type"]=="mixed":
            for split in item.get("payer_splits",[]):
                row["personal_amount" if split["payer_type"]=="employee" else "company_amount"] += Decimal(split["amount"])
        else:
            row["personal_amount" if item["payer_type"] == "employee" else "company_amount"] += amount
    pending_reimbursements = [
        {"expense_id": int(item["id"]), "description": item["description"], "payer_user_id": item["payer_user_id"],
         "payer_user_name": item.get("payer_user_name"), "session_id": item.get("session_id"),
         "amount": item["amount"], "pending_amount": item["unpaid_amount"],
         "finance_state": item["finance_state"], "incurred_on": item["incurred_on"]}
        for item in expense_items
        if item["payer_type"] == "employee" and item["reimbursement_status"] != "self_paid"
        and item["finance_state"] != "reimbursed"
    ]
    for item in expense_items:
        if item["payer_type"]!="mixed":continue
        for split in item.get("payer_splits",[]):
            if split["payer_type"]=="employee" and split["reimbursement_intent"]=="pending":
                reimbursed=sum((Decimal(link["amount"]) for link in split.get("finance_links",[])
                    if link["state"]=="reimbursed"),Decimal("0"))
                pending=max(Decimal(split["amount"])-reimbursed,Decimal("0"))
                if pending:
                    pending_reimbursements.append({"expense_id":int(item["id"]),"description":item["description"],
                        "payer_user_id":split["payer_user_id"],"payer_user_name":split.get("payer_user_name"),
                        "session_id":item["session_id"],"amount":split["amount"],"pending_amount":str(pending),
                        "finance_state":"awaiting_submission","incurred_on":item["incurred_on"]})
    pending_people = {item["payer_user_id"] for item in pending_reimbursements if item["payer_user_id"] is not None}
    company_paid_total=Decimal("0");company_due_total=Decimal("0")
    for item in expense_items:
        if item["payer_type"]=="mixed":
            for split in item.get("payer_splits",[]):
                if split["payer_type"]=="employee":continue
                paid=sum((Decimal(link["amount"]) for link in split.get("finance_links",[]) if link["state"]=="verified"),Decimal("0"))
                company_paid_total+=paid;company_due_total+=max(Decimal(split["amount"])-paid,Decimal("0"))
        elif item["payer_type"]!="employee":
            company_paid_total+=Decimal(item["paid_amount"]);company_due_total+=Decimal(item["unpaid_amount"])
    expense_followup = {
        "total": str(sum((Decimal(item["amount"]) for item in expense_items), Decimal("0"))),
        "company_paid": str(company_paid_total),
        "company_due": str(company_due_total),
        "personal_advance": str(sum((Decimal(item["amount"]) for item in expense_items if item["payer_type"] == "employee"), Decimal("0"))+sum((Decimal(s["amount"]) for item in expense_items for s in item.get("payer_splits",[]) if item["payer_type"]=="mixed" and s["payer_type"]=="employee"),Decimal("0"))),
        "personal_reimbursed": str(sum((Decimal(item["paid_amount"]) for item in expense_items if item["payer_type"] == "employee"), Decimal("0"))+sum((Decimal(l["amount"]) for item in expense_items for s in item.get("payer_splits",[]) if item["payer_type"]=="mixed" and s["payer_type"]=="employee" for l in s["finance_links"] if l["state"]=="reimbursed"),Decimal("0"))),
        "personal_due": str(sum((Decimal(item["pending_amount"]) for item in pending_reimbursements), Decimal("0"))),
        "pending_people_count": len(pending_people),
        "pending_reimbursements": pending_reimbursements,
        "categories": [{key: str(value) if isinstance(value, Decimal) else value for key, value in row.items()} for row in expense_categories.values()],
    }
    milestones = [
        {"contract_no": contract["contract_no"], "name": item["name"], "due_on": item["due_on"], "amount": item["amount"], "status": item["status"], "direction": contract["direction"]}
        for contract in contracts
        for item in contract["milestones"]
    ]
    milestones.sort(key=lambda item: (item["due_on"] or "9999-12-31"))
    return {
        "project": as_dict(project),
        "figures": {
            **agg,
            "receivables": f"{max(income - paid_in, Decimal('0')):.4f}",
            "payables": f"{max(expense_commit - paid_out, Decimal('0')):.4f}",
            "funding_balance": str(funding_received + paid_in - paid_out),
            "business_profit": str(income - actual),
            "budget_remaining": str(Decimal(agg["budget_total"]) - actual),
        },
        "cooperation": funding_close.summary(db,project),
        "categories": categories,
        "expense_followup": expense_followup,
        "contracts": contracts,
        "milestones": milestones,
        "notes": [
            "合同金额、实际费用、实际收付款为三套业务口径，互不替代。",
            "投入资金属于项目资金投入，不是营业收入，也不直接构成项目利润。",
            "已领取发票仅代表业务归属，不等于会计收入或成本已确认。",
            "实际确认收入与成本以财务中心总账为准，本页不生成会计凭证。",
        ],
    }


@router.get("/profit")
def profit(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    query = select(ExhibitionProject).order_by(ExhibitionProject.id)
    condition = visible_filter(db, user)
    if condition is not None:
        query = query.where(condition)
    projects = db.execute(query).scalars().all()
    aggs = aggregate(db, [p.id for p in projects])
    rows = []
    for project in projects:
        agg = aggs[project.id]
        income = Decimal(agg["contract_income"])
        actual = Decimal(agg["actual_expense"])
        rows.append(
            {
                "project_id": project.id,
                "project_no": project.project_no,
                "name": project.name,
                "status": project.status,
                "contract_income": agg["contract_income"],
                "contract_expense": agg["contract_expense"],
                "budget_total": agg["budget_total"],
                "actual_expense": agg["actual_expense"],
                "funding_received": agg["funding_received"],
                "payments_in": agg["payments_in"],
                "payments_out": agg["payments_out"],
                "invoice_net": agg["invoice_net"],
                "business_profit": str(income - actual),
            }
        )
    return {
        "rows": rows,
        "basis": "业务口径：合同收入 − 已登记实际费用；未接入总账确认收入与成本，不代表会计报表利润。",
    }


@router.get("/finance-links/candidates")
def finance_link_candidates(kind: fin.Kind, target_id: int, after_id: int = Query(0,ge=0), split_id:int|None=None,
        db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return fin.candidates(db,kind,target_id,after_id,user,split_id)


@router.post("/finance-links")
def create_finance_link(payload: fin.LinkIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return fin.create_link(db,payload,user)


@router.post("/finance-links/{link_id}/release")
def release_finance_link(link_id: int, payload: fin.ReleaseIn,
        db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return fin.release_link(db,link_id,payload,user)

@router.get("/cost-claims/people")
def cost_claim_people(entity_id:int,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    return costs.people(db,user,entity_id)


@router.get("/cost-claims")
def list_cost_claims(entity_id:int,kind:costs.Kind,person_user_id:int|None=None,
        after_id:int=Query(0,ge=0),limit:int=Query(100,ge=1,le=200),
        db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    return costs.archive(db,user,entity_id,kind,person_user_id,after_id,limit)


@router.post("/cost-claims")
def claim_cost_invoices(payload:costs.CostClaimIn,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    return costs.claim_cost(db,user,payload)



# Scoped read-only dialogs; source facts remain in the finance modules.
@router.get("/projects/{project_id}/invoice-preview/{claim_id}")
def meeting_invoice_preview(project_id:int,claim_id:int,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user),storage:StorageBackend=Depends(get_storage)):
    return previews.project_invoice(db,storage,user,project_id,claim_id)


@router.get("/cost-claims/{claim_id}/preview")
def cost_invoice_preview(claim_id:int,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user),storage:StorageBackend=Depends(get_storage)):
    return previews.cost_invoice(db,storage,user,claim_id)


@router.get("/invoice-pool/{allocation_id}/preview")
def pool_invoice_preview(allocation_id:int,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user),storage:StorageBackend=Depends(get_storage)):
    return previews.pool_invoice(db,storage,user,allocation_id)


@router.get("/expenses/{expense_id}/invoice-preview/{claim_id}")
def expense_invoice_preview(expense_id:int,claim_id:int,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user),storage:StorageBackend=Depends(get_storage)):
    return previews.expense_invoice(db,storage,user,expense_id,claim_id)


@router.get("/details/{kind}/{target_id}/bank-preview/{bank_id}")
def business_bank_preview(kind:fin.Kind,target_id:int,bank_id:int,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user),storage:StorageBackend=Depends(get_storage)):
    return previews.bank(db,user,kind,target_id,bank_id,storage)


@router.get("/expenses/{expense_id}/detail")
def expense_detail(expense_id:int,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    expense,project=refs.scope(db,user,expense_id)
    data=as_dict(expense)
    payer=db.get(User,expense.payer_user_id) if expense.payer_user_id else None
    data["payer_user_name"]=payer.display_name if payer else None
    return refs.decorate(db,expense,project,fin.enrich(db,"expense",expense,project,data))


@router.get("/contracts/{contract_id}/detail")
def contract_detail(contract_id:int,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    contract,project=attachments.contract_context(db,user,contract_id)
    return next(r for r in contracts_with_progress(db,project) if r["id"]==contract.id)


@router.get("/fundings/{funding_id}/detail")
def funding_detail(funding_id:int,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    funding,project=fin.target_record(db,"funding",funding_id)
    ensure_view(db,user,project)
    return next(r for r in funding_rows(db,project.id) if r["id"]==funding.id)


@router.get("/payments/{payment_id}/detail")
def payment_detail(payment_id:int,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    payment,project=fin.target_record(db,"payment",payment_id)
    ensure_view(db,user,project)
    return next(r for r in payment_rows(db,project.id) if r["id"]==payment.id)


# Cooperation plans, existing finance link and explicit final settlement.
@router.get("/projects/{project_id}/funding-settlement")
def cooperation_summary(project_id:int,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    project=get_project(db,project_id)
    ensure_view(db,user,project)
    return funding_close.summary(db,project)


@router.get("/projects/{project_id}/funding-cashflow")
def cooperation_cashflow(project_id:int,funding_id:int|None=Query(default=None,gt=0),
        db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    project=get_project(db,project_id)
    ensure_view(db,user,project)
    return funding_close.cashflow(db,project,funding_id=funding_id)


@router.post("/fundings/{funding_id}/bind-party")
def bind_funding_party(funding_id:int,payload:funding_close.BindPartyIn,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    return funding_close.bind_party(db,user,funding_id,payload)


@router.post("/fundings/{funding_id}/payouts",status_code=201)
def create_funding_payout(funding_id:int,payload:funding_close.PayoutIn,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    return funding_close.create(db,user,funding_id,payload)


@router.post("/payouts/{payout_id}/cancel")
def cancel_funding_payout(payout_id:int,payload:funding_close.ReasonIn,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    return funding_close.cancel(db,user,payout_id,payload)


@router.post("/projects/{project_id}/funding-settlement/confirm")
def confirm_funding_settlement(project_id:int,payload:funding_close.CloseIn,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    return funding_close.close(db,user,project_id,payload)


@router.get("/cooperation-overview")
def cooperation_overview(db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    """Cumulative cash overview, not affected by the operating period selector."""
    query=select(ExhibitionProject).order_by(ExhibitionProject.entity_id,ExhibitionProject.id)
    condition=visible_filter(db,user)
    if condition is not None:query=query.where(condition)
    fields=("committed_amount","verified_amount","verified_outstanding","principal_return_verified",
            "remaining_principal","profit_distribution_planned","profit_distribution_verified","verified_cooperation_net_cash")
    projects=[];totals={};creatable=[]
    for p in db.execute(query).scalars():
        entity=db.get(Entity,p.entity_id)
        info={"id":p.id,"entity_id":p.entity_id,"entity_name":entity.name,"project_no":p.project_no,
              "name":p.name,"status":p.status,"currency":p.budget_currency}
        permitted=permission_flags(db,user,p)["funding"] and p.status not in {"settled","archived","cancelled"}
        if permitted:creatable.append(info)
        if not db.execute(select(ExhibitionFunding.id).where(ExhibitionFunding.project_id==p.id).limit(1)).first():continue
        s=funding_close.summary(db,p)
        # Only project totals here; actual member records stay behind the detail endpoint.
        row={**info,**{k:s[k] for k in fields},"funding_count":s["funding_count"],
             "accounting_profit":s["accounting_profit"],"accounting_currency":s["accounting_currency"],
             "unallocated_profit_limit":s["unallocated_profit_limit"],"issue_count":len(s["issues"]),
             "can_confirm":bool(permitted and user.roles & fin.FINANCE)}
        projects.append(row)
        key=(p.entity_id,p.budget_currency)
        t=totals.setdefault(key,{"entity_id":p.entity_id,"entity_name":entity.name,"currency":p.budget_currency,
             "project_count":0,"funding_count":0,"issue_count":0,**{k:Decimal("0") for k in fields}})
        for k in fields:t[k]+=Decimal(s[k])
        t["project_count"]+=1;t["funding_count"]+=s["funding_count"];t["issue_count"]+=len(s["issues"])
    return {"projects":projects,"totals":[{k:str(v) if isinstance(v,Decimal) else v for k,v in t.items()} for t in totals.values()],
            "creatable_projects":creatable}


class AutoMatchSelectionItem(BaseModel):
    id: int = Field(gt=0)
    project_id: int = Field(gt=0)


class AutoMatchApplyIn(BaseModel):
    entity_id: int = Field(default=1, gt=0)
    bank_items: list[AutoMatchSelectionItem] = Field(default_factory=list)
    invoice_items: list[AutoMatchSelectionItem] = Field(default_factory=list)


@router.get("/auto-match/preview")
def auto_match_preview(
    entity_id: int = Query(1, gt=0),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    if not (user.roles & (FINANCE_ROLES | {"owner", "auditor", "viewer"})):
        fail("FORBIDDEN", "无权预览会务自动识别结果", 403)
    return exhibition_auto_match.preview_exhibition_auto_match(db, entity_id=entity_id)


@router.post("/auto-match/apply")
def auto_match_apply(
    payload: AutoMatchApplyIn,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    if not (user.roles & (FINANCE_ROLES | {"owner"})):
        fail("FORBIDDEN", "仅财务或管理员可执行会务流水/发票自动归属", 403)
    return exhibition_auto_match.apply_exhibition_auto_match(
        db,
        entity_id=payload.entity_id,
        bank_items=[item.model_dump() for item in payload.bank_items],
        invoice_items=[item.model_dump() for item in payload.invoice_items],
        current_user=user,
    )
