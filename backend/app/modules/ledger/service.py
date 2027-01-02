from __future__ import annotations

import secrets
from collections.abc import Callable
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.modules.ledger.account_codes import is_forbidden, FX_DIFFERENCE
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.precision import assert_balanced, quantize_money, quantize_rate
from app.modules.evidence.models import EvidenceFile, EvidenceLink, ImportBatch
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import Currency, Entity, Party, User
from app.modules.foundation.service import write_audit_log
from app.modules.ledger.models import (
    Account,
    AccountingPeriod,
    ApprovalRequest,
    JournalEntry,
    JournalLine,
    SubledgerItem,
    SubledgerSettlement,
)
from app.modules.ledger.schemas import (
    AccountCreateRequest,
    ApprovalRequestOut,
    CloseCheckItem,
    JournalEntryCreateRequest,
    JournalEntryOut,
    JournalLineIn,
    JournalLineOut,
    PeriodCloseCheckOut,
    PeriodCreateRequest,
    SubledgerItemCreateRequest,
    SubledgerItemOut,
    SubledgerSettleRequest,
    TrialBalanceOut,
    TrialBalanceRowOut,
)

REPORTABLE_JOURNAL_STATUSES: tuple[str, ...] = ("posted", "reversed")

DEFAULT_CONTROL_ACCOUNT_CODE = {
    "ar": "1122",
    "ap": "2202",
    "employee_ap": "2241",
    "advance_in": "2203",
    "advance_out": "1123",
}

DEBIT_NORMAL_SUBLEDGER = {"ar", "advance_out"}

ApprovalHook = Callable[[Session, ApprovalRequest, CurrentUser], None]
_APPROVAL_APPROVE_HANDLERS: dict[str, ApprovalHook] = {}
_APPROVAL_REJECT_HANDLERS: dict[str, ApprovalHook] = {}


def can_owner_self_approve(actor: CurrentUser) -> bool:
    roles = getattr(actor, "roles", ()) or ()
    return "owner" in roles and get_settings().owner_self_approval_enabled


def register_approval_handler(
    approval_type: str,
    *,
    on_approve: ApprovalHook,
    on_reject: ApprovalHook | None = None,
) -> None:
    """Allow higher layers (L3/L4/L5) to register atomic dual-approval callbacks without L2 importing them."""
    _APPROVAL_APPROVE_HANDLERS[approval_type] = on_approve
    if on_reject is not None:
        _APPROVAL_REJECT_HANDLERS[approval_type] = on_reject


def create_approval_request(
    db: Session,
    *,
    entity_id: int | None,
    approval_type: str,
    target_type: str,
    target_id: str,
    request_note: str,
    payload_json: dict[str, Any],
    actor: CurrentUser,
    commit: bool = True,
) -> ApprovalRequest:
    existing_pending = db.execute(
        select(ApprovalRequest).where(
            ApprovalRequest.approval_type == approval_type,
            ApprovalRequest.target_type == target_type,
            ApprovalRequest.target_id == str(target_id),
            ApprovalRequest.status == "pending",
        )
    ).scalar_one_or_none()
    if existing_pending:
        raise AppError(
            "APPROVAL_ALREADY_PENDING",
            f"目标单据已存在待审申请 {existing_pending.request_no}，请勿重复提交",
            status_code=409,
        )
    req = ApprovalRequest(
        request_no=_gen_no("APR"),
        entity_id=entity_id,
        approval_type=approval_type,
        target_type=target_type,
        target_id=str(target_id),
        status="pending",
        requested_by=actor.id,
        request_note=request_note.strip(),
        payload_json=payload_json,
    )
    db.add(req)
    db.flush()
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="approval.submit",
        resource_type="approval_request",
        resource_id=req.id,
        after_snapshot={
            "request_no": req.request_no,
            "approval_type": approval_type,
            "target_type": target_type,
            "target_id": str(target_id),
        },
        ip_address=actor.ip_address,
    )
    if commit:
        db.commit()
        db.refresh(req)
    return req


def get_account_by_code(db: Session, code: str) -> Account:
    acc = db.execute(select(Account).where(Account.code == code)).scalar_one_or_none()
    if not acc:
        raise AppError("ACCOUNT_NOT_FOUND", f"会计科目 {code} 不存在", status_code=404)
    return acc


def _gen_no(prefix: str, ref_date: date | None = None) -> str:
    d = ref_date or datetime.now(timezone.utc).date()
    return f"{prefix}-{d.strftime('%Y%m')}-{secrets.token_hex(6).upper()}"


def _get_entity_and_base_minor(db: Session, entity_id: int) -> tuple[Entity, int]:
    entity = db.execute(select(Entity).where(Entity.id == entity_id)).scalar_one_or_none()
    if not entity:
        raise AppError("ENTITY_NOT_FOUND", f"主体 ID {entity_id} 不存在", status_code=404)
    curr = db.execute(select(Currency).where(Currency.code == entity.base_currency)).scalar_one_or_none()
    return entity, (curr.minor_unit if curr else 2)


def _get_currency_map(db: Session) -> dict[str, int]:
    return {c.code: c.minor_unit for c in db.execute(select(Currency)).scalars().all()}


def ensure_period_open(db: Session, entity_id: int, target_date: date) -> AccountingPeriod:
    period_ym = target_date.strftime("%Y-%m")
    from .archive_cutover import check_period
    check_period(db, entity_id, period_ym)
    period = db.execute(
        select(AccountingPeriod)
        .where(
            AccountingPeriod.entity_id == entity_id,
            AccountingPeriod.period_ym == period_ym,
        )
        .with_for_update(read=True)
    ).scalar_one_or_none()
    if not period:
        # Missing periods are opened on first write, in the caller's transaction.
        # The unique key handles concurrent first writes without reopening closed periods.
        if db.get(Entity, entity_id) is None:
            raise AppError("ENTITY_NOT_FOUND", f"主体 ID {entity_id} 不存在", status_code=404)
        period_id = db.execute(
            pg_insert(AccountingPeriod)
            .values(entity_id=entity_id, period_ym=period_ym, status="open", is_opening=False)
            .on_conflict_do_nothing(index_elements=["entity_id", "period_ym"])
            .returning(AccountingPeriod.id)
        ).scalar_one_or_none()
        if period_id is not None:
            write_audit_log(
                db, actor_user_id=None, actor_username="system",
                action="period.auto_open", resource_type="accounting_period", resource_id=period_id,
                after_snapshot={"entity_id": entity_id, "period_ym": period_ym, "status": "open"},
                flush=False,
            )
        period = db.execute(
            select(AccountingPeriod).where(
                AccountingPeriod.entity_id == entity_id,
                AccountingPeriod.period_ym == period_ym,
            ).with_for_update(read=True)
        ).scalar_one()
    if period.status == "closed":
        raise AppError(
            "PERIOD_CLOSED",
            f"会计期间 {period_ym} 已硬关账锁定，严禁任何凭证、核销或加工字段写入",
            status_code=409,
        )
    if period.status == "closing_pending":
        raise AppError(
            "PERIOD_CLOSING_PENDING",
            f"会计期间 {period_ym} 正在关账审批中，禁止新增写入；如需修改请先驳回关账申请",
            status_code=409,
        )
    return period


# ---------------------------------------------------------------------------
# Accounts & Periods
# ---------------------------------------------------------------------------

def create_account(db: Session, payload: AccountCreateRequest, actor: CurrentUser) -> Account:
    from app.core.cache import invalidate as invalidate_cache
    code = payload.code.strip()
    if is_forbidden(code):
        raise AppError("INVALID_ACCOUNT_STANDARD", f"小企业会计准则禁止使用科目 {code}", status_code=400)
    if db.execute(select(Account).where(Account.code == code)).scalar_one_or_none():
        raise AppError("DUPLICATE_ACCOUNT_CODE", f"会计科目编码 {code} 已存在", status_code=409)
    acc = Account(
        code=code,
        name=payload.name.strip(),
        category=payload.category,
        normal_side=payload.normal_side,
        parent_code=payload.parent_code.strip() if payload.parent_code else None,
        requires_party=payload.requires_party,
        requires_business_line=payload.requires_business_line,
        requires_project=payload.requires_project,
        is_system=False,
        is_active=True,
        created_by=actor.id,
    )
    db.add(acc)
    db.flush()
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="account.create",
        resource_type="account",
        resource_id=acc.id,
        after_snapshot={"code": acc.code, "name": acc.name, "category": acc.category, "normal_side": acc.normal_side},
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(acc)
    invalidate_cache("treasury:account_maps")
    return acc


def create_period(db: Session, payload: PeriodCreateRequest, actor: CurrentUser) -> AccountingPeriod:
    _get_entity_and_base_minor(db, payload.entity_id)
    exists = db.execute(
        select(AccountingPeriod).where(
            AccountingPeriod.entity_id == payload.entity_id,
            AccountingPeriod.period_ym == payload.period_ym,
        )
    ).scalar_one_or_none()
    if exists:
        raise AppError("DUPLICATE_PERIOD", f"该主体会计期间 {payload.period_ym} 已存在", status_code=409)
    period = AccountingPeriod(
        entity_id=payload.entity_id,
        period_ym=payload.period_ym,
        status="open",
        is_opening=payload.is_opening,
        created_by=actor.id,
    )
    db.add(period)
    db.flush()
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="period.open",
        resource_type="accounting_period",
        resource_id=period.id,
        after_snapshot={"entity_id": period.entity_id, "period_ym": period.period_ym, "is_opening": period.is_opening},
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(period)
    return period


