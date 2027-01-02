from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import AppError
from app.modules.foundation.deps import CurrentUser, get_current_user, require_roles
from app.modules.ledger import service, monthly_bookkeeper, payroll_assets
from app.modules.ledger.models import (
    Account,
    AccountingPeriod,
    ApprovalRequest,
    JournalEntry,
    SubledgerItem,
    SubledgerSettlement,
)
from app.modules.ledger.schemas import (
    AccountCreateRequest,
    AccountOut,
    ApprovalDecisionRequest,
    ApprovalRequestOut,
    JournalEntryCreateRequest,
    JournalEntryOut,
    JournalReverseRequest,
    JournalSubmitApprovalRequest,
    PeriodCloseCheckOut,
    PeriodCloseRequestIn,
    PeriodCreateRequest,
    PeriodOut,
    SubledgerItemCreateRequest,
    SubledgerItemOut,
    SubledgerSettlementOut,
    SubledgerSettleRequest,
    TrialBalanceOut,
)

router = APIRouter(prefix="/api/v1/ledger", tags=["ledger"])

FINANCE_WRITE_ROLES = ("owner", "finance_approver", "finance_clerk")
LEDGER_READ_ROLES = (*FINANCE_WRITE_ROLES, "auditor", "viewer")
APPROVER_ROLES = ("owner", "finance_approver")


@router.get("/status")
def ledger_status(_: CurrentUser = Depends(get_current_user)) -> dict[str, object]:
    return {"module": "ledger", "layer": "L2", "stage": 2, "status": "ready"}


@router.get("/books/balance-sheet")
def get_full_balance_sheet(
    entity_id: int,
    period_ym: str = Query(pattern=r"^\d{4}-\d{2}$"),
    _: CurrentUser = Depends(require_roles(*LEDGER_READ_ROLES)),
    db: Session = Depends(get_db),
) -> dict:
    from app.modules.ledger.books import full_account_balance_sheet
    return full_account_balance_sheet(db, entity_id, period_ym)


@router.get("/books/account-ledger")
def get_account_subsidiary_ledger(
    entity_id: int,
    account_id: int,
    period_ym: str = Query(pattern=r"^\d{4}-\d{2}$"),
    _: CurrentUser = Depends(require_roles(*LEDGER_READ_ROLES)),
    db: Session = Depends(get_db),
) -> dict:
    from app.modules.ledger.books import account_subsidiary_ledger
    return account_subsidiary_ledger(db, entity_id, account_id, period_ym)


@router.get("/books/financial-statements")
def get_financial_statements(
    entity_id: int,
    period_ym: str = Query(pattern=r"^\d{4}-\d{2}$"),
    _: CurrentUser = Depends(require_roles(*LEDGER_READ_ROLES)),
    db: Session = Depends(get_db),
) -> dict:
    from app.modules.ledger.books import financial_statements
    return financial_statements(db, entity_id, period_ym)


@router.get("/books/cash-flow")
def get_cash_flow_statement(
    entity_id: int,
    period_ym: str = Query(pattern=r"^\d{4}-\d{2}$"),
    _: CurrentUser = Depends(require_roles(*LEDGER_READ_ROLES)),
    db: Session = Depends(get_db),
) -> dict:
    from app.modules.ledger.books import cash_flow_statement
    return cash_flow_statement(db, entity_id, period_ym)


@router.get("/books/export-vouchers")
def export_period_vouchers(
    entity_id: int,
    period_ym: str = Query(pattern=r"^\d{4}-\d{2}$"),
    _: CurrentUser = Depends(require_roles(*LEDGER_READ_ROLES)),
    db: Session = Depends(get_db),
):
    from fastapi.responses import Response
    from app.modules.ledger.books import export_vouchers_csv
    content = export_vouchers_csv(db, entity_id, period_ym)
    filename = f"workos-vouchers-{entity_id}-{period_ym}.csv"
    return Response(
        content=content.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/books/close-pnl/preview")
def preview_close_pnl(
    entity_id: int,
    period_ym: str = Query(pattern=r"^\d{4}-\d{2}$"),
    _: CurrentUser = Depends(require_roles(*LEDGER_READ_ROLES)),
    db: Session = Depends(get_db),
) -> dict:
    from app.modules.ledger.books import closing_pnl_preview
    return closing_pnl_preview(db, entity_id, period_ym)


@router.post("/books/close-pnl")
def create_close_pnl_voucher(
    entity_id: int = Query(...),
    period_ym: str = Query(pattern=r"^\d{4}-\d{2}$"),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
    db: Session = Depends(get_db),
) -> dict:
    from datetime import date
    from sqlalchemy import func
    from app.core.errors import AppError
    from app.modules.ledger.books import closing_pnl_preview
    from app.modules.ledger.schemas import JournalEntryCreateRequest, JournalLineIn

    plan = closing_pnl_preview(db, entity_id, period_ym)
    if not plan["can_close"]:
        raise AppError("CLOSE_PNL_BLOCKED", plan["blocker"] or "当前无法生成结转损益凭证", status_code=409)
    reversed_count = int(
        db.scalar(
            select(func.count(JournalEntry.id)).where(
                JournalEntry.entity_id == entity_id,
                JournalEntry.period_ym == period_ym,
                JournalEntry.source_type == "closing_pnl",
                JournalEntry.status == "reversed",
            )
        )
        or 0
    )
    base_idem = f"closing_pnl:{entity_id}:{period_ym}"
    idem_key = f"{base_idem}:v{reversed_count + 1}" if reversed_count > 0 else base_idem
    je = service.create_journal_entry(
        db,
        JournalEntryCreateRequest(
            entity_id=entity_id,
            entry_date=date.fromisoformat(plan["entry_date"]),
            entry_type="auto",
            description=f"{period_ym} 期末结转损益",
            source_type="closing_pnl",
            source_id=f"{entity_id}:{period_ym}",
            idempotency_key=idem_key,
            lines=[
                JournalLineIn(
                    account_id=ln["account_id"],
                    memo=ln["memo"],
                    currency_code="CNY",
                    orig_debit=ln["debit"],
                    orig_credit=ln["credit"],
                    exchange_rate="1.00000000",
                )
                for ln in plan["lines"]
            ],
        ),
        actor,
        auto_post=False,
    )
    return {"journal_id": je.id, "entry_no": je.entry_no, "status": je.status, "net_profit": plan["net_profit"]}


@router.get("/smart-vouchers/preview")
def get_smart_vouchers_preview(
    entity_id: int,
    period_ym: str = Query(pattern=r"^\d{4}-\d{2}$"),
    kind: str = Query(default="all", pattern=r"^(all|sales|purchase|bank)$"),
    _: CurrentUser = Depends(require_roles(*LEDGER_READ_ROLES)),
    db: Session = Depends(get_db),
) -> dict:
    from app.modules.ledger.smart_vouchers import preview_smart_vouchers
    return preview_smart_vouchers(db, entity_id, period_ym, kind)


@router.post("/smart-vouchers/generate")
def run_smart_vouchers_generate(
    entity_id: int = Query(...),
    period_ym: str = Query(pattern=r"^\d{4}-\d{2}$"),
    kind: str = Query(default="all", pattern=r"^(all|sales|purchase|bank)$"),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
    db: Session = Depends(get_db),
) -> dict:
    from app.modules.ledger.smart_vouchers import generate_smart_vouchers
    return generate_smart_vouchers(db, entity_id, period_ym, kind, actor)


@router.get("/books/aging")
def ar_ap_aging(
    entity_id: int | None = None,
    item_type: str = Query(default="ar", pattern=r"^(all|ar|ap|employee_ap|advance_in|advance_out)$"),
    as_of: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*LEDGER_READ_ROLES)),
) -> dict:
    from datetime import date
    from app.modules.ledger.aging import get_ar_ap_aging
    ref_date = date.fromisoformat(as_of) if as_of else None
    return get_ar_ap_aging(db, entity_id=entity_id, item_type=item_type, as_of=ref_date)