def evaluate_period_close_checks(
    db: Session,
    period_id: int,
    *,
    exclude_approval_id: int | None = None,
) -> PeriodCloseCheckOut:
    period = db.execute(select(AccountingPeriod).where(AccountingPeriod.id == period_id)).scalar_one_or_none()
    if not period:
        raise AppError("PERIOD_NOT_FOUND", f"会计期间 ID {period_id} 不存在", status_code=404)

    draft_count = db.execute(
        select(func.count(JournalEntry.id)).where(
            JournalEntry.entity_id == period.entity_id,
            JournalEntry.period_ym == period.period_ym,
            JournalEntry.status == "draft",
        )
    ).scalar_one()

    unbalanced_count = db.execute(
        select(func.count(JournalEntry.id)).where(
            JournalEntry.entity_id == period.entity_id,
            JournalEntry.period_ym == period.period_ym,
            JournalEntry.status.in_(REPORTABLE_JOURNAL_STATUSES),
            JournalEntry.total_base_debit != JournalEntry.total_base_credit,
        )
    ).scalar_one()

    pending_stmt = select(func.count(ApprovalRequest.id)).where(
        ApprovalRequest.entity_id == period.entity_id,
        ApprovalRequest.status == "pending",
    )
    if exclude_approval_id is not None:
        pending_stmt = pending_stmt.where(ApprovalRequest.id != exclude_approval_id)
    pending_approvals = db.execute(pending_stmt).scalar_one()

    unresolved_imports = db.execute(
        select(func.count(ImportBatch.id)).where(
            or_(ImportBatch.entity_id == period.entity_id, ImportBatch.entity_id.is_(None)),
            ImportBatch.batch_type != "archive_raw",
            ImportBatch.status.in_(("uploaded", "mapped", "validated", "confirmed")),
        )
    ).scalar_one()

    from .archive_cutover import START, enabled
    uses_archive = enabled(db, period.entity_id)
    prior_open_periods = db.execute(
        select(func.count(AccountingPeriod.id)).where(
            AccountingPeriod.entity_id == period.entity_id,
            AccountingPeriod.period_ym < period.period_ym,
            AccountingPeriod.period_ym >= START if uses_archive else True,
            AccountingPeriod.status != "closed",
        )
    ).scalar_one()

    checks = [
        CloseCheckItem(
            code="NO_DRAFT_JOURNALS",
            title="当期无未过账草稿凭证",
            passed=draft_count == 0,
            blocking=True,
            detail="通过：当期所有凭证均已过账" if draft_count == 0 else f"阻断：存在 {draft_count} 张未过账草稿凭证",
        ),
        CloseCheckItem(
            code="ALL_POSTED_BALANCED",
            title="当期全部已过账凭证借贷严格平衡",
            passed=unbalanced_count == 0,
            blocking=True,
            detail="通过：借贷完全核平" if unbalanced_count == 0 else f"阻断：发现 {unbalanced_count} 张借贷不平凭证",
        ),
        CloseCheckItem(
            code="NO_PENDING_APPROVALS",
            title="当前主体无未决双人审批事项",
            passed=pending_approvals == 0,
            blocking=True,
            detail="通过：无积压待审事项" if pending_approvals == 0 else f"阻断：尚有 {pending_approvals} 条待复核审批",
        ),
        CloseCheckItem(
            code="NO_UNRESOLVED_IMPORTS",
            title="原始凭证加工队列无待确认/报错批次",
            passed=unresolved_imports == 0,
            blocking=True,
            detail="通过：导入批次已全部入库或归档"
            if unresolved_imports == 0
            else f"阻断：存在 {unresolved_imports} 个未确认/待处理导入批次",
        ),
        CloseCheckItem(
            code="PRIOR_PERIODS_CLOSED",
            title="更早会计期间已全部关账",
            passed=prior_open_periods == 0,
            blocking=True,
            detail="通过：前期均已关账锁定"
            if prior_open_periods == 0
            else f"阻断：存在 {prior_open_periods} 个更早期间尚未关账",
        ),
    ]

    # Recheck at both submission and final approval, including late postings.
    archived = period.period_ym < START and uses_archive
    if archived:
        checks.append(CloseCheckItem(code="archive", title="历史归档", passed=False,
                                     detail="柠檬云归档期间只读，无需重新关账。"))
    else:
        residual = db.scalar(
            select(Account.id).select_from(JournalLine)
            .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
            .join(Account, Account.id == JournalLine.account_id)
            .where(JournalEntry.entity_id == period.entity_id,
                   JournalEntry.period_ym == period.period_ym,
                   JournalEntry.status.in_(REPORTABLE_JOURNAL_STATUSES),
                   Account.category.in_(("revenue", "income", "expense", "expenses", "cost", "costs")))
            .group_by(Account.id)
            .having(func.sum(JournalLine.base_debit - JournalLine.base_credit) != 0)
            .limit(1))
        checks.append(CloseCheckItem(code="closing_pnl", title="期末损益结转",
                                     passed=residual is None,
                                     detail="损益科目已结平" if residual is None else "损益科目仍有当期发生额未结转，请核对。"))
    can_close = period.status != "closed" and all(c.passed for c in checks if c.blocking)
    return PeriodCloseCheckOut(
        period_id=period.id,
        entity_id=period.entity_id,
        period_ym=period.period_ym,
        status=period.status,
        can_close=can_close,
        checks=checks,
    )


def request_period_close(
    db: Session,
    period_id: int,
    note: str,
    actor: CurrentUser,
    *,
    auto_approve: bool = False,
) -> ApprovalRequest:
    period = db.execute(
        select(AccountingPeriod).where(AccountingPeriod.id == period_id).with_for_update().execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if not period:
        raise AppError("PERIOD_NOT_FOUND", f"会计期间 ID {period_id} 不存在", status_code=404)
    if period.status == "closed":
        raise AppError("PERIOD_ALREADY_CLOSED", f"会计期间 {period.period_ym} 已关账", status_code=409)
    if period.status == "closing_pending":
        raise AppError("PERIOD_CLOSE_PENDING", f"会计期间 {period.period_ym} 已在双人关账审批队列中", status_code=409)

    check = evaluate_period_close_checks(db, period_id)
    if not check.can_close:
        failed_msgs = [f"[{c.title}] {c.detail}" for c in check.checks if not c.passed]
        raise AppError("PERIOD_CLOSE_BLOCKED", "关账硬阻断：" + "；".join(failed_msgs), status_code=409)

    before = {"status": period.status}
    period.status = "closing_pending"
    period.close_checklist_json = check.model_dump(mode="json")

    req = ApprovalRequest(
        request_no=_gen_no("APR"),
        entity_id=period.entity_id,
        approval_type="period_close",
        target_type="accounting_period",
        target_id=str(period.id),
        status="pending",
        requested_by=actor.id,
        request_note=note.strip(),
        payload_json={"period_ym": period.period_ym, "checks": [c.model_dump() for c in check.checks]},
    )
    db.add(req)
    db.flush()
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="period.request_close",
        resource_type="accounting_period",
        resource_id=period.id,
        before_snapshot=before,
        after_snapshot={"status": period.status, "approval_request_id": req.id, "request_no": req.request_no},
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(req)
    if auto_approve and can_owner_self_approve(actor):
        req = approve_request(db, req.id, note.strip() or "老板单人直通确认关账", actor)
    return req


# ---------------------------------------------------------------------------
# Journal Entries (Double-Entry Engine)
# ---------------------------------------------------------------------------

def _build_journal_lines_models(
    db: Session,
    *,
    entity: Entity,
    base_minor: int,
    lines_in: list[JournalLineIn],
    enforce_postable: bool = False,
    preloaded_currencies: dict[str, int] | None = None,
    preloaded_accounts: dict[int, Account] | None = None,
) -> tuple[list[JournalLine], Decimal, Decimal]:
    currencies = preloaded_currencies if preloaded_currencies is not None else _get_currency_map(db)
    acc_ids = {ln.account_id for ln in lines_in}
    if preloaded_accounts is not None and acc_ids.issubset(preloaded_accounts.keys()):
        accounts = {aid: preloaded_accounts[aid] for aid in acc_ids}
    else:
        accounts = {
            a.id: a for a in db.execute(select(Account).where(Account.id.in_(acc_ids))).scalars().all()
        }
    if len(accounts) != len(acc_ids):
        missing = sorted(acc_ids - set(accounts.keys()))
        raise AppError("ACCOUNT_NOT_FOUND", f"存在无效的会计科目 ID: {missing}", status_code=400)

    party_ids = {ln.party_id for ln in lines_in if ln.party_id is not None}
    if party_ids:
        parties = {
            p.id: p for p in db.execute(select(Party).where(Party.id.in_(party_ids))).scalars().all()
        }
        missing_p = sorted(party_ids - set(parties.keys()))
        if missing_p:
            raise AppError("PARTY_NOT_FOUND", f"存在无效的往来单位 ID: {missing_p}", status_code=400)

    project_ids = {ln.project_id for ln in lines_in if ln.project_id is not None}
    if project_ids:
        from app.modules.projects.models import ExhibitionProject
        projects = {
            p.id: p
            for p in db.execute(select(ExhibitionProject).where(ExhibitionProject.id.in_(project_ids))).scalars().all()
        }
        for pid in sorted(project_ids):
            proj = projects.get(pid)
            if proj is not None and proj.entity_id != entity.id:
                raise AppError("PROJECT_ENTITY_MISMATCH", f"项目 ID {pid} 不属于当前经营主体", status_code=409)

    non_leaf_codes: set[str] = set()
    if enforce_postable:
        non_leaf_codes = {
            c
            for c in db.scalars(
                select(Account.parent_code).where(
                    Account.parent_code.is_not(None),
                    Account.is_active.is_(True),
                )
            ).all()
            if c
        }

    zero_base = quantize_money("0", minor_unit=base_minor)
    total_base_debit = zero_base
    total_base_credit = zero_base
    built: list[JournalLine] = []

    for idx, ln in enumerate(lines_in, start=1):
        acc = accounts[ln.account_id]
        if is_forbidden(acc.code):
            raise AppError("INVALID_ACCOUNT_STANDARD", f"科目 {acc.code} 不符合当前准则", status_code=409)
        if not acc.is_active:
            raise AppError("ACCOUNT_INACTIVE", f"第 {idx} 行会计科目 {acc.code} ({acc.name}) 已停用", status_code=400)
        if enforce_postable:
            if acc.code in non_leaf_codes:
                raise AppError(
                    "ACCOUNT_NOT_LEAF",
                    f"第 {idx} 行会计科目 {acc.code} ({acc.name}) 为父级科目，请选择末级明细科目记账",
                    status_code=400,
                )
            if acc.requires_party and ln.party_id is None:
                raise AppError(
                    "PARTY_REQUIRED",
                    f"第 {idx} 行会计科目 {acc.code} ({acc.name}) 要求填写往来单位",
                    status_code=400,
                )
            if acc.requires_business_line and ln.business_line_id is None:
                raise AppError(
                    "BUSINESS_LINE_REQUIRED",
                    f"第 {idx} 行会计科目 {acc.code} ({acc.name}) 要求填写所属业务线",
                    status_code=400,
                )
            if acc.requires_project and ln.project_id is None:
                raise AppError(
                    "PROJECT_REQUIRED",
                    f"第 {idx} 行会计科目 {acc.code} ({acc.name}) 要求填写所属项目",
                    status_code=400,
                )
        curr = ln.currency_code.strip().upper()
        if curr != "CNY":
            raise AppError("CNY_REQUIRED", "仅支持人民币 CNY", status_code=400)
        if curr not in currencies:
            raise AppError("INVALID_CURRENCY", f"第 {idx} 行币种代码无效: {curr}", status_code=400)
        orig_minor = currencies[curr]
        orig_debit = quantize_money(ln.orig_debit, minor_unit=orig_minor, field_name="orig_debit")
        orig_credit = quantize_money(ln.orig_credit, minor_unit=orig_minor, field_name="orig_credit")
        if orig_debit < Decimal("0") or orig_credit < Decimal("0"):
            raise AppError("NEGATIVE_LINE_AMOUNT", f"第 {idx} 行借贷金额不能为负", status_code=400)
        if orig_debit > Decimal("0") and orig_credit > Decimal("0"):
            raise AppError("BOTH_SIDES_NONZERO", f"第 {idx} 行借方与贷方不可同时大于 0", status_code=400)
        if orig_debit == Decimal("0") and orig_credit == Decimal("0"):
            raise AppError("ZERO_JOURNAL_LINE", f"第 {idx} 行借贷金额不能同时为 0", status_code=400)

        rate = quantize_rate(ln.exchange_rate, field_name="exchange_rate")
        if curr == entity.base_currency and rate != Decimal("1.00000000"):
            raise AppError(
                "BASE_CURRENCY_RATE_INVALID",
                f"第 {idx} 行本位币({curr})汇率必须固定为 1.00000000",
                status_code=400,
            )

        base_debit = quantize_money(orig_debit * rate, minor_unit=base_minor, field_name="base_debit")
        base_credit = quantize_money(orig_credit * rate, minor_unit=base_minor, field_name="base_credit")
        total_base_debit += base_debit
        total_base_credit += base_credit

        built.append(
            JournalLine(
                line_no=idx,
                account_id=ln.account_id,
                business_line_id=ln.business_line_id,
                project_id=ln.project_id,
                party_id=ln.party_id,
                memo=ln.memo.strip(),
                currency_code=curr,
                orig_debit=orig_debit,
                orig_credit=orig_credit,
                exchange_rate=rate,
                rate_date=ln.rate_date,
                rate_source=ln.rate_source,
                base_debit=base_debit,
                base_credit=base_credit,
            )
        )

    return built, total_base_debit, total_base_credit


def create_journal_entry(
    db: Session,
    payload: JournalEntryCreateRequest,
    actor: CurrentUser,
    *,
    auto_post: bool = False,
    commit: bool = True,
) -> JournalEntry:
    entity, base_minor = _get_entity_and_base_minor(db, payload.entity_id)
    ensure_period_open(db, entity.id, payload.entry_date)

    def existing_entry() -> JournalEntry | None:
        if not payload.idempotency_key:
            return None
        # The column is globally unique, so a key reused across entities must
        # never resolve to another entity's voucher.
        return db.execute(
            select(JournalEntry).where(
                JournalEntry.idempotency_key == payload.idempotency_key,
                JournalEntry.entity_id == entity.id,
            )
        ).scalar_one_or_none()

    def resolve_conflict() -> JournalEntry:
        # Returning the winner is only safe when this call owns the whole
        # transaction. A ``commit=False`` caller has already written stock,
        # FIFO layers or draft records that depend on *its own* entry; handing
        # back someone else's voucher would leave those rows pointing at a
        # voucher that does not describe them.
        if commit:
            winner = existing_entry()
            if winner is not None:
                return winner
        raise AppError("JOURNAL_DUPLICATE", "凭证编号或幂等键冲突，请刷新后重试", status_code=409)

    existing = existing_entry()
    if existing:
        if not commit:
            raise AppError("JOURNAL_DUPLICATE", "凭证编号或幂等键冲突，请刷新后重试", status_code=409)
        return existing

    if payload.entry_type == "opening":
        if not payload.evidence_file_id:
            raise AppError(
                "OPENING_EVIDENCE_REQUIRED",
                "规范期初单据必须挂接「财务原始凭证」中已归档的真实盘点/核实原件(evidence_file_id)",
                status_code=400,
            )
        ef = db.execute(select(EvidenceFile).where(EvidenceFile.id == payload.evidence_file_id)).scalar_one_or_none()
        if not ef:
            raise AppError("EVIDENCE_NOT_FOUND", f"挂接原件 ID {payload.evidence_file_id} 不存在", status_code=404)
    elif payload.evidence_file_id:
        ef = db.execute(select(EvidenceFile).where(EvidenceFile.id == payload.evidence_file_id)).scalar_one_or_none()
        if not ef:
            raise AppError("EVIDENCE_NOT_FOUND", f"挂接原件 ID {payload.evidence_file_id} 不存在", status_code=404)

    enforce_postable = (
        payload.entry_type in {"manual", "adjustment"}
        and not str(payload.source_type or "").startswith("lemon_backfill:")
    )
    built_lines, total_debit, total_credit = _build_journal_lines_models(
        db, entity=entity, base_minor=base_minor, lines_in=payload.lines, enforce_postable=enforce_postable
    )

    if auto_post:
        if payload.entry_type in {"manual", "opening"}:
            raise AppError("DUAL_APPROVAL_REQUIRED", "手工凭证与期初凭证禁止跳过双人审批直接过账", status_code=409)
        try:
            assert_balanced([ln.base_debit for ln in built_lines], [ln.base_credit for ln in built_lines], minor_unit=base_minor)
        except ValueError as exc:
            raise AppError("JOURNAL_UNBALANCED", f"借贷不平拒过账：{exc}", status_code=409) from exc

    now = datetime.now(timezone.utc)
    entry = JournalEntry(
        entry_no=_gen_no("JE", payload.entry_date),
        entity_id=entity.id,
        entry_date=payload.entry_date,
        period_ym=payload.entry_date.strftime("%Y-%m"),
        entry_type=payload.entry_type,
        description=payload.description.strip(),
        source_type=payload.source_type,
        source_id=payload.source_id,
        idempotency_key=payload.idempotency_key,
        status="draft",
        total_base_debit=total_debit,
        total_base_credit=total_credit,
        evidence_file_id=payload.evidence_file_id,
        created_by=actor.id,
    )
    try:
        # A SAVEPOINT keeps the conflict local: rolling back the whole session
        # here would silently discard stock, FIFO layer and draft rows that a
        # ``commit=False`` caller has already written in this transaction.
        with db.begin_nested():
            db.add(entry)
            db.flush()
    except IntegrityError:
        # A concurrent request already committed the same idempotency key (or
        # the generated entry number).
        return resolve_conflict()

    for ln in built_lines:
        ln.entry_id = entry.id
        db.add(ln)
    db.flush()

    if auto_post:
        entry.status = "posted"
        entry.posted_by = actor.id
        entry.posted_at = now
        db.flush()

    if payload.evidence_file_id:
        db.add(
            EvidenceLink(
                evidence_file_id=payload.evidence_file_id,
                target_type="journal_entry",
                target_id=str(entry.id),
                relation_role="opening_evidence" if payload.entry_type == "opening" else "supporting_evidence",
                created_by=actor.id,
            )
        )

    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="journal.post_auto" if auto_post else "journal.create_draft",
        resource_type="journal_entry",
        resource_id=entry.id,
        after_snapshot={
            "entry_no": entry.entry_no,
            "entry_type": entry.entry_type,
            "period_ym": entry.period_ym,
            "status": entry.status,
            "total_base_debit": str(total_debit),
            "total_base_credit": str(total_credit),
        },
        ip_address=actor.ip_address,
    )
    if commit:
        try:
            db.commit()
        except IntegrityError:
            # A concurrent request committed the same idempotency key or entry
            # number first. This call owns the transaction, so a full rollback
            # is safe and the winner can be returned.
            db.rollback()
            return resolve_conflict()
        db.refresh(entry)
    return entry


def create_auto_journal_entries_batch(
    db: Session,
    *,
    entity: Entity,
    base_minor: int,
    payloads: list[JournalEntryCreateRequest],
    actor: CurrentUser,
    checked_open_periods: set[str] | None = None,
    preloaded_accounts: dict[int, Account] | None = None,
) -> list[JournalEntry]:
    """Create and auto-post a batch of balanced auto journal entries in O(1) DB round-trips (commit=False)."""
    if not payloads:
        return []

    currencies = _get_currency_map(db)
    all_acc_ids = {ln.account_id for p in payloads for ln in p.lines}
    accounts_map: dict[int, Account] = dict(preloaded_accounts or {})
    missing_acc_ids = all_acc_ids - set(accounts_map.keys())
    if missing_acc_ids:
        for a in db.execute(select(Account).where(Account.id.in_(missing_acc_ids))).scalars().all():
            accounts_map[a.id] = a

    open_periods = set(checked_open_periods or ())
    idem_keys: list[str] = []
    seen_idem: set[str] = set()
    for p in payloads:
        if p.entity_id != entity.id:
            raise AppError("ENTITY_MISMATCH", "批量制证主体不一致", status_code=409)
        if p.entry_type in {"manual", "opening"}:
            raise AppError("DUAL_APPROVAL_REQUIRED", "手工凭证与期初凭证禁止跳过双人审批直接过账", status_code=409)
        if p.evidence_file_id:
            raise AppError("BATCH_UNSUPPORTED", "批量自动过账不支持原件挂接", status_code=400)
        ym = p.entry_date.strftime("%Y-%m")
        if ym not in open_periods:
            ensure_period_open(db, entity.id, p.entry_date)
            open_periods.add(ym)
        if p.idempotency_key:
            if p.idempotency_key in seen_idem:
                raise AppError("JOURNAL_DUPLICATE", "凭证编号或幂等键冲突，请刷新后重试", status_code=409)
            seen_idem.add(p.idempotency_key)
            idem_keys.append(p.idempotency_key)

    for start in range(0, len(idem_keys), 1000):
        conflict = db.scalar(
            select(JournalEntry.id)
            .where(
                JournalEntry.entity_id == entity.id,
                JournalEntry.idempotency_key.in_(idem_keys[start : start + 1000]),
            )
            .limit(1)
        )
        if conflict is not None:
            raise AppError("JOURNAL_DUPLICATE", "凭证编号或幂等键冲突，请刷新后重试", status_code=409)

    now = datetime.now(timezone.utc)
    entries: list[JournalEntry] = []
    lines_per_entry: list[list[JournalLine]] = []
    used_nos: set[str] = set()

    for p in payloads:
        built_lines, total_debit, total_credit = _build_journal_lines_models(
            db,
            entity=entity,
            base_minor=base_minor,
            lines_in=p.lines,
            enforce_postable=False,
            preloaded_currencies=currencies,
            preloaded_accounts=accounts_map,
        )
        try:
            assert_balanced(
                [ln.base_debit for ln in built_lines],
                [ln.base_credit for ln in built_lines],
                minor_unit=base_minor,
            )
        except ValueError as exc:
            raise AppError("JOURNAL_UNBALANCED", f"借贷不平拒过账：{exc}", status_code=409) from exc

        entry_no = _gen_no("JE", p.entry_date)
        while entry_no in used_nos:
            entry_no = _gen_no("JE", p.entry_date)
        used_nos.add(entry_no)

        entry = JournalEntry(
            entry_no=entry_no,
            entity_id=entity.id,
            entry_date=p.entry_date,
            period_ym=p.entry_date.strftime("%Y-%m"),
            entry_type=p.entry_type,
            description=p.description.strip(),
            source_type=p.source_type,
            source_id=p.source_id,
            idempotency_key=p.idempotency_key,
            status="draft",
            total_base_debit=total_debit,
            total_base_credit=total_credit,
            evidence_file_id=None,
            created_by=actor.id,
        )
        entries.append(entry)
        lines_per_entry.append(built_lines)

    try:
        with db.begin_nested():
            db.add_all(entries)
            db.flush()
    except IntegrityError as exc:
        raise AppError("JOURNAL_DUPLICATE", "凭证编号或幂等键冲突，请刷新后重试", status_code=409) from exc

    all_lines: list[JournalLine] = []
    for entry, built_lines in zip(entries, lines_per_entry):
        for ln in built_lines:
            ln.entry_id = entry.id
            all_lines.append(ln)
    db.add_all(all_lines)
    db.flush()

    for entry in entries:
        entry.status = "posted"
        entry.posted_by = actor.id
        entry.posted_at = now
        write_audit_log(
            db,
            actor_user_id=actor.id,
            actor_username=actor.username,
            action="journal.post_auto",
            resource_type="journal_entry",
            resource_id=entry.id,
            after_snapshot={
                "entry_no": entry.entry_no,
                "entry_type": entry.entry_type,
                "period_ym": entry.period_ym,
                "status": entry.status,
                "total_base_debit": str(entry.total_base_debit),
                "total_base_credit": str(entry.total_base_credit),
            },
            ip_address=actor.ip_address,
            flush=False,  # flush all journal audit rows together below
        )
    db.flush()
    return entries