@router.get("/books/close-readiness")
def close_readiness(
    entity_id: int = Query(...),
    period_ym: str = Query(pattern=r"^\d{4}-\d{2}$"),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*LEDGER_READ_ROLES)),
) -> dict:
    from app.modules.ledger.close_readiness import get_close_readiness
    return get_close_readiness(db, entity_id=entity_id, period_ym=period_ym)


# ---- Chart of Accounts ----

@router.get("/accounts", response_model=list[AccountOut])
def list_accounts(
    category: str | None = None,
    _: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[AccountOut]:
    stmt = select(Account).order_by(Account.code)
    if category:
        stmt = stmt.where(Account.category == category)
    return [AccountOut.model_validate(a) for a in db.execute(stmt).scalars().all()]


@router.post("/accounts", response_model=AccountOut, status_code=201)
def create_account(
    payload: AccountCreateRequest,
    actor: CurrentUser = Depends(require_roles(*APPROVER_ROLES)),
    db: Session = Depends(get_db),
) -> AccountOut:
    return AccountOut.model_validate(service.create_account(db, payload, actor))


# ---- Accounting Periods & Hard Close ----

@router.get("/periods", response_model=list[PeriodOut])
def list_periods(
    entity_id: int | None = None,
    _: CurrentUser = Depends(require_roles(*LEDGER_READ_ROLES)),
    db: Session = Depends(get_db),
) -> list[PeriodOut]:
    stmt = select(AccountingPeriod).order_by(AccountingPeriod.period_ym.desc(), AccountingPeriod.id.desc())
    if entity_id is not None:
        stmt = stmt.where(AccountingPeriod.entity_id == entity_id)
    return [PeriodOut.model_validate(p) for p in db.execute(stmt).scalars().all()]


@router.post("/periods", response_model=PeriodOut, status_code=201)
def create_period(
    payload: PeriodCreateRequest,
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
    db: Session = Depends(get_db),
) -> PeriodOut:
    return PeriodOut.model_validate(service.create_period(db, payload, actor))


@router.get("/periods/{period_id}/close-check", response_model=PeriodCloseCheckOut)
def get_period_close_check(
    period_id: int,
    _: CurrentUser = Depends(require_roles(*LEDGER_READ_ROLES)),
    db: Session = Depends(get_db),
) -> PeriodCloseCheckOut:
    return service.evaluate_period_close_checks(db, period_id)


@router.post("/periods/{period_id}/request-close", response_model=ApprovalRequestOut, status_code=201)
def request_period_close(
    period_id: int,
    payload: PeriodCloseRequestIn,
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
    db: Session = Depends(get_db),
) -> ApprovalRequestOut:
    req = service.request_period_close(db, period_id, payload.note, actor, auto_approve=payload.auto_approve)
    return service.serialize_approval_requests(db, [req])[0]


# ---- Journal Entries ----

@router.get("/journals", response_model=list[JournalEntryOut])
def list_journals(
    entity_id: int | None = None,
    period_ym: str | None = None,
    status: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    _: CurrentUser = Depends(require_roles(*LEDGER_READ_ROLES)),
    db: Session = Depends(get_db),
) -> list[JournalEntryOut]:
    stmt = select(JournalEntry).order_by(JournalEntry.entry_date.desc(), JournalEntry.id.desc()).limit(limit)
    if entity_id is not None:
        stmt = stmt.where(JournalEntry.entity_id == entity_id)
    if period_ym:
        stmt = stmt.where(JournalEntry.period_ym == period_ym)
    if status:
        stmt = stmt.where(JournalEntry.status == status)
    from .archive_cutover import START, enabled, archived_journals
    use_archive = entity_id in (None, 1) and (not period_ym or period_ym < START) and enabled(db, 1)
    if use_archive:
        stmt = stmt.where((JournalEntry.entity_id != 1) | (JournalEntry.period_ym >= START))
    entries = db.execute(stmt).scalars().all()
    result = service.serialize_journal_entries(db, entries)
    if use_archive and status in (None, "", "posted"):
        result.extend(archived_journals(db, period_ym, limit))
        result.sort(key=lambda r: (r.entry_date, abs(r.id)), reverse=True)
    return result[:limit]

@router.get("/journals/{entry_id}", response_model=JournalEntryOut)
def get_journal_entry(
    entry_id: int,
    entity_id: int | None = None,
    _: CurrentUser = Depends(require_roles(*LEDGER_READ_ROLES)),
    db: Session = Depends(get_db),
) -> JournalEntryOut:
    if entry_id < 0:
        from .archive_cutover import enabled, archived_journals
        if entity_id in (None, 1) and enabled(db, 1):
            rows = archived_journals(db, voucher_id=-entry_id)
            if rows:
                return rows[0]
        raise AppError("JOURNAL_NOT_FOUND", "归档凭证不存在", status_code=404)
    entry = db.get(JournalEntry, entry_id)
    if entry is None or (entity_id is not None and entry.entity_id != entity_id):
        raise AppError("JOURNAL_NOT_FOUND", "凭证不存在", status_code=404)
    return service.serialize_journal_entries(db, [entry])[0]


@router.post("/journals", response_model=JournalEntryOut, status_code=201)
def create_journal_entry(
    payload: JournalEntryCreateRequest,
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
    db: Session = Depends(get_db),
) -> JournalEntryOut:
    if payload.source_type == "input_expense" or (payload.idempotency_key or "").startswith("input_expense:"):
        raise AppError("RESERVED_SOURCE", "请通过发票制单入口生成凭证", status_code=409)
    entry = service.create_journal_entry(db, payload, actor, auto_post=False)
    return service.serialize_journal_entries(db, [entry])[0]


@router.delete("/journals/{entry_id}")
def delete_draft_journal_entry(
    entry_id: int,
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    service.delete_draft_journal_entry(db, entry_id, actor)
    return {"status": "deleted"}


@router.post("/journals/{entry_id}/submit-approval", response_model=ApprovalRequestOut, status_code=201)
def submit_journal_approval(
    entry_id: int,
    payload: JournalSubmitApprovalRequest,
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
    db: Session = Depends(get_db),
) -> ApprovalRequestOut:
    req = service.submit_journal_for_approval(db, entry_id, payload.note, actor)
    return service.serialize_approval_requests(db, [req])[0]


@router.post("/journals/{entry_id}/post", response_model=JournalEntryOut)
def post_journal_entry(
    entry_id: int,
    actor: CurrentUser = Depends(require_roles(*APPROVER_ROLES)),
    db: Session = Depends(get_db),
) -> JournalEntryOut:
    entry = service.post_journal_entry_direct(db, entry_id, actor)
    return service.serialize_journal_entries(db, [entry])[0]


@router.post("/journals/{entry_id}/reverse", response_model=JournalEntryOut, status_code=201)
def reverse_journal_entry(
    entry_id: int,
    payload: JournalReverseRequest,
    actor: CurrentUser = Depends(require_roles(*APPROVER_ROLES)),
    db: Session = Depends(get_db),
) -> JournalEntryOut:
    rev = service.reverse_journal_entry(
        db,
        entry_id=entry_id,
        reversal_date=payload.reversal_date,
        reason=payload.reason,
        actor=actor,
    )
    return service.serialize_journal_entries(db, [rev])[0]


# ---- Subledger AR / AP & FX Settlements ----

@router.get("/subledger-items", response_model=list[SubledgerItemOut])
def list_subledger_items(
    entity_id: int | None = None,
    item_type: str | None = None,
    status: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    _: CurrentUser = Depends(require_roles(*LEDGER_READ_ROLES)),
    db: Session = Depends(get_db),
) -> list[SubledgerItemOut]:
    stmt = select(SubledgerItem).order_by(SubledgerItem.doc_date.desc(), SubledgerItem.id.desc()).limit(limit)
    if entity_id is not None:
        stmt = stmt.where(SubledgerItem.entity_id == entity_id)
    if item_type:
        stmt = stmt.where(SubledgerItem.item_type == item_type)
    if status:
        stmt = stmt.where(SubledgerItem.status == status)
    items = db.execute(stmt).scalars().all()
    return service.serialize_subledger_items(db, items)


@router.post("/subledger-items", response_model=SubledgerItemOut, status_code=201)
def create_subledger_item(
    payload: SubledgerItemCreateRequest,
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
    db: Session = Depends(get_db),
) -> SubledgerItemOut:
    if payload.source_type == "input_expense" or (payload.idempotency_key or "").startswith("invoice-ap:"):
        from app.core.errors import AppError
        raise AppError("RESERVED_SOURCE", "发票应付由凭证审批生成", status_code=409)
    item = service.create_subledger_item(db, payload, actor)
    return service.serialize_subledger_items(db, [item])[0]


@router.post("/subledger-items/{item_id}/settle", response_model=SubledgerSettlementOut, status_code=201)
def settle_subledger_item(
    item_id: int,
    payload: SubledgerSettleRequest,
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
    db: Session = Depends(get_db),
) -> SubledgerSettlementOut:
    stl = service.settle_subledger_item(db, item_id=item_id, payload=payload, actor=actor)
    return SubledgerSettlementOut(**service.serialize_settlements(db, [stl])[0])


@router.get("/settlements", response_model=list[SubledgerSettlementOut])
def list_settlements(
    entity_id: int | None = None,
    subledger_item_id: int | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    _: CurrentUser = Depends(require_roles(*LEDGER_READ_ROLES)),
    db: Session = Depends(get_db),
) -> list[SubledgerSettlementOut]:
    stmt = select(SubledgerSettlement).order_by(SubledgerSettlement.id.desc()).limit(limit)
    if entity_id is not None:
        stmt = stmt.where(SubledgerSettlement.entity_id == entity_id)
    if subledger_item_id is not None:
        stmt = stmt.where(SubledgerSettlement.subledger_item_id == subledger_item_id)
    rows = db.execute(stmt).scalars().all()
    return [SubledgerSettlementOut(**d) for d in service.serialize_settlements(db, rows)]


# ---- Dual-Person Approval Queue ----

@router.get("/approvals", response_model=list[ApprovalRequestOut])
def list_approvals(
    status: str | None = None,
    entity_id: int | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    _: CurrentUser = Depends(require_roles(*LEDGER_READ_ROLES)),
    db: Session = Depends(get_db),
) -> list[ApprovalRequestOut]:
    stmt = select(ApprovalRequest).order_by(ApprovalRequest.id.desc()).limit(limit)
    if status:
        stmt = stmt.where(ApprovalRequest.status == status)
    if entity_id is not None:
        stmt = stmt.where(ApprovalRequest.entity_id == entity_id)
    reqs = db.execute(stmt).scalars().all()
    return service.serialize_approval_requests(db, reqs)


@router.post("/approvals/{request_id}/approve", response_model=ApprovalRequestOut)
def approve_request(
    request_id: int,
    payload: ApprovalDecisionRequest,
    actor: CurrentUser = Depends(require_roles(*APPROVER_ROLES)),
    db: Session = Depends(get_db),
) -> ApprovalRequestOut:
    req = service.approve_request(db, request_id, payload.note, actor)
    return service.serialize_approval_requests(db, [req])[0]


@router.post("/approvals/{request_id}/reject", response_model=ApprovalRequestOut)
def reject_request(
    request_id: int,
    payload: ApprovalDecisionRequest,
    actor: CurrentUser = Depends(require_roles(*APPROVER_ROLES)),
    db: Session = Depends(get_db),
) -> ApprovalRequestOut:
    req = service.reject_request(db, request_id, payload.note, actor)
    return service.serialize_approval_requests(db, [req])[0]


@router.post("/approvals/{request_id}/cancel", response_model=ApprovalRequestOut)
def cancel_request(
    request_id: int,
    payload: ApprovalDecisionRequest,
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
    db: Session = Depends(get_db),
) -> ApprovalRequestOut:
    req = service.cancel_request(db, request_id, payload.note, actor)
    return service.serialize_approval_requests(db, [req])[0]


# ---- Trial Balance ----

@router.get("/trial-balance", response_model=TrialBalanceOut)
def get_trial_balance(
    entity_id: int,
    period_ym: str | None = None,
    _: CurrentUser = Depends(require_roles(*LEDGER_READ_ROLES)),
    db: Session = Depends(get_db),
) -> TrialBalanceOut:
    return service.compute_trial_balance(db, entity_id=entity_id, period_ym=period_ym)


# ---- Rule-Based Monthly Auto-Bookkeeping ----

class MonthlyBookkeepApplyIn(BaseModel):
    preview_version: str = Field(pattern="^[a-f0-9]{64}$")
    confirmed_issues: list[str] = Field(default_factory=list, max_length=100)
    entity_id: int = 1
    period_ym: str = Field(min_length=7, max_length=7)
    rebuild_drafts: bool = False
    vat_pending_mode: str = Field(default="deduct", pattern="^(deduct|defer)$")


@router.get("/monthly-bookkeep/todo-summary")
def monthly_bookkeep_todo_summary_route(
    entity_id: int = Query(default=1),
    _: CurrentUser = Depends(require_roles(*LEDGER_READ_ROLES)),
    db: Session = Depends(get_db),
) -> dict:
    return monthly_bookkeeper.get_todo_summary(db, entity_id=entity_id)


@router.get("/monthly-bookkeep/preview")
def preview_monthly_bookkeep_route(
    entity_id: int = Query(default=1),
    period_ym: str = Query(...),
    vat_pending_mode: str = Query(default="deduct", pattern="^(deduct|defer)$"),
    _: CurrentUser = Depends(require_roles(*LEDGER_READ_ROLES)),
    db: Session = Depends(get_db),
) -> dict:
    preview = monthly_bookkeeper.preview_monthly_bookkeep(
        db,
        entity_id=entity_id,
        period_ym=period_ym,
        vat_pending_mode=vat_pending_mode,
    )
    preview["version"] = monthly_bookkeeper.review_version(preview)
    comparison = monthly_bookkeeper.compare_with_lemon_period(db, entity_id=entity_id, period_ym=period_ym)
    return {"preview": preview, "comparison": comparison}


@router.get("/payroll-overview")
def payroll_overview_route(
    entity_id: int = Query(default=1),
    _: CurrentUser = Depends(require_roles(*LEDGER_READ_ROLES)),
    db: Session = Depends(get_db),
) -> dict:
    return payroll_assets.get_payroll_overview(db, entity_id=entity_id)


@router.get("/fixed-assets-overview")
def fixed_assets_overview_route(
    entity_id: int = Query(default=1),
    _: CurrentUser = Depends(require_roles(*LEDGER_READ_ROLES)),
    db: Session = Depends(get_db),
) -> dict:
    return payroll_assets.get_fixed_assets_overview(db, entity_id=entity_id)


@router.post("/monthly-bookkeep/apply")
def apply_monthly_bookkeep_route(
    payload: MonthlyBookkeepApplyIn,
    actor: CurrentUser = Depends(require_roles(*APPROVER_ROLES)),
    db: Session = Depends(get_db),
) -> dict:
    return monthly_bookkeeper.apply_monthly_bookkeep(
        db,
        entity_id=payload.entity_id,
        period_ym=payload.period_ym,
        actor_user_id=actor.id,
        actor_username=actor.username,
        ip_address=actor.ip_address,
        rebuild_drafts=payload.rebuild_drafts,
        preview_version=payload.preview_version,
        confirmed_issues=payload.confirmed_issues,
        vat_pending_mode=payload.vat_pending_mode,
    )