def _post_journal_entry_internal(db: Session, entry: JournalEntry, actor: CurrentUser) -> JournalEntry:
    if entry.status != "draft":
        raise AppError("INVALID_JOURNAL_STATE", f"仅草稿凭证允许过账（当前状态：{entry.status}）", status_code=409)
    _, base_minor = _get_entity_and_base_minor(db, entry.entity_id)
    ensure_period_open(db, entry.entity_id, entry.entry_date)

    lines = db.execute(select(JournalLine).where(JournalLine.entry_id == entry.id)).scalars().all()
    if len(lines) < 2:
        raise AppError("INSUFFICIENT_JOURNAL_LINES", "凭证至少需要 2 条分录行", status_code=409)

    account_ids = {line.account_id for line in lines}
    bad = db.scalars(select(Account).where(Account.id.in_(account_ids))).all()
    if any(is_forbidden(a.code) or not a.is_active for a in bad):
        raise AppError("INVALID_ACCOUNT_STANDARD", "凭证含禁用或停用科目，拒绝过账", status_code=409)
    try:
        tot_d, tot_c = assert_balanced(
            [ln.base_debit for ln in lines],
            [ln.base_credit for ln in lines],
            minor_unit=base_minor,
        )
    except ValueError as exc:
        raise AppError("JOURNAL_UNBALANCED", f"借贷不平拒过账：{exc}", status_code=409) from exc

    if tot_d <= Decimal("0"):
        raise AppError("ZERO_JOURNAL_TOTAL", "凭证借贷合计金额必须大于 0", status_code=409)

    if entry.source_type in {"smart_sales", "smart_purchase", "smart_bank"}:
        from .smart_vouchers import validate_smart_draft
        validate_smart_draft(db, entry, lines)
    if entry.source_type == "input_expense":
        from app.modules.business_bridge.invoice_drafts import before_post
        before_post(db, entry, lines, actor)
    before = {"status": entry.status}
    entry.total_base_debit = tot_d
    entry.total_base_credit = tot_c
    entry.status = "posted"
    entry.posted_by = actor.id
    entry.posted_at = datetime.now(timezone.utc)
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="journal.post",
        resource_type="journal_entry",
        resource_id=entry.id,
        before_snapshot=before,
        after_snapshot={
            "entry_no": entry.entry_no,
            "status": "posted",
            "total_base_debit": str(tot_d),
            "total_base_credit": str(tot_c),
        },
        ip_address=actor.ip_address,
    )
    return entry


def submit_journal_for_approval(db: Session, entry_id: int, note: str, actor: CurrentUser) -> ApprovalRequest:
    entry = db.execute(select(JournalEntry).where(JournalEntry.id == entry_id).with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
    if not entry:
        raise AppError("JOURNAL_NOT_FOUND", f"凭证 ID {entry_id} 不存在", status_code=404)
    if entry.status != "draft":
        raise AppError("INVALID_JOURNAL_STATE", f"仅草稿凭证可提交审批（当前：{entry.status}）", status_code=409)
    _, base_minor = _get_entity_and_base_minor(db, entry.entity_id)
    ensure_period_open(db, entry.entity_id, entry.entry_date)

    lines = db.execute(select(JournalLine).where(JournalLine.entry_id == entry.id)).scalars().all()
    if len(lines) < 2:
        raise AppError("INSUFFICIENT_JOURNAL_LINES", "凭证至少需要 2 条分录行", status_code=409)
    try:
        assert_balanced([ln.base_debit for ln in lines], [ln.base_credit for ln in lines], minor_unit=base_minor)
    except ValueError as exc:
        raise AppError("JOURNAL_UNBALANCED", f"借贷不平，禁止提交审批：{exc}", status_code=409) from exc

    existing_pending = db.execute(
        select(ApprovalRequest).where(
            ApprovalRequest.target_type == "journal_entry",
            ApprovalRequest.target_id == str(entry.id),
            ApprovalRequest.status == "pending",
        )
    ).scalar_one_or_none()
    if existing_pending:
        raise AppError("APPROVAL_ALREADY_PENDING", f"凭证 {entry.entry_no} 已存在待审单 {existing_pending.request_no}", status_code=409)

    approval_type = "opening_journal" if entry.entry_type == "opening" else "manual_journal"
    req = ApprovalRequest(
        request_no=_gen_no("APR", entry.entry_date),
        entity_id=entry.entity_id,
        approval_type=approval_type,
        target_type="journal_entry",
        target_id=str(entry.id),
        status="pending",
        requested_by=actor.id,
        request_note=note.strip(),
        payload_json={
            "entry_no": entry.entry_no,
            "entry_type": entry.entry_type,
            "period_ym": entry.period_ym,
            "total_base_debit": str(entry.total_base_debit),
            "description": entry.description,
        },
    )
    db.add(req)
    db.flush()
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="journal.submit_approval",
        resource_type="journal_entry",
        resource_id=entry.id,
        after_snapshot={"approval_request_id": req.id, "request_no": req.request_no, "approval_type": approval_type},
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(req)
    return req


def delete_draft_journal_entry(
    db: Session,
    entry_id: int,
    actor: CurrentUser,
    *,
    commit: bool = True,
) -> None:
    entry = db.execute(select(JournalEntry).where(JournalEntry.id == entry_id).with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
    if not entry:
        raise AppError("JOURNAL_NOT_FOUND", f"凭证 ID {entry_id} 不存在", status_code=404)
    if entry.status != "draft":
        raise AppError("POSTED_JOURNAL_IMMUTABLE", "已过账或已红冲凭证严禁删除，请使用红字冲销", status_code=409)
    ensure_period_open(db, entry.entity_id, entry.entry_date)
    pending = db.execute(
        select(ApprovalRequest).where(
            ApprovalRequest.target_type == "journal_entry",
            ApprovalRequest.target_id == str(entry.id),
            ApprovalRequest.status == "pending",
        )
    ).scalar_one_or_none()
    if pending:
        raise AppError("APPROVAL_PENDING", "该草稿凭证正在审批中，请先驳回后再删除", status_code=409)
    snap = {"entry_no": entry.entry_no, "period_ym": entry.period_ym, "description": entry.description}
    if entry.source_type == "input_expense":
        from app.modules.treasury.models import Invoice
        invoices = db.scalars(select(Invoice).where(Invoice.journal_entry_id == entry.id).with_for_update()).all()
        if invoices:
            from app.modules.treasury.models import BankTransaction
            for tx in db.scalars(select(BankTransaction).where(BankTransaction.journal_entry_id == entry.id).with_for_update()):
                tx.claim_status = "unclaimed"
                tx.journal_entry_id = None
            for link in db.scalars(select(EvidenceLink).where(
                    EvidenceLink.target_type == "journal_entry", EvidenceLink.target_id == str(entry.id),
                    EvidenceLink.relation_role == "supporting_evidence")):
                db.delete(link)
            from app.modules.coffee.models import GoodsReceipt
            for receipt in db.scalars(select(GoodsReceipt).where(
                    GoodsReceipt.entity_id == entry.entity_id, GoodsReceipt.journal_entry_id == entry.id
            ).with_for_update()):
                receipt.journal_entry_id = None
            for inv in invoices:
                inv.journal_entry_id = None
            db.flush()
    db.delete(entry)
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="journal.delete_draft",
        resource_type="journal_entry",
        resource_id=entry_id,
        before_snapshot=snap,
        ip_address=actor.ip_address,
    )
    if commit:
        db.commit()
    else:
        db.flush()


def post_journal_entry_direct(
    db: Session,
    entry_id: int,
    actor: CurrentUser,
    *,
    commit: bool = True,
) -> JournalEntry:
    entry = db.execute(select(JournalEntry).where(JournalEntry.id == entry_id).with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
    if not entry:
        raise AppError("JOURNAL_NOT_FOUND", f"凭证 ID {entry_id} 不存在", status_code=404)
    if (
        entry.entry_type in {"manual", "opening"}
        or entry.source_type in {"smart_sales", "smart_purchase", "smart_bank", "input_expense"}
    ) and not can_owner_self_approve(actor):
        raise AppError(
            "DUAL_APPROVAL_REQUIRED",
            "手工调整凭证与规范期初凭证必须通过「提交双人审批」由另一位复核人批准过账，禁止单人直接过账",
            status_code=409,
        )
    _post_journal_entry_internal(db, entry, actor)
    if commit:
        db.commit()
        db.refresh(entry)
    return entry


def _sync_employee_payment(db, item):
    if item.item_type != "employee_ap":
        return
    from app.modules.treasury.models import PersonalAdvance
    advance = db.scalar(select(PersonalAdvance).where(
        PersonalAdvance.employee_subledger_item_id == item.id,
        PersonalAdvance.entity_id == item.entity_id).with_for_update())
    if advance and advance.status in ("posted", "settled"):
        if advance.total_amount != item.orig_amount or item.party_id != advance.employee_party_id:
            raise AppError("EMPLOYEE_AP_MISMATCH", "员工应付与报销单不一致", status_code=409)
        advance.status = "settled" if item.status == "settled" else "posted"


def reverse_journal_entry(
    db: Session,
    *,
    entry_id: int,
    reversal_date: date,
    reason: str,
    actor: CurrentUser,
    commit: bool = True,
) -> JournalEntry:
    orig = db.execute(select(JournalEntry).where(JournalEntry.id == entry_id).with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
    if not orig:
        raise AppError("JOURNAL_NOT_FOUND", f"凭证 ID {entry_id} 不存在", status_code=404)
    if orig.status != "posted":
        raise AppError("CANNOT_REVERSE_JOURNAL", f"仅已过账(posted)凭证允许红字冲销（当前：{orig.status}）", status_code=409)

    from .archive_cutover import check_period
    check_period(db, orig.entity_id, orig.period_ym)
    ensure_period_open(db, orig.entity_id, reversal_date)
    if reversal_date < orig.entry_date:
        raise AppError("INVALID_REVERSAL_DATE", "红字冲销日期不能早于原凭证日期", status_code=409)
    if orig.source_type == "input_expense":
        raise AppError("EXPENSE_REVERSAL", "请联动原发票和费用分摊做更正，禁止单独冲销", status_code=409)
    if orig.entry_type == "reversal" or orig.source_type == "personal_advance":
        raise AppError("REVERSAL_SOURCE_REQUIRED", "不能单独冲销反向凭证或员工垫付原凭证，须先核对关联应付", status_code=409)
    if orig.source_type == "sales_cost_correction" or (orig.source_type == "sales_dispatch" and db.scalar(
        select(JournalEntry.id).where(JournalEntry.source_type == "sales_cost_correction",
            JournalEntry.source_id == orig.source_id, JournalEntry.entity_id == orig.entity_id).limit(1))):
        raise AppError("REVERSAL_SOURCE_REQUIRED", "已修正的销售成本及其调整凭证不可单独冲销，请按采购成本流程核对", status_code=409)
    settlement = db.scalar(select(SubledgerSettlement).where(SubledgerSettlement.journal_entry_id == orig.id))
    if settlement:
        from app.modules.treasury.models import BankTransaction
        if reversal_date < settlement.settlement_date:
            raise AppError("INVALID_REVERSAL_DATE", "冲销日期不能早于核销日", status_code=409)
        tx = db.scalar(select(BankTransaction).where(BankTransaction.subledger_settlement_id == settlement.id).with_for_update().execution_options(populate_existing=True))
        if tx:
            ensure_period_open(db, tx.entity_id, tx.tx_date)
            approval = db.scalar(select(ApprovalRequest).where(
                ApprovalRequest.approval_type == "bank_settlement",
                ApprovalRequest.target_id == str(tx.id), ApprovalRequest.status == "approved",
                ApprovalRequest.entity_id == tx.entity_id).order_by(ApprovalRequest.id.desc()).limit(1))
            if approval and approval.payload_json.get("subledger_item_id") == settlement.subledger_item_id:
                tx.party_id = approval.payload_json.get("original_party_id", tx.party_id)
            tx.claim_status = "unclaimed"
            tx.accounting_mode = tx.subledger_settlement_id = tx.claimed_subledger_item_id = None
            tx.journal_entry_id = tx.claimed_by = tx.claimed_at = None
        item = db.scalar(select(SubledgerItem).where(SubledgerItem.id == settlement.subledger_item_id).with_for_update().execution_options(populate_existing=True))
        if not item or item.status == "cancelled" or item.settled_orig_amount < settlement.settled_orig_amount or item.settled_base_amount < settlement.book_base_amount:
            raise AppError("SETTLEMENT_MISMATCH", "已核销金额不符，请先核对往来余额", status_code=409)
        item.settled_orig_amount -= settlement.settled_orig_amount
        item.settled_base_amount -= settlement.book_base_amount
        item.status = "partial" if item.settled_orig_amount else "open"
        _sync_employee_payment(db, item)
    origin_subledgers = db.execute(
        select(SubledgerItem).where(SubledgerItem.journal_entry_id == orig.id).with_for_update().execution_options(populate_existing=True)
    ).scalars().all()
    for sl_item in origin_subledgers:
        if sl_item.status == "cancelled":
            continue
        if sl_item.settled_orig_amount > Decimal("0") or sl_item.settled_base_amount > Decimal("0"):
            raise AppError(
                "SUBLEDGER_ALREADY_SETTLED",
                f"关联往来单据 {sl_item.item_no} 已存在核销记录，请先冲销核销凭证后再红冲原凭证",
                status_code=409,
            )
        sl_item.status = "cancelled"

    # Guard against orphaning operational business documents that require dedicated reversal flows,
    # and roll back direct BankTransaction / Invoice journal links in the same transaction.
    from app.modules.coffee.models import GoodsReceipt, InventoryMovement, SalesDispatch, Stocktake
    from app.modules.treasury.models import (
        BankTransaction,
        BankTxAllocation,
        ExpenseAllocation,
        Invoice,
        InvoiceTaxEvent,
        OperatingExpense,
        PersonalAdvance,
        TaxReconciliationPeriod,
    )

    linked_blockers: list[tuple[str, bool]] = [
        ("发票税务认证事件", bool(db.scalar(select(InvoiceTaxEvent.id).where(InvoiceTaxEvent.journal_entry_id == orig.id).limit(1)))),
        ("经营费用单", bool(db.scalar(select(OperatingExpense.id).where(OperatingExpense.journal_entry_id == orig.id).limit(1)))),
        ("费用分摊单", bool(db.scalar(select(ExpenseAllocation.id).where(
            or_(ExpenseAllocation.journal_entry_id == orig.id, ExpenseAllocation.recall_journal_entry_id == orig.id)
        ).limit(1)))),
        ("员工垫付单", bool(db.scalar(select(PersonalAdvance.id).where(PersonalAdvance.journal_entry_id == orig.id).limit(1)))),
        ("税务核对期间", bool(db.scalar(select(TaxReconciliationPeriod.id).where(TaxReconciliationPeriod.journal_entry_id == orig.id).limit(1)))),
        ("银行流水拆分单", bool(db.scalar(select(BankTxAllocation.id).where(BankTxAllocation.journal_entry_id == orig.id).limit(1)))),
        ("采购入库单", bool(db.scalar(select(GoodsReceipt.id).where(
            or_(GoodsReceipt.journal_entry_id == orig.id, GoodsReceipt.packaging_journal_entry_id == orig.id)
        ).limit(1)))),
        ("库存出入库单", bool(db.scalar(select(InventoryMovement.id).where(InventoryMovement.journal_entry_id == orig.id).limit(1)))),
        ("库存盘点单", bool(db.scalar(select(Stocktake.id).where(Stocktake.journal_entry_id == orig.id).limit(1)))),
        ("销售出库单", bool(db.scalar(select(SalesDispatch.id).where(SalesDispatch.journal_entry_id == orig.id).limit(1)))),
    ]
    blocked_labels = [label for label, exists in linked_blockers if exists]
    if blocked_labels:
        raise AppError(
            "LINKED_BUSINESS_DOCUMENT_EXISTS",
            f"该凭证已关联业务单据（{'、'.join(blocked_labels)}），禁止单独红冲，请通过对应业务模块更正或冲销",
            status_code=409,
        )

    direct_bank_txs = db.execute(
        select(BankTransaction)
        .where(
            BankTransaction.journal_entry_id == orig.id,
            BankTransaction.subledger_settlement_id.is_(None),
        )
        .with_for_update()
    ).scalars().all()
    for tx in direct_bank_txs:
        ensure_period_open(db, tx.entity_id, tx.tx_date)
        tx.claim_status = "unclaimed"
        tx.accounting_mode = None
        tx.journal_entry_id = None
        tx.claimed_by = None
        tx.claimed_at = None

    direct_invoices = db.execute(
        select(Invoice).where(Invoice.journal_entry_id == orig.id).with_for_update()
    ).scalars().all()
    for inv in direct_invoices:
        inv.journal_entry_id = None
    orig_lines = db.execute(
        select(JournalLine).where(JournalLine.entry_id == orig.id).order_by(JournalLine.line_no)
    ).scalars().all()

    now = datetime.now(timezone.utc)
    rev = JournalEntry(
        entry_no=_gen_no("REV", reversal_date),
        entity_id=orig.entity_id,
        entry_date=reversal_date,
        period_ym=reversal_date.strftime("%Y-%m"),
        entry_type="reversal",
        description=f"红冲原凭证 {orig.entry_no}：{reason.strip()}",
        source_type="journal_reversal",
        source_id=str(orig.id),
        status="draft",
        total_base_debit=orig.total_base_credit,
        total_base_credit=orig.total_base_debit,
        reverses_entry_id=orig.id,
        created_by=actor.id,
    )
    db.add(rev)
    db.flush()

    for ln in orig_lines:
        db.add(
            JournalLine(
                entry_id=rev.id,
                line_no=ln.line_no,
                account_id=ln.account_id,
                business_line_id=ln.business_line_id,
                project_id=ln.project_id,
                party_id=ln.party_id,
                memo=f"[红冲] {ln.memo}"[:255],
                currency_code=ln.currency_code,
                orig_debit=ln.orig_credit,
                orig_credit=ln.orig_debit,
                exchange_rate=ln.exchange_rate,
                rate_date=ln.rate_date,
                rate_source=ln.rate_source,
                base_debit=ln.base_credit,
                base_credit=ln.base_debit,
            )
        )
    db.flush()

    rev.status = "posted"
    rev.posted_by = actor.id
    rev.posted_at = now
    orig.status = "reversed"
    orig.reversed_by_entry_id = rev.id

    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="journal.reverse",
        resource_type="journal_entry",
        resource_id=orig.id,
        before_snapshot={"status": "posted"},
        after_snapshot={"status": "reversed", "reversed_by_entry_id": rev.id, "reversal_no": rev.entry_no, "reason": reason},
        ip_address=actor.ip_address,
    )
    if commit:
        db.commit()
        db.refresh(rev)
    return rev


# ---------------------------------------------------------------------------
# Dual-Person Approval Decisions
# ---------------------------------------------------------------------------

def approve_request(db: Session, request_id: int, note: str, actor: CurrentUser) -> ApprovalRequest:
    req = db.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id).with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
    if not req:
        raise AppError("APPROVAL_NOT_FOUND", f"审批单 ID {request_id} 不存在", status_code=404)
    if req.status != "pending":
        raise AppError("APPROVAL_ALREADY_DECIDED", f"该审批单当前状态为 {req.status}，不可重复审批", status_code=409)
    is_self = req.requested_by == actor.id
    if is_self and not can_owner_self_approve(actor):
        raise AppError(
            "SELF_APPROVAL_FORBIDDEN",
            "内控硬拦截：严禁自审！提交人与复核审批人必须为不同具名账号",
            status_code=403,
        )

    # Execute downstream action atomically inside the same DB transaction
    if req.approval_type in {"manual_journal", "opening_journal"}:
        entry = db.execute(
            select(JournalEntry).where(JournalEntry.id == int(req.target_id)).with_for_update().execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if not entry:
            raise AppError("JOURNAL_NOT_FOUND", "关联凭证不存在", status_code=404)
        if entry.created_by == actor.id and not can_owner_self_approve(actor):
            raise AppError("SELF_APPROVAL_FORBIDDEN", "制单人不能复核自己制作的凭证", status_code=403)
        _post_journal_entry_internal(db, entry, actor)
    elif req.approval_type == "period_close":
        period = db.execute(
            select(AccountingPeriod).where(AccountingPeriod.id == int(req.target_id)).with_for_update().execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if not period:
            raise AppError("PERIOD_NOT_FOUND", "关联会计期间不存在", status_code=404)
        check = evaluate_period_close_checks(db, period.id, exclude_approval_id=req.id)
        if not check.can_close:
            failed_msgs = [f"[{c.title}] {c.detail}" for c in check.checks if not c.passed]
            raise AppError("PERIOD_CLOSE_BLOCKED", "关账终审硬阻断：" + "；".join(failed_msgs), status_code=409)
        before_p = {"status": period.status}
        period.status = "closed"
        period.locked_at = datetime.now(timezone.utc)
        period.locked_by = actor.id
        period.close_checklist_json = check.model_dump(mode="json")
        write_audit_log(
            db,
            actor_user_id=actor.id,
            actor_username=actor.username,
            action="period.close_locked",
            resource_type="accounting_period",
            resource_id=period.id,
            before_snapshot=before_p,
            after_snapshot={"status": "closed", "period_ym": period.period_ym, "locked_by": actor.username},
            ip_address=actor.ip_address,
        )
    elif req.approval_type in _APPROVAL_APPROVE_HANDLERS:
        _APPROVAL_APPROVE_HANDLERS[req.approval_type](db, req, actor)

    req.status = "approved"
    # In solo-owner mode, leave approved_by=NULL when actor == requested_by so
    # existing PostgreSQL CHECK (approved_by IS NULL OR approved_by <> requested_by)
    # remains valid with zero schema migration while audit_logs records full attribution.
    req.approved_by = None if is_self else actor.id
    req.approved_at = datetime.now(timezone.utc)
    req.decision_note = note.strip() or ("老板单人确认通过" if is_self else "复核通过")
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="approval.approve",
        resource_type="approval_request",
        resource_id=req.id,
        before_snapshot={"status": "pending"},
        after_snapshot={
            "status": "approved",
            "approval_type": req.approval_type,
            "target_type": req.target_type,
            "target_id": req.target_id,
            "approved_by": actor.username,
            "self_approved": is_self,
            "decision_note": req.decision_note,
        },
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(req)
    return req


def reject_request(db: Session, request_id: int, note: str, actor: CurrentUser) -> ApprovalRequest:
    req = db.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id).with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
    if not req:
        raise AppError("APPROVAL_NOT_FOUND", f"审批单 ID {request_id} 不存在", status_code=404)
    if req.status != "pending":
        raise AppError("APPROVAL_ALREADY_DECIDED", f"该审批单当前状态为 {req.status}", status_code=409)
    is_self = req.requested_by == actor.id
    if is_self and not can_owner_self_approve(actor):
        raise AppError("SELF_APPROVAL_FORBIDDEN", "内控硬拦截：严禁自审或自驳回自己提交的审批单", status_code=403)

    if req.approval_type == "period_close":
        period = db.execute(
            select(AccountingPeriod).where(AccountingPeriod.id == int(req.target_id)).with_for_update().execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if period and period.status == "closing_pending":
            period.status = "open"
    elif req.approval_type in _APPROVAL_REJECT_HANDLERS:
        _APPROVAL_REJECT_HANDLERS[req.approval_type](db, req, actor)

    req.status = "rejected"
    req.approved_by = None if is_self else actor.id
    req.approved_at = datetime.now(timezone.utc)
    req.decision_note = note.strip() or ("老板单人驳回" if is_self else "复核驳回")
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="approval.reject",
        resource_type="approval_request",
        resource_id=req.id,
        before_snapshot={"status": "pending"},
        after_snapshot={
            "status": "rejected",
            "approved_by": actor.username,
            "self_rejected": is_self,
            "decision_note": req.decision_note,
        },
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(req)
    return req


def cancel_request(db: Session, request_id: int, note: str, actor: CurrentUser) -> ApprovalRequest:
    """Allow the original requester (or an owner) to withdraw a pending approval and release locked targets."""
    req = db.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id).with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
    if not req:
        raise AppError("APPROVAL_NOT_FOUND", f"审批单 ID {request_id} 不存在", status_code=404)
    if req.status != "pending":
        raise AppError("APPROVAL_ALREADY_DECIDED", f"该审批单当前状态为 {req.status}，无法撤回", status_code=409)
    if req.requested_by != actor.id and "owner" not in actor.roles:
        raise AppError("CANCEL_FORBIDDEN", "仅原提交人或系统所有者可撤回待审申请", status_code=403)

    if req.approval_type == "period_close":
        period = db.execute(
            select(AccountingPeriod).where(AccountingPeriod.id == int(req.target_id)).with_for_update().execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if period and period.status == "closing_pending":
            period.status = "open"
    elif req.approval_type in _APPROVAL_REJECT_HANDLERS:
        _APPROVAL_REJECT_HANDLERS[req.approval_type](db, req, actor)

    req.status = "cancelled"
    req.approved_by = None
    req.approved_at = None
    req.decision_note = note.strip() or "提交人自行撤回"
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="approval.cancel",
        resource_type="approval_request",
        resource_id=req.id,
        before_snapshot={"status": "pending"},
        after_snapshot={"status": "cancelled", "cancelled_by": actor.username, "decision_note": req.decision_note},
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(req)
    return req


# ---------------------------------------------------------------------------
# Subledger Items & Multi-Currency FX Settlements
# ---------------------------------------------------------------------------

def _resolve_account_by_id_or_code(db: Session, account_id: int | None, default_code: str) -> Account:
    if account_id is not None:
        acc = db.execute(select(Account).where(Account.id == account_id)).scalar_one_or_none()
        if not acc:
            raise AppError("ACCOUNT_NOT_FOUND", f"科目 ID {account_id} 不存在", status_code=404)
        return acc
    acc = db.execute(select(Account).where(Account.code == default_code)).scalar_one_or_none()
    if not acc:
        raise AppError("ACCOUNT_NOT_FOUND", f"默认科目 {default_code} 不存在", status_code=422)
    return acc


def create_subledger_item(
    db: Session,
    payload: SubledgerItemCreateRequest,
    actor: CurrentUser,
    *,
    commit: bool = True,
    existing_journal_id: int | None = None,
) -> SubledgerItem:
    if payload.idempotency_key:
        existing_sl = db.execute(
            select(SubledgerItem).where(SubledgerItem.idempotency_key == payload.idempotency_key)
        ).scalar_one_or_none()
        if existing_sl:
            return existing_sl

    entity, base_minor = _get_entity_and_base_minor(db, payload.entity_id)
    ensure_period_open(db, entity.id, payload.doc_date)

    party = db.execute(select(Party).where(Party.id == payload.party_id)).scalar_one_or_none()
    if not party or not party.is_active or party.entity_id not in (None, entity.id):
        raise AppError("PARTY_NOT_FOUND", "请选择本主体有效的往来单位", status_code=404)

    currencies = _get_currency_map(db)
    curr = payload.currency_code.strip().upper()
    if curr != "CNY":
        raise AppError("CNY_REQUIRED", "仅支持人民币 CNY", status_code=400)
    if curr not in currencies:
        raise AppError("INVALID_CURRENCY", f"币种代码无效: {curr}", status_code=400)
    orig_minor = currencies[curr]

    orig_amt = quantize_money(payload.orig_amount, minor_unit=orig_minor, field_name="orig_amount")
    if orig_amt <= Decimal("0"):
        raise AppError("INVALID_AMOUNT", "往来金额必须大于 0", status_code=400)

    rate = quantize_rate(payload.exchange_rate, field_name="exchange_rate")
    if curr == entity.base_currency and rate != Decimal("1.00000000"):
        raise AppError("BASE_CURRENCY_RATE_INVALID", f"本位币({curr})汇率必须为 1.00000000", status_code=400)

    base_amt = quantize_money(orig_amt * rate, minor_unit=base_minor, field_name="base_amount")
    ctrl_acc = _resolve_account_by_id_or_code(db, payload.account_id, DEFAULT_CONTROL_ACCOUNT_CODE[payload.item_type])

    journal_id = existing_journal_id
    if payload.auto_post_journal:
        default_counter = "5001" if payload.item_type in {"ar", "advance_in"} else "5602"
        counter_acc = _resolve_account_by_id_or_code(db, payload.counter_account_id, default_counter)
        is_debit_normal = payload.item_type in DEBIT_NORMAL_SUBLEDGER
        lines = [
            JournalLineIn(
                account_id=ctrl_acc.id,
                business_line_id=payload.business_line_id,
                party_id=party.id,
                memo=payload.memo or f"往来建账 {party.name}",
                currency_code=curr,
                orig_debit=orig_amt if is_debit_normal else Decimal("0"),
                orig_credit=Decimal("0") if is_debit_normal else orig_amt,
                exchange_rate=rate,
                rate_date=payload.doc_date,
            ),
            JournalLineIn(
                account_id=counter_acc.id,
                business_line_id=payload.business_line_id,
                party_id=party.id,
                memo=payload.memo or f"往来对方科目 {party.name}",
                currency_code=curr,
                orig_debit=Decimal("0") if is_debit_normal else orig_amt,
                orig_credit=orig_amt if is_debit_normal else Decimal("0"),
                exchange_rate=rate,
                rate_date=payload.doc_date,
            ),
        ]
        je = create_journal_entry(
            db,
            JournalEntryCreateRequest(
                entity_id=entity.id,
                entry_date=payload.doc_date,
                entry_type="auto",
                description=f"往来子账建账({payload.item_type.upper()}) - {party.name} {payload.memo}".strip(),
                source_type="subledger_item",
                idempotency_key=f"sl_je:{payload.idempotency_key}" if payload.idempotency_key else None,
                lines=lines,
            ),
            actor,
            auto_post=True,
            commit=False,
        )
        journal_id = je.id

    item = SubledgerItem(
        item_no=_gen_no(f"SL-{payload.item_type.upper()}", payload.doc_date),
        item_type=payload.item_type,
        entity_id=entity.id,
        business_line_id=payload.business_line_id,
        party_id=party.id,
        account_id=ctrl_acc.id,
        source_type=payload.source_type,
        source_id=payload.source_id,
        idempotency_key=payload.idempotency_key,
        doc_date=payload.doc_date,
        due_date=payload.due_date,
        currency_code=curr,
        orig_amount=orig_amt,
        exchange_rate=rate,
        base_amount=base_amt,
        settled_orig_amount=quantize_money("0", minor_unit=orig_minor),
        settled_base_amount=quantize_money("0", minor_unit=base_minor),
        status="open",
        journal_entry_id=journal_id,
        memo=payload.memo.strip(),
        created_by=actor.id,
    )
    db.add(item)
    db.flush()
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="subledger.create",
        resource_type="subledger_item",
        resource_id=item.id,
        after_snapshot={
            "item_no": item.item_no,
            "item_type": item.item_type,
            "party_id": item.party_id,
            "currency_code": item.currency_code,
            "orig_amount": str(orig_amt),
            "base_amount": str(base_amt),
            "journal_entry_id": journal_id,
        },
        ip_address=actor.ip_address,
    )
    if commit:
        db.commit()
        db.refresh(item)
    return item


def settle_subledger_item(
    db: Session,
    *,
    item_id: int,
    payload: SubledgerSettleRequest,
    actor: CurrentUser,
    commit: bool = True,
    approved_bank_tx=None,
) -> SubledgerSettlement:
    """Settle AR/AP item (full or partial), compute exact realized FX gain/loss, and post balanced JE."""
    item = db.execute(select(SubledgerItem).where(SubledgerItem.id == item_id).with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
    if not item:
        raise AppError("SUBLEDGER_NOT_FOUND", f"往来子账 ID {item_id} 不存在", status_code=404)
    if item.source_type == "input_expense" and approved_bank_tx is None:
        raise AppError("INVOICE_BANK_REQUIRED", "发票应付请通过银行流水提交核销审批", status_code=409)
    if item.status not in {"open", "partial"}:
        raise AppError("SUBLEDGER_NOT_SETTLEABLE", f"往来项 {item.item_no} 当前状态为 {item.status}，不可核销", status_code=409)

    entity, base_minor = _get_entity_and_base_minor(db, item.entity_id)
    ensure_period_open(db, item.entity_id, payload.settlement_date)
    if item.currency_code != "CNY" or entity.base_currency != "CNY":
        raise AppError("CNY_REQUIRED", "仅支持人民币核销", status_code=400)

    currencies = _get_currency_map(db)
    orig_minor = currencies.get(item.currency_code, 2)

    remaining_orig = quantize_money(item.orig_amount - item.settled_orig_amount, minor_unit=orig_minor)
    remaining_base = quantize_money(item.base_amount - item.settled_base_amount, minor_unit=base_minor)
    settled_orig = quantize_money(payload.settled_orig_amount, minor_unit=orig_minor, field_name="settled_orig_amount")
    if settled_orig <= Decimal("0"):
        raise AppError("INVALID_SETTLEMENT_AMOUNT", "核销原币金额必须大于 0", status_code=400)
    if settled_orig > remaining_orig:
        raise AppError(
            "OVER_SETTLEMENT_BLOCKED",
            f"超额核销拦截：本次核销 {settled_orig} {item.currency_code} 超过未核销余额 {remaining_orig}",
            status_code=409,
        )

    settle_rate = quantize_rate(payload.settlement_rate, field_name="settlement_rate")
    if item.currency_code == entity.base_currency and settle_rate != Decimal("1.00000000"):
        raise AppError("BASE_CURRENCY_RATE_INVALID", f"本位币({item.currency_code})核销汇率必须为 1.00000000", status_code=400)

    # Exact book base amount (full remaining settlement clears exact remaining base with zero rounding residue)
    if settled_orig == remaining_orig:
        book_base = remaining_base
    else:
        book_base = quantize_money(settled_orig * item.exchange_rate, minor_unit=base_minor, field_name="book_base_amount")

    bank_base = quantize_money(settled_orig * settle_rate, minor_unit=base_minor, field_name="bank_base_amount")

    is_debit_normal = item.item_type in DEBIT_NORMAL_SUBLEDGER
    # Convention: realized_fx_diff > 0 is FX GAIN (Credit 5603003); < 0 is FX LOSS (Debit 5603003)
    realized_fx = (bank_base - book_base) if is_debit_normal else (book_base - bank_base)
    realized_fx = quantize_money(realized_fx, minor_unit=base_minor)

    cash_acc = _resolve_account_by_id_or_code(db, payload.cash_account_id, "1002")
    fx_acc = _resolve_account_by_id_or_code(db, payload.fx_account_id, FX_DIFFERENCE) if realized_fx != Decimal("0") else None

    # Build strictly balanced settlement journal entry (all base lines sum equal)
    now = datetime.now(timezone.utc)
    je_lines: list[JournalLine] = []
    if is_debit_normal:
        # AR / Advance Out collection: Dr Cash (bank_base), Cr Subledger (book_base), +/- FX
        je_lines.append(
            JournalLine(
                line_no=1,
                account_id=cash_acc.id,
                business_line_id=item.business_line_id,
                party_id=item.party_id,
                memo=f"核销收款 {item.item_no}",
                currency_code=item.currency_code,
                orig_debit=settled_orig,
                orig_credit=Decimal("0"),
                exchange_rate=settle_rate,
                rate_date=payload.settlement_date,
                base_debit=bank_base,
                base_credit=Decimal("0"),
            )
        )
        je_lines.append(
            JournalLine(
                line_no=2,
                account_id=item.account_id,
                business_line_id=item.business_line_id,
                party_id=item.party_id,
                memo=f"冲销应收/预付 {item.item_no}",
                currency_code=item.currency_code,
                orig_debit=Decimal("0"),
                orig_credit=settled_orig,
                exchange_rate=item.exchange_rate,
                rate_date=item.doc_date,
                base_debit=Decimal("0"),
                base_credit=book_base,
            )
        )
    else:
        # AP / Employee AP / Advance In payment: Dr Subledger (book_base), Cr Cash (bank_base), +/- FX
        je_lines.append(
            JournalLine(
                line_no=1,
                account_id=item.account_id,
                business_line_id=item.business_line_id,
                party_id=item.party_id,
                memo=f"核销应付/预收 {item.item_no}",
                currency_code=item.currency_code,
                orig_debit=settled_orig,
                orig_credit=Decimal("0"),
                exchange_rate=item.exchange_rate,
                rate_date=item.doc_date,
                base_debit=book_base,
                base_credit=Decimal("0"),
            )
        )
        je_lines.append(
            JournalLine(
                line_no=2,
                account_id=cash_acc.id,
                business_line_id=item.business_line_id,
                party_id=item.party_id,
                memo=f"核销付款 {item.item_no}",
                currency_code=item.currency_code,
                orig_debit=Decimal("0"),
                orig_credit=settled_orig,
                exchange_rate=settle_rate,
                rate_date=payload.settlement_date,
                base_debit=Decimal("0"),
                base_credit=bank_base,
            )
        )

    if realized_fx != Decimal("0") and fx_acc is not None:
        fx_abs = abs(realized_fx)
        je_lines.append(
            JournalLine(
                line_no=3,
                account_id=fx_acc.id,
                business_line_id=item.business_line_id,
                party_id=item.party_id,
                memo=f"已实现汇兑{'收益' if realized_fx > 0 else '损失'} {item.item_no}",
                currency_code=entity.base_currency,
                orig_debit=fx_abs if realized_fx < 0 else Decimal("0"),
                orig_credit=fx_abs if realized_fx > 0 else Decimal("0"),
                exchange_rate=Decimal("1.00000000"),
                rate_date=payload.settlement_date,
                base_debit=fx_abs if realized_fx < 0 else Decimal("0"),
                base_credit=fx_abs if realized_fx > 0 else Decimal("0"),
            )
        )

    tot_d, tot_c = assert_balanced(
        [ln.base_debit for ln in je_lines],
        [ln.base_credit for ln in je_lines],
        minor_unit=base_minor,
    )

    je = JournalEntry(
        entry_no=_gen_no("JE-STL", payload.settlement_date),
        entity_id=item.entity_id,
        entry_date=payload.settlement_date,
        period_ym=payload.settlement_date.strftime("%Y-%m"),
        entry_type="auto",
        description=f"往来核销 {item.item_no} ({settled_orig} {item.currency_code}) {payload.memo}".strip(),
        source_type="subledger_settlement",
        source_id=str(item.id),
        status="draft",
        total_base_debit=tot_d,
        total_base_credit=tot_c,
        created_by=actor.id,
    )
    db.add(je)
    db.flush()
    for ln in je_lines:
        if approved_bank_tx is not None:
            ln.project_id = approved_bank_tx.project_id
        ln.entry_id = je.id
        db.add(ln)
    db.flush()
    je.status = "posted"
    je.posted_by = actor.id
    je.posted_at = now
    db.flush()

    settlement = SubledgerSettlement(
        settlement_no=_gen_no("STL", payload.settlement_date),
        subledger_item_id=item.id,
        entity_id=item.entity_id,
        settlement_date=payload.settlement_date,
        period_ym=payload.settlement_date.strftime("%Y-%m"),
        currency_code=item.currency_code,
        settled_orig_amount=settled_orig,
        settlement_rate=settle_rate,
        bank_base_amount=bank_base,
        book_base_amount=book_base,
        realized_fx_diff=realized_fx,
        cash_account_id=cash_acc.id,
        fx_account_id=fx_acc.id if fx_acc else None,
        journal_entry_id=je.id,
        memo=payload.memo.strip(),
        created_by=actor.id,
    )
    db.add(settlement)
    db.flush()

    item.settled_orig_amount = quantize_money(item.settled_orig_amount + settled_orig, minor_unit=orig_minor)
    item.settled_base_amount = quantize_money(item.settled_base_amount + book_base, minor_unit=base_minor)
    item.status = "settled" if item.settled_orig_amount >= item.orig_amount else "partial"
    _sync_employee_payment(db, item)

    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="subledger.settle",
        resource_type="subledger_settlement",
        resource_id=settlement.id,
        after_snapshot={
            "settlement_no": settlement.settlement_no,
            "item_no": item.item_no,
            "settled_orig_amount": str(settled_orig),
            "book_base_amount": str(book_base),
            "bank_base_amount": str(bank_base),
            "realized_fx_diff": str(realized_fx),
            "journal_entry_id": je.id,
            "new_item_status": item.status,
        },
        ip_address=actor.ip_address,
    )
    if commit:
        db.commit()
        db.refresh(settlement)
    return settlement


# ---------------------------------------------------------------------------
# Read Projections (Enriched DTOs & Trial Balance)
# ---------------------------------------------------------------------------

def serialize_journal_entries(db: Session, entries: list[JournalEntry]) -> list[JournalEntryOut]:
    if not entries:
        return []
    currencies = _get_currency_map(db)
    entity_ids = {e.entity_id for e in entries}
    entities = {en.id: en for en in db.execute(select(Entity).where(Entity.id.in_(entity_ids))).scalars().all()}

    entry_ids = [e.id for e in entries]
    lines = db.execute(
        select(JournalLine).where(JournalLine.entry_id.in_(entry_ids)).order_by(JournalLine.entry_id, JournalLine.line_no)
    ).scalars().all()
    acc_ids = {ln.account_id for ln in lines}
    party_ids = {ln.party_id for ln in lines if ln.party_id is not None}
    accs = {a.id: a for a in db.execute(select(Account).where(Account.id.in_(acc_ids))).scalars().all()} if acc_ids else {}
    parties = {p.id: p for p in db.execute(select(Party).where(Party.id.in_(party_ids))).scalars().all()} if party_ids else {}

    entry_base_minor = {
        e.id: currencies.get(entities[e.entity_id].base_currency, 2) if e.entity_id in entities else 2
        for e in entries
    }

    lines_by_entry: dict[int, list[JournalLineOut]] = {}
    for ln in lines:
        a = accs.get(ln.account_id)
        p = parties.get(ln.party_id) if ln.party_id else None
        orig_minor = currencies.get(ln.currency_code, 2)
        base_minor = entry_base_minor.get(ln.entry_id, 2)
        lines_by_entry.setdefault(ln.entry_id, []).append(
            JournalLineOut(
                id=ln.id,
                line_no=ln.line_no,
                account_id=ln.account_id,
                account_code=a.code if a else None,
                account_name=a.name if a else None,
                business_line_id=ln.business_line_id,
                project_id=ln.project_id,
                party_id=ln.party_id,
                party_name=p.name if p else None,
                memo=ln.memo,
                currency_code=ln.currency_code,
                orig_debit=str(quantize_money(ln.orig_debit, minor_unit=orig_minor)),
                orig_credit=str(quantize_money(ln.orig_credit, minor_unit=orig_minor)),
                exchange_rate=str(quantize_rate(ln.exchange_rate)),
                rate_date=ln.rate_date,
                rate_source=ln.rate_source,
                base_debit=str(quantize_money(ln.base_debit, minor_unit=base_minor)),
                base_credit=str(quantize_money(ln.base_credit, minor_unit=base_minor)),
            )
        )

    out: list[JournalEntryOut] = []
    for e in entries:
        bm = entry_base_minor.get(e.id, 2)
        out.append(
            JournalEntryOut(
                id=e.id,
                entry_no=e.entry_no,
                entity_id=e.entity_id,
                entry_date=e.entry_date,
                period_ym=e.period_ym,
                entry_type=e.entry_type,
                description=e.description,
                source_type=e.source_type,
                source_id=e.source_id,
                idempotency_key=e.idempotency_key,
                status=e.status,
                total_base_debit=str(quantize_money(e.total_base_debit, minor_unit=bm)),
                total_base_credit=str(quantize_money(e.total_base_credit, minor_unit=bm)),
                evidence_file_id=e.evidence_file_id,
                reversed_by_entry_id=e.reversed_by_entry_id,
                reverses_entry_id=e.reverses_entry_id,
                created_by=e.created_by,
                posted_by=e.posted_by,
                posted_at=e.posted_at,
                created_at=e.created_at,
                lines=lines_by_entry.get(e.id, []),
            )
        )
    return out


def serialize_subledger_items(db: Session, items: list[SubledgerItem]) -> list[SubledgerItemOut]:
    if not items:
        return []
    currencies = _get_currency_map(db)
    entity_ids = {i.entity_id for i in items}
    entities = {en.id: en for en in db.execute(select(Entity).where(Entity.id.in_(entity_ids))).scalars().all()}
    party_ids = {i.party_id for i in items}
    acc_ids = {i.account_id for i in items}
    parties = {p.id: p for p in db.execute(select(Party).where(Party.id.in_(party_ids))).scalars().all()}
    accs = {a.id: a for a in db.execute(select(Account).where(Account.id.in_(acc_ids))).scalars().all()}
    out: list[SubledgerItemOut] = []
    for i in items:
        p = parties.get(i.party_id)
        a = accs.get(i.account_id)
        om = currencies.get(i.currency_code, 2)
        bm = currencies.get(entities[i.entity_id].base_currency, 2) if i.entity_id in entities else 2
        out.append(
            SubledgerItemOut(
                id=i.id,
                item_no=i.item_no,
                item_type=i.item_type,
                entity_id=i.entity_id,
                business_line_id=i.business_line_id,
                party_id=i.party_id,
                party_name=p.name if p else None,
                account_id=i.account_id,
                account_code=a.code if a else None,
                account_name=a.name if a else None,
                source_type=i.source_type,
                source_id=i.source_id,
                doc_date=i.doc_date,
                due_date=i.due_date,
                currency_code=i.currency_code,
                orig_amount=str(quantize_money(i.orig_amount, minor_unit=om)),
                exchange_rate=str(quantize_rate(i.exchange_rate)),
                base_amount=str(quantize_money(i.base_amount, minor_unit=bm)),
                settled_orig_amount=str(quantize_money(i.settled_orig_amount, minor_unit=om)),
                settled_base_amount=str(quantize_money(i.settled_base_amount, minor_unit=bm)),
                remaining_orig_amount=str(quantize_money(i.orig_amount - i.settled_orig_amount, minor_unit=om)),
                remaining_base_amount=str(quantize_money(i.base_amount - i.settled_base_amount, minor_unit=bm)),
                status=i.status,
                journal_entry_id=i.journal_entry_id,
                memo=i.memo,
                created_at=i.created_at,
            )
        )
    return out


def serialize_settlements(db: Session, rows: list[SubledgerSettlement]) -> list[dict[str, Any]]:
    if not rows:
        return []
    statuses = dict(db.execute(select(JournalEntry.id, JournalEntry.status).where(
        JournalEntry.id.in_([r.journal_entry_id for r in rows]))).all())
    currencies = _get_currency_map(db)
    entity_ids = {r.entity_id for r in rows}
    entities = {en.id: en for en in db.execute(select(Entity).where(Entity.id.in_(entity_ids))).scalars().all()}
    out = []
    for r in rows:
        om = currencies.get(r.currency_code, 2)
        bm = currencies.get(entities[r.entity_id].base_currency, 2) if r.entity_id in entities else 2
        out.append(
            {
                "id": r.id,
                "settlement_no": r.settlement_no,
                "journal_status": statuses.get(r.journal_entry_id),
                "subledger_item_id": r.subledger_item_id,
                "entity_id": r.entity_id,
                "settlement_date": r.settlement_date,
                "period_ym": r.period_ym,
                "currency_code": r.currency_code,
                "settled_orig_amount": str(quantize_money(r.settled_orig_amount, minor_unit=om)),
                "settlement_rate": str(quantize_rate(r.settlement_rate)),
                "bank_base_amount": str(quantize_money(r.bank_base_amount, minor_unit=bm)),
                "book_base_amount": str(quantize_money(r.book_base_amount, minor_unit=bm)),
                "realized_fx_diff": str(quantize_money(r.realized_fx_diff, minor_unit=bm)),
                "cash_account_id": r.cash_account_id,
                "fx_account_id": r.fx_account_id,
                "journal_entry_id": r.journal_entry_id,
                "memo": r.memo,
                "created_by": r.created_by,
                "created_at": r.created_at,
            }
        )
    return out


def serialize_approval_requests(db: Session, reqs: list[ApprovalRequest]) -> list[ApprovalRequestOut]:
    if not reqs:
        return []
    uids = {r.requested_by for r in reqs} | {r.approved_by for r in reqs if r.approved_by is not None}
    users = {u.id: u.display_name for u in db.execute(select(User).where(User.id.in_(uids))).scalars().all()}
    return [
        ApprovalRequestOut(
            id=r.id,
            request_no=r.request_no,
            entity_id=r.entity_id,
            approval_type=r.approval_type,
            target_type=r.target_type,
            target_id=r.target_id,
            status=r.status,
            requested_by=r.requested_by,
            requested_by_name=users.get(r.requested_by),
            requested_at=r.requested_at,
            request_note=r.request_note,
            approved_by=r.approved_by,
            approved_by_name=users.get(r.approved_by) if r.approved_by else None,
            approved_at=r.approved_at,
            decision_note=r.decision_note,
            payload_json=r.payload_json or {},
        )
        for r in reqs
    ]


def compute_trial_balance(db: Session, entity_id: int, period_ym: str | None = None) -> TrialBalanceOut:
    _, base_minor = _get_entity_and_base_minor(db, entity_id)
    stmt = (
        select(
            Account.id,
            Account.code,
            Account.name,
            Account.category,
            Account.normal_side,
            func.coalesce(func.sum(JournalLine.base_debit), 0).label("debit_sum"),
            func.coalesce(func.sum(JournalLine.base_credit), 0).label("credit_sum"),
        )
        .join(JournalLine, JournalLine.account_id == Account.id)
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .where(
            JournalEntry.entity_id == entity_id,
            JournalEntry.status.in_(REPORTABLE_JOURNAL_STATUSES),
        )
        .group_by(Account.id, Account.code, Account.name, Account.category, Account.normal_side)
        .order_by(Account.code)
    )
    if period_ym:
        stmt = stmt.where(JournalEntry.period_ym == period_ym)

    from .archive_cutover import START, archive_rows
    history = archive_rows(db, entity_id, period_ym or "9999-12") if not period_ym or period_ym < START else None
    if history is not None:
        stmt = stmt.where(JournalEntry.period_ym >= START)
    rows_raw = db.execute(stmt).all()
    if history is not None:
        totals = {row[0]: list(row) for row in rows_raw}
        accounts = {a.id: a for a in db.scalars(select(Account))}
        for _, _, _, ym, _, _, aid, dr, cr in history:
            if period_ym and ym != period_ym:
                continue
            a = accounts[aid]
            row = totals.setdefault(aid, [aid, a.code, a.name, a.category, a.normal_side, Decimal(0), Decimal(0)])
            row[5] += dr
            row[6] += cr
        rows_raw = sorted(totals.values(), key=lambda r: r[1])
    zero = quantize_money("0", minor_unit=base_minor)
    tot_d = zero
    tot_c = zero
    out_rows: list[TrialBalanceRowOut] = []
    for acc_id, code, name, cat, side, d_sum, c_sum in rows_raw:
        d = quantize_money(d_sum, minor_unit=base_minor)
        c = quantize_money(c_sum, minor_unit=base_minor)
        tot_d += d
        tot_c += c
        net = (d - c) if side == "debit" else (c - d)
        out_rows.append(
            TrialBalanceRowOut(
                account_id=acc_id,
                account_code=code,
                account_name=name,
                category=cat,
                normal_side=side,
                debit_total=str(d),
                credit_total=str(c),
                net_balance=str(net),
            )
        )
    return TrialBalanceOut(
        entity_id=entity_id,
        period_ym=period_ym,
        total_debit=str(tot_d),
        total_credit=str(tot_c),
        balanced=(tot_d == tot_c),
        rows=out_rows,
    )
