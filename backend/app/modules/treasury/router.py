from __future__ import annotations

from decimal import Decimal
from typing import Literal
from .account_choices import choices, save_choices, ACTION as ACCOUNT_CHOICE_ACTION

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from pydantic import BaseModel
from sqlalchemy import String, and_, cast, func, or_, select, text
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import AppError
from app.modules.foundation.deps import CurrentUser, get_current_user, require_roles
from app.modules.ledger import service as ledger_service
from app.modules.ledger.schemas import ApprovalRequestOut
from app.modules.treasury import service, invoice_import as invoice_import_service, invoice_preview
from app.modules.evidence.router import get_storage
from app.modules.evidence.invoice_projection import DISPLAY_KEY, invoice_display_fields
from app.modules.evidence.models import ImportStagedRow
from app.core.storage import StorageBackend
from app.modules.foundation.models import Entity
from app.modules.treasury.models import (
    BankAccount,
    BankStatement,
    BankTransaction,
    Invoice,
    InvoiceLine,
    OperatingExpense,
    PersonalAdvance,
    TaxReconciliationPeriod,
    TaxUnbilledCohort,
)
from app.modules.treasury.schemas import (
    BankAccountCreateRequest,
    BankAccountOut,
    BankStatementCreateRequest,
    BankStatementOut,
    BankTransactionOut,
    BankTxClaimRequest,
    BankTxDimensionsUpdateRequest,
    BankTxReclassifyRequest,
    BankTxSummaryOut,
    ExpenseAllocateRequest,
    ExpenseAllocationOut,
    ExpenseRecallRequest,
    ImportSyncResultOut,
    InvoiceCreateRequest,
    InvoiceOut,
    InvoiceSubledgerLinkRequest,
    InvoiceTaxCertChangeRequest,
    OperatingExpenseCreateRequest,
    OperatingExpenseOut,
    PersonalAdvanceCreateRequest,
    PersonalAdvanceOut,
    TaxReconConfirmRequest,
    TaxReconCreateRequest,
    TaxReconPeriodOut,
    TaxUnbilledCohortOut,
)

router = APIRouter(prefix="/api/v1/treasury", tags=["treasury"])

FINANCE_WRITE_ROLES = ("owner", "finance_approver", "finance_clerk")
FINANCE_READ_ROLES = (*FINANCE_WRITE_ROLES, "auditor", "viewer")


@router.get("/status")
def treasury_status(_: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> dict[str, object]:
    from app.modules.ledger.archive_cutover import archived_condition
    return {
        "module": "treasury",
        "layer": "L3",
        "stage": 3,
        "status": "active",
        "summary": "银行账户与六列流水、进销项发票隔离、经营费用分摊、个人垫付见票报销与电商税务未开票池 FIFO",
        "counts": {
            "bank_accounts": db.execute(select(func.count(BankAccount.id))).scalar_one(),
            "bank_transactions": db.execute(select(func.count(BankTransaction.id))).scalar_one(),
            "unclaimed_bank_transactions": db.execute(
                select(func.count(BankTransaction.id)).where(~archived_condition(BankTransaction), BankTransaction.claim_status == "unclaimed", BankTransaction.journal_entry_id.is_(None))
            ).scalar_one(),
            "input_invoices": db.execute(select(func.count(Invoice.id)).where(Invoice.direction == "input")).scalar_one(),
            "output_invoices": db.execute(select(func.count(Invoice.id)).where(Invoice.direction == "output")).scalar_one(),
            "operating_expenses": db.execute(select(func.count(OperatingExpense.id))).scalar_one(),
            "personal_advances": db.execute(select(func.count(PersonalAdvance.id))).scalar_one(),
            "tax_reconciliations": db.execute(select(func.count(TaxReconciliationPeriod.id))).scalar_one(),
        },
    }


@router.post("/sync-from-imports", response_model=ImportSyncResultOut)
def sync_from_imports(
    entity_id: int | None = None,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
) -> ImportSyncResultOut:
    return service.sync_from_posted_imports(db, entity_id=entity_id, actor=actor)


# ---------------------------------------------------------------------------
# Bank Accounts, Statements & Transactions
# ---------------------------------------------------------------------------

@router.get("/bank-accounts", response_model=list[BankAccountOut])
def list_bank_accounts(
    entity_id: int | None = None,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*FINANCE_READ_ROLES)),
) -> list[BankAccountOut]:
    stmt = select(BankAccount).order_by(BankAccount.entity_id, BankAccount.account_code)
    if entity_id is not None:
        stmt = stmt.where(BankAccount.entity_id == entity_id)
    return service.serialize_bank_accounts(db, list(db.execute(stmt).scalars().all()))


@router.post("/bank-accounts", response_model=BankAccountOut)
def create_bank_account(
    payload: BankAccountCreateRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
) -> BankAccountOut:
    ba = service.create_bank_account(db, payload, actor)
    return service.serialize_bank_accounts(db, [ba])[0]


@router.get("/bank-statements", response_model=list[BankStatementOut])
def list_bank_statements(
    entity_id: int | None = None,
    bank_account_id: int | None = None,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*FINANCE_READ_ROLES)),
) -> list[BankStatementOut]:
    stmt = select(BankStatement).order_by(BankStatement.period_ym.desc(), BankStatement.id.desc())
    if entity_id is not None:
        stmt = stmt.where(BankStatement.entity_id == entity_id)
    if bank_account_id is not None:
        stmt = stmt.where(BankStatement.bank_account_id == bank_account_id)
    return service.serialize_bank_statements(db, list(db.execute(stmt).scalars().all()))


@router.post("/bank-statements", response_model=BankStatementOut)
def create_bank_statement(
    payload: BankStatementCreateRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
) -> BankStatementOut:
    st = service.create_bank_statement(db, payload, actor)
    return service.serialize_bank_statements(db, [st])[0]


@router.get("/bank-transactions", response_model=list[BankTransactionOut])
def list_bank_transactions(
    entity_id: int | None = None,
    bank_account_id: int | None = None,
    period_ym: str | None = None,
    claim_status: str | None = None,
    direction: str | None = None,
    keyword: str | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
    _: CurrentUser = Depends(require_roles(*FINANCE_READ_ROLES)),
) -> list[BankTransactionOut]:
    conditions = service.bank_tx_conditions(
        entity_id=entity_id,
        bank_account_id=bank_account_id,
        period_ym=period_ym,
        claim_status=claim_status,
        direction=direction,
        keyword=keyword,
    )
    stmt = (
        select(BankTransaction)
        .where(*conditions)
        .order_by(BankTransaction.tx_date.desc(), BankTransaction.id.desc())
        .offset(offset)
        .limit(limit)
    )
    result = service.serialize_bank_transactions(db, list(db.execute(stmt).scalars().all()), storage)
    selected = choices(db, "bank", [t.id for t in result])
    from app.modules.ledger.models import Account, JournalLine
    booked = {}
    entry_ids = {t.journal_entry_id for t in result if t.journal_entry_id}
    if entry_ids:
        for jid,code,name in db.execute(select(JournalLine.entry_id,Account.code,Account.name)
                .join(Account,Account.id == JournalLine.account_id).where(JournalLine.entry_id.in_(entry_ids))):
            if not code.startswith("1002"):
                booked.setdefault(jid,{})[code] = name
    # A grouped journal can settle unrelated transactions. Keep only verified
    # counterpart codes for this bank row, never the other rows' accounts.
    linked_codes = {}
    if entry_ids:
        from app.modules.foundation.models import AuditLog
        keys = [str(t.id) for t in result if t.journal_entry_id]
        for key, data in db.execute(select(AuditLog.resource_id, AuditLog.after_snapshot)
                .where(AuditLog.resource_type == "bank", AuditLog.action == "treasury.lemon_bank_link",
                       AuditLog.resource_id.in_(keys)).order_by(AuditLog.id)):
            codes = (data.get("subjects") or data.get("subject") or "").split(" / ")
            if all(codes):
                linked_codes[(int(key), data.get("journal_entry_id"))] = codes
    for t in result:
        t.accounting_account_id = selected.get(t.id)
        subjects = booked.get(t.journal_entry_id, {})
        codes = linked_codes.get((t.id, t.journal_entry_id))
        t.booked_subjects = ({c: subjects[c] for c in codes}
                             if codes and all(c in subjects for c in codes) else subjects)
    return result


@router.get("/bank-transactions/summary", response_model=BankTxSummaryOut)
def summarize_bank_transactions(
    entity_id: int | None = None,
    bank_account_id: int | None = None,
    period_ym: str | None = None,
    claim_status: str | None = None,
    direction: str | None = None,
    keyword: str | None = None,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*FINANCE_READ_ROLES)),
) -> BankTxSummaryOut:
    return service.summarize_bank_transactions(
        db,
        entity_id=entity_id,
        bank_account_id=bank_account_id,
        period_ym=period_ym,
        claim_status=claim_status,
        direction=direction,
        keyword=keyword,
    )


@router.patch("/bank-transactions/{tx_id}/dimensions", response_model=BankTransactionOut)
def update_bank_tx_dimensions(
    tx_id: int,
    payload: BankTxDimensionsUpdateRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
    storage: StorageBackend = Depends(get_storage),
) -> BankTransactionOut:
    tx = service.update_bank_tx_dimensions(db, tx_id, payload, actor)
    return service.serialize_bank_transactions(db, [tx], storage)[0]


@router.post("/bank-transactions/{tx_id}/claim")
def claim_bank_transaction(
    tx_id: int,
    payload: BankTxClaimRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
) -> dict[str, object]:
    return service.claim_bank_transaction(db, tx_id, payload, actor)


@router.post("/bank-transactions/{tx_id}/reclassify")
def reclassify_bank_transaction(
    tx_id: int,
    payload: BankTxReclassifyRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
) -> dict[str, object]:
    return service.reclassify_bank_transaction(db, tx_id, payload, actor)


@router.get("/postable-accounts")
def list_postable_accounts(
    category: str | None = None,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
) -> list[dict[str, object]]:
    """Active leaf-level accounts only, so the UI can never offer a non-postable account."""
    return service.list_postable_accounts(db, category=category)


# ---------------------------------------------------------------------------
# Input & Output Invoices (Strict Direction Isolation Endpoints)
# ---------------------------------------------------------------------------

@router.post("/invoice-import/archived/{file_id}")
def preview_archived_invoice(
    file_id: int,
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
):
    return invoice_import_service.preview_archived(db, storage, file_id, actor)


@router.post("/invoice-import/{direction}/preview")
async def invoice_import_preview(
    direction: Literal["input","output"],
    file: UploadFile = File(...),
    entity_id: int = Form(...),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
):
    data=await file.read(invoice_import_service.MAX_BYTES+1)
    return invoice_import_service.preview_upload(db,storage,data,file.filename or "",file.content_type or "",entity_id,direction,actor)


@router.get("/invoice-import/{direction}/batches")
def invoice_import_batches(direction: Literal["input","output"], db: Session = Depends(get_db),
                           _: CurrentUser = Depends(require_roles(*FINANCE_READ_ROLES))):
    return invoice_import_service.list_batches(db,direction)


@router.get("/invoice-import/batch/{batch_id}")
def invoice_import_batch(batch_id: int, db: Session = Depends(get_db),
                         _: CurrentUser = Depends(require_roles(*FINANCE_READ_ROLES))):
    return invoice_import_service.read_preview(db,batch_id)


@router.post("/invoice-import/{batch_id}/confirm")
def invoice_import_confirm(
    batch_id: int,
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
):
    return invoice_import_service.confirm(db,storage,batch_id,actor)


def _snapshot_linked_journal_ids(db: Session, candidates: list[Invoice]) -> set[int]:
    """Resolve invoices without direct journal_entry_id that map to a posted lemon_backfill journal entry."""
    if not candidates:
        return set()
    import re as _re
    from app.modules.ledger.historical_subject_snapshot import matching_invoice_rows, read_subject_snapshot
    from app.modules.ledger.models import JournalEntry

    matched_by_inv: dict[int, tuple[Invoice, dict]] = {}
    ref_entities: set[int] = set()
    ref_periods: set[str] = set()
    for owner_id in {int(i.entity_id) for i in candidates}:
        owner = db.get(Entity, owner_id)
        if not owner:
            continue
        try:
            snapshot = read_subject_snapshot(owner_id, owner.name, db=db)
        except (ValueError, OSError):
            continue
        if not snapshot:
            continue
        group = [i for i in candidates if int(i.entity_id) == owner_id]
        by_id = {i.id: i for i in group}
        for iid, row in matching_invoice_rows(snapshot, group).items():
            inv = by_id.get(iid)
            if not inv:
                continue
            has_ref = False
            for ref in row.get("voucher_context") or []:
                if ref.get("period") and ref.get("number"):
                    ref_entities.add(owner_id)
                    ref_periods.add(str(ref["period"]))
                    has_ref = True
            gm = row.get("group_match")
            if gm and gm.get("voucher_no") and inv.period_ym:
                ref_entities.add(owner_id)
                ref_periods.add(str(inv.period_ym))
                has_ref = True
            if has_ref:
                matched_by_inv[iid] = (inv, row)
    if not matched_by_inv or not ref_entities or not ref_periods:
        return set()
    lookup: set[tuple[int, str, str]] = set()
    for jeid, jpy, jdesc in db.execute(
        select(JournalEntry.entity_id, JournalEntry.period_ym, JournalEntry.description).where(
            JournalEntry.entity_id.in_(list(ref_entities)),
            JournalEntry.period_ym.in_(list(ref_periods)),
            JournalEntry.status == "posted",
            JournalEntry.source_type.like("lemon_backfill:%"),
        )
    ).all():
        m = _re.search(r"\]\s*([^\s]+)", str(jdesc or ""))
        if m:
            lookup.add((int(jeid), str(jpy), m.group(1).strip()))
    if not lookup:
        return set()
    linked: set[int] = set()
    for iid, (inv, row) in matched_by_inv.items():
        if any(
            (int(inv.entity_id), str(ref.get("period") or ""), str(ref.get("number") or "")) in lookup
            for ref in (row.get("voucher_context") or [])
        ):
            linked.add(iid)
            continue
        gm = row.get("group_match")
        if gm and inv.period_ym and (int(inv.entity_id), str(inv.period_ym), str(gm.get("voucher_no") or "")) in lookup:
            linked.add(iid)
    return linked


def _business_line_invoice_match(alloc_table, business_line_id: int):
    """Match invoices belonging to a business line via active allocation, red-invoice blue inheritance, or unmigrated legacy tag."""
    alloc_on_line = select(alloc_table.c.invoice_id).where(
        alloc_table.c.active.is_(True),
        alloc_table.c.business_line_id == business_line_id,
    )
    any_active_alloc = (
        select(alloc_table.c.id)
        .where(alloc_table.c.invoice_id == Invoice.id, alloc_table.c.active.is_(True))
        .exists()
    )
    return or_(
        Invoice.id.in_(alloc_on_line),
        and_(Invoice.is_red.is_(True), Invoice.original_invoice_id.in_(alloc_on_line)),
        and_(~any_active_alloc, Invoice.business_line_id == business_line_id),
    )


def _private_exhibition_invoice_exclusion(alloc_table, user_id: int):
    from app.modules.business_bridge.models import classify as classify_table
    from app.modules.projects.models import ExhibitionCostTarget

    return ~select(classify_table.c.id).select_from(classify_table).join(
        alloc_table, alloc_table.c.id == classify_table.c.allocation_id
    ).join(
        ExhibitionCostTarget, ExhibitionCostTarget.target_id == classify_table.c.target_id
    ).where(
        alloc_table.c.invoice_id == Invoice.id,
        alloc_table.c.active.is_(True),
        classify_table.c.active.is_(True),
        ExhibitionCostTarget.kind == "personal",
        ExhibitionCostTarget.person_user_id != user_id,
    ).exists()


def _authorize_scoped_invoice_read(
    db: Session,
    actor: CurrentUser,
    *,
    entity_id: int | None = None,
    business_line_id: int | None = None,
    allow_any_scoped_line: bool = False,
) -> tuple[bool, list]:
    """Allow FINANCE_READ_ROLES unconditionally, or ops_clerk within their scoped business_line DataScope memberships."""
    if set(actor.roles) & set(FINANCE_READ_ROLES):
        return True, []
    if "ops_clerk" not in actor.roles or (business_line_id is None and not allow_any_scoped_line):
        raise AppError("FORBIDDEN", "当前账号无权读取发票台账", status_code=403)
    from app.modules.business_bridge.models import alloc as alloc_table, scope as scope_table

    q = select(scope_table.c.entity_id, scope_table.c.business_line_id).where(
        scope_table.c.user_id == actor.id,
    )
    if business_line_id is not None:
        q = q.where(scope_table.c.business_line_id == business_line_id)
    if entity_id is not None:
        q = q.where(scope_table.c.entity_id == entity_id)
    pairs = [(int(eid), int(lid)) for eid, lid in db.execute(q).all()]
    if not pairs:
        raise AppError("FORBIDDEN", "无该经营主体和业务线发票查看权限", status_code=403)
    pair_conds = [
        and_(Invoice.entity_id == eid, _business_line_invoice_match(alloc_table, lid))
        for eid, lid in pairs
    ]
    return False, [or_(*pair_conds), _private_exhibition_invoice_exclusion(alloc_table, actor.id)]


@router.get("/invoice-register/{direction}")
def invoice_register(
    direction: Literal["input", "output"],
    entity_id: int | None = None,
    business_line_id: int | None = None,
    year: int | None = Query(default=None, ge=1900, le=9999),
    month: int | None = Query(default=None, ge=1, le=12),
    is_red: bool | None = None,
    assignment: Literal["all", "unassigned", "recorded"] = "all",
    subject_state: Literal["指定","待确认","自动","关联凭证"] | None = None,
    search: str = Query(default="", max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
    actor: CurrentUser = Depends(get_current_user),
) -> dict[str, object]:
    is_finance_reader, scoped_extra_filters = _authorize_scoped_invoice_read(
        db, actor, entity_id=entity_id, business_line_id=business_line_id
    )
    # A populated legacy dimension is NOT equivalent to a confirmed allocation.
    filters = [Invoice.direction == direction, *scoped_extra_filters]
    if entity_id is not None:
        filters.append(Invoice.entity_id == entity_id)
    if is_red is not None:
        filters.append(Invoice.is_red.is_(is_red))
    if year is not None and month is not None:
        filters.append(Invoice.period_ym == f"{year}-{month:02d}")
    elif year is not None:
        filters.append(Invoice.period_ym.like(f"{year}-%"))
    elif month is not None:
        filters.append(Invoice.period_ym.like(f"%-{month:02d}"))
    if search.strip():
        term = search.strip()
        from app.modules.ledger.historical_subject_snapshot import read_subject_snapshot, matching_invoice_rows
        from app.modules.ledger.monthly_bookkeeper import has_invoice_account_column
        from .invoice_subject_search import account_matches, snapshot_account_matches
        candidates = db.scalars(select(Invoice).where(*filters)).all()
        account_ids, snapshot_ids = [], []
        account_map, _ = service._get_account_maps(db)
        chosen = choices(db, "invoice", [i.id for i in candidates])
        if has_invoice_account_column(db) and candidates:
            explicit = dict(db.execute(text("SELECT id, accounting_account_id FROM invoices WHERE id=ANY(:ids) AND accounting_account_id IS NOT NULL"), {"ids": [i.id for i in candidates]}).all())
            explicit.update(chosen)
            chosen = explicit
        by_id = {i.id: i for i in candidates}
        for iid, aid in chosen.items():
            pair = account_map.get(aid)
            if pair and not by_id[iid].journal_entry_id and account_matches(term, *pair):
                account_ids.append(iid)
        from app.modules.ledger.models import JournalLine
        journal_ids = {i.journal_entry_id for i in candidates if i.journal_entry_id}
        if journal_ids:
            booked_accounts = {}
            for entry_id, account_id in db.execute(select(JournalLine.entry_id, JournalLine.account_id).where(
                    JournalLine.entry_id.in_(journal_ids))):
                pair = account_map.get(account_id)
                if pair and account_matches(term, *pair, exclude_auxiliary=True):
                    booked_accounts[entry_id] = True
            account_ids.extend(i.id for i in candidates if i.journal_entry_id in booked_accounts)
        for owner_id in {i.entity_id for i in candidates}:
            owner = db.get(Entity, owner_id)
            try:
                snapshot = read_subject_snapshot(owner_id, owner.name, db=db) if owner else None
                matched = matching_invoice_rows(snapshot, (i for i in candidates if i.entity_id == owner_id)) if snapshot else {}
                snapshot_ids.extend(iid for iid, row in matched.items()
                                    if not by_id[iid].journal_entry_id and not account_map.get(chosen.get(iid))
                                    and snapshot_account_matches(term, row))
            except (ValueError, OSError):
                pass
        escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pat = f"%{escaped}%"
        line_match = select(InvoiceLine.invoice_id).where(
            InvoiceLine.item_name.ilike(pat, escape="\\")
        )
        filters.append(
            or_(
                Invoice.invoice_no.ilike(pat, escape="\\"),
                Invoice.invoice_code.ilike(pat, escape="\\"),
                Invoice.original_invoice_no.ilike(pat, escape="\\"),
                Invoice.invoice_type.ilike(pat, escape="\\"),
                Invoice.counterparty_name.ilike(pat, escape="\\"),
                Invoice.period_ym.ilike(pat, escape="\\"),
                Invoice.remark.ilike(pat, escape="\\"),
                Invoice.tax_status.ilike(pat, escape="\\"),
                cast(Invoice.issue_date, String).ilike(pat, escape="\\"),
                cast(Invoice.total_amount, String).ilike(pat, escape="\\"),
                cast(Invoice.tax_amount, String).ilike(pat, escape="\\"),
                Invoice.id.in_(line_match),
                Invoice.id.in_(account_ids + snapshot_ids),
            )
        )
    from app.modules.business_bridge.models import alloc
    from app.modules.business_bridge.router import finance_view, red_blocked, register_cache
    from app.modules.business_bridge.rules import state
    from app.modules.ledger.models import JournalEntry, JournalLine
    from app.modules.ledger.monthly_bookkeeper import has_invoice_account_column, suggest_invoice_account
    if subject_state == "关联凭证":
        unlinked_candidates = db.scalars(select(Invoice).where(
            *filters, Invoice.journal_entry_id.is_(None))).all()
        snap_linked_ids = _snapshot_linked_journal_ids(db, list(unlinked_candidates))
        if snap_linked_ids:
            filters.append(or_(Invoice.journal_entry_id.is_not(None), Invoice.id.in_(snap_linked_ids)))
        else:
            filters.append(Invoice.journal_entry_id.is_not(None))
    elif subject_state:
        raw_candidates = list(db.scalars(select(Invoice).where(
            *filters, Invoice.journal_entry_id.is_(None), Invoice.tax_status != "void")).all())
        snap_linked_ids = _snapshot_linked_journal_ids(db, raw_candidates)
        candidates = [i for i in raw_candidates if i.id not in snap_linked_ids]
        ids = [i.id for i in candidates]
        from app.modules.ledger.historical_subject_snapshot import read_subject_snapshot, matching_invoice_rows
        historical_auto = set()
        for owner_id in {i.entity_id for i in candidates}:
            owner = db.get(Entity, owner_id)
            try:
                snapshot = read_subject_snapshot(owner_id, owner.name, db=db) if owner else None
                matched_rows = matching_invoice_rows(snapshot, (i for i in candidates if i.entity_id == owner_id)) if snapshot else {}
                historical_auto.update(iid for iid,r in matched_rows.items() if r.get('subjects') or
                    (r.get('group_match') and '推断' not in r['group_match'].get('status', '')))
            except (ValueError, OSError):
                pass
        manual = {}
        if has_invoice_account_column(db):
            manual.update(db.execute(text("SELECT id,accounting_account_id FROM invoices WHERE id=ANY(:ids) AND accounting_account_id IS NOT NULL"),{"ids":ids}).all())
        manual.update(choices(db, "invoice", ids))
        names = {}
        if subject_state != "指定":
            for iid, name in db.execute(select(InvoiceLine.invoice_id,InvoiceLine.item_name).where(
                    InvoiceLine.invoice_id.in_(ids)).order_by(InvoiceLine.line_no)):
                if name:
                    names.setdefault(iid,[]).append(name)
        matched = [i.id for i in candidates if ("指定" if manual.get(i.id) else
            "自动" if i.id in historical_auto or suggest_invoice_account(direction,names.get(i.id,[]),i.invoice_type or "").get("matched_rule") else "待确认") == subject_state]
        filters.append(Invoice.id.in_(matched))
    active = select(alloc.c.id).where(alloc.c.invoice_id==Invoice.id,alloc.c.active.is_(True)).exists()
    if business_line_id is not None and is_finance_reader:
        line_match = _business_line_invoice_match(alloc, business_line_id)
        alloc_on_line = select(alloc.c.invoice_id).where(
            alloc.c.active.is_(True),
            alloc.c.business_line_id == business_line_id,
        )
        truly_unassigned = and_(~active, Invoice.business_line_id.is_(None))
        line_total = int(
            db.scalar(select(func.count(func.distinct(Invoice.id))).select_from(Invoice).where(*filters, line_match))
            or 0
        )
        recorded_line_total = int(
            db.scalar(
                select(func.count(func.distinct(Invoice.id)))
                .select_from(Invoice)
                .where(*filters, Invoice.id.in_(alloc_on_line))
            )
            or 0
        )
        unassigned = int(
            db.scalar(
                select(func.count(func.distinct(Invoice.id))).select_from(Invoice).where(*filters, truly_unassigned)
            )
            or 0
        )
        scope_total = line_total + unassigned
        if assignment == "unassigned":
            total = unassigned
            filters.append(truly_unassigned)
        elif assignment == "recorded":
            total = recorded_line_total
            filters.append(Invoice.id.in_(alloc_on_line))
        else:
            total = line_total
            filters.append(line_match)
    else:
        scope_total, allocated_total = db.execute(
            select(
                func.count(func.distinct(Invoice.id)),
                func.count(func.distinct(alloc.c.invoice_id)),
            )
            .select_from(Invoice)
            .outerjoin(alloc, and_(alloc.c.invoice_id == Invoice.id, alloc.c.active.is_(True)))
            .where(*filters)
        ).one()
        scope_total = int(scope_total or 0)
        unassigned = scope_total - int(allocated_total or 0)
        total = unassigned if assignment == "unassigned" else scope_total - unassigned if assignment == "recorded" else scope_total
        if assignment == "unassigned":
            filters.append(~active)
        elif assignment == "recorded":
            filters.append(active)
    display_col = (
        select(ImportStagedRow.normalized_data[DISPLAY_KEY])
        .where(
            ImportStagedRow.batch_id == Invoice.import_batch_id,
            ImportStagedRow.source_key == Invoice.invoice_no,
        )
        .order_by(ImportStagedRow.id.desc())
        .limit(1)
        .correlate(Invoice)
        .scalar_subquery()
    )
    page_rows = db.execute(
        select(Invoice, Entity.name, display_col)
        .select_from(Invoice)
        .join(Entity, Entity.id == Invoice.entity_id)
        .where(*filters)
        .order_by(Invoice.issue_date.desc(), Invoice.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    rows = [row[0] for row in page_rows]
    if not rows:
        return {"items": [], "total": total, "scope_total": scope_total,
                "unassigned": unassigned, "page": page, "page_size": page_size}
    entity_names = {int(row[0].entity_id): row[1] for row in page_rows}
    prefetched_displays = {
        (row[0].import_batch_id, row[0].invoice_no): row[2]
        for row in page_rows
        if row[0].import_batch_id is not None and isinstance(row[2], dict)
    }
    raw_fields_by_invoice = invoice_display_fields(db, rows, storage, prefetched=prefetched_displays)
    # Batch enrichment (zero N+1 queries): reuse serialized invoice_lines, accounts, linked vouchers, optional accounting_account_id
    serialized_invoices = service.serialize_invoices(db, list(rows))
    from app.modules.ledger.archive_cutover import START, enabled
    archive_entities = {eid for eid in {r.entity_id for r in rows if r.period_ym < START} if enabled(db, eid)}
    blue_ids = {r.original_invoice_id for r in rows if r.is_red and r.original_invoice_id}
    original_lines = {}
    if blue_ids:
        for iid, line in db.execute(select(alloc.c.invoice_id, alloc.c.business_line_id).where(
                alloc.c.active.is_(True), alloc.c.invoice_id.in_(blue_ids))):
            original_lines.setdefault(iid, []).append(line)
    pair_hints = service.invoice_pair_hints(db, [r.id for r in rows]) if rows else {}
    page_inv_ids = [row.id for row in rows]
    inv_items_map: dict[int, list[str]] = {
        int(inv.id): [str(ln.item_name) for ln in dto.lines if ln.item_name]
        for inv, dto in zip(rows, serialized_invoices)
    }
    has_acc_col = has_invoice_account_column(db)
    acc_by_id, acc_by_code = service._get_account_maps(db)
    override_acc_map: dict[int, int | None] = {}
    if page_inv_ids:
        branches = []
        if has_acc_col:
            branches.append(
                "SELECT 'column' AS kind, id::text AS invoice_id, accounting_account_id::bigint AS account_id "
                "FROM invoices WHERE id = ANY(:ids) AND accounting_account_id IS NOT NULL"
            )
        branches.append(
            "SELECT 'choice' AS kind, resource_id AS invoice_id, "
            "(after_snapshot->>'account_id')::bigint AS account_id FROM ("
            "SELECT DISTINCT ON (resource_id) resource_id, after_snapshot FROM audit_logs "
            "WHERE action = :action AND resource_type = 'invoice' AND resource_id = ANY(:sids) "
            "ORDER BY resource_id, id DESC) latest"
        )
        column_map: dict[int, int] = {}
        choice_map: dict[int, int | None] = {}
        combined_params = {
            "ids": page_inv_ids,
            "sids": [str(i) for i in page_inv_ids],
            "action": ACCOUNT_CHOICE_ACTION,
        }
        for kind, iid, aid in db.execute(text(" UNION ALL ".join(branches)), combined_params).all():
            if kind == "choice":
                choice_map[int(iid)] = int(aid) if aid is not None else None
            elif aid is not None:
                column_map[int(iid)] = int(aid)
        override_acc_map.update(column_map)
        override_acc_map.update(choice_map)
    cache = register_cache(db, rows) if rows else None
    from app.modules.ledger.historical_classification import invoice_history_hints
    from app.modules.ledger.historical_subject_snapshot import read_subject_snapshot
    from itertools import groupby
    from .invoice_review import reviews_for_page
    reviews = reviews_for_page(db, rows)
    history_hints = {}
    snapshot_hints = {}
    for owner_id, group in groupby(sorted(rows, key=lambda r:r.entity_id), key=lambda r:r.entity_id):
        group_rows = list(group)
        owner_name = entity_names.get(int(owner_id))
        try:
            snapshot = read_subject_snapshot(owner_id, owner_name, db=db) if owner_name else None
        except (ValueError, OSError):
            snapshot = None
        if snapshot:
            current_by_id = {inv.id:inv for inv in group_rows}
            def still_matches(r):
                inv = current_by_id.get(r.get('local_id'))
                if not inv or inv.invoice_no != r['number'] or inv.direction != r['direction']:
                    return False
                try:
                    return str(inv.issue_date) == str(r['date'])[:10] and inv.total_amount == Decimal(str(r['total']).replace(',', ''))
                except (ValueError, ArithmeticError):
                    return False
            snapshot_hints.update({r['local_id']:{'status':r['status'],'subjects':r['subjects'],
                'candidates':r['subject_candidates'],'total':r['total'],'date':r['date'],
                'voucher_context':r['voucher_context'],'memo_vouchers':r['memo_vouchers'],
                  'line_comparison':r.get('line_comparison'),
                  'group_match':r.get('group_match'),
                  'linked_voucher_lines':r.get('linked_voucher_lines', []),
                  'generated_at':snapshot['generated_at']} for r in snapshot['invoices'] if still_matches(r)})
            missing = [r for r in group_rows if r.id not in snapshot_hints]
            if missing:
                history_hints.update(invoice_history_hints(db, owner_id, missing))
        else:
            history_hints.update(invoice_history_hints(db, owner_id, group_rows))

    # Resolve both direct journal_entry_id and LemonCloud snapshot voucher references in ONE round trip
    snap_ref_periods: set[str] = set()
    snap_ref_entities: set[int] = set()
    for inv in rows:
        if inv.journal_entry_id is not None:
            continue
        snap = snapshot_hints.get(inv.id)
        if not snap:
            continue
        for ref in snap.get("voucher_context") or []:
            if ref.get("period") and ref.get("number"):
                snap_ref_entities.add(int(inv.entity_id))
                snap_ref_periods.add(str(ref["period"]))
        gm = snap.get("group_match")
        if gm and gm.get("voucher_no") and inv.period_ym:
            snap_ref_entities.add(int(inv.entity_id))
            snap_ref_periods.add(str(inv.period_ym))

    je_ids = sorted({int(row.journal_entry_id) for row in rows if row.journal_entry_id is not None})
    je_info_map: dict[int, dict[str, object]] = {}
    snap_je_lookup: dict[tuple[int, str, str], int] = {}
    je_conds = []
    if je_ids:
        je_conds.append(JournalEntry.id.in_(je_ids))
    if snap_ref_entities and snap_ref_periods:
        je_conds.append(
            and_(
                JournalEntry.entity_id.in_(list(snap_ref_entities)),
                JournalEntry.period_ym.in_(list(snap_ref_periods)),
                JournalEntry.status == "posted",
                JournalEntry.source_type.like("lemon_backfill:%"),
            )
        )
    if je_conds:
        import re as _re
        seen_snap_headers: set[int] = set()
        for jid, jeid, jno, jst, jpy, jdesc, jsrc, aid in db.execute(
            select(
                JournalEntry.id,
                JournalEntry.entity_id,
                JournalEntry.entry_no,
                JournalEntry.status,
                JournalEntry.period_ym,
                JournalEntry.description,
                JournalEntry.source_type,
                JournalLine.account_id,
            )
            .outerjoin(JournalLine, JournalLine.entry_id == JournalEntry.id)
            .where(or_(*je_conds))
            .order_by(JournalEntry.id, JournalLine.line_no)
        ).all():
            jid_int = int(jid)
            info = je_info_map.get(jid_int)
            if info is None:
                info = {
                    "entry_no": str(jno),
                    "status": str(jst),
                    "period_ym": str(jpy),
                    "primary_code": None,
                    "primary_name": None,
                    "subjects": {},
                }
                je_info_map[jid_int] = info
            if (
                jid_int not in seen_snap_headers
                and snap_ref_entities
                and int(jeid) in snap_ref_entities
                and str(jpy) in snap_ref_periods
                and str(jst) == "posted"
                and str(jsrc or "").startswith("lemon_backfill:")
            ):
                seen_snap_headers.add(jid_int)
                m = _re.search(r"\]\s*([^\s]+)", str(jdesc or ""))
                if m:
                    snap_je_lookup[(int(jeid), str(jpy), m.group(1).strip())] = jid_int
            if aid is None:
                continue
            pair = acc_by_id.get(int(aid))
            if not pair:
                continue
            code, name = pair
            if code.startswith(("2221", "2241", "1002", "1001", "2202", "2203", "3103")):
                continue
            info["subjects"][code] = name
            info["primary_code"] = code
            info["primary_name"] = name
        for info in je_info_map.values():
            if len(info.get("subjects", {})) > 1:
                info["primary_code"] = info["primary_name"] = None

    from .account_recommendations import recommendations
    recommendations_by_id = recommendations(db, rows, inv_items_map)
    items=[]
    for inv, dto in zip(rows, serialized_invoices):
        if inv.id in cache["groups"]:
            bridge_view=finance_view(db,inv,register=cache)
        else:
            try:
                assignment_status=state(inv.amount_excl_tax,inv.tax_amount,[])
            except ValueError:
                assignment_status="invalid"
            claim_status=("not_required" if inv.direction=="output" else
                          "blocked_red" if red_blocked(inv) else "unassigned_business")
            bridge_view={"assignment_status":assignment_status,"claim_status":claim_status,
                         "allocations":[],"legacy_only":inv.business_line_id is not None}
        allocs=bridge_view["allocations"]
        raw_key = (inv.import_batch_id, inv.invoice_no) if inv.import_batch_id is not None else None
        sug = suggest_invoice_account(inv.direction, inv_items_map.get(int(inv.id), []), inv.invoice_type or "")
        sug_code = str(sug["account"])
        sug_name = acc_by_code.get(sug_code, str(sug["label"]))
        recommendation = recommendations_by_id.get(inv.id)
        if recommendation:
            sug_code, sug_name = recommendation["code"], recommendation["name"]
        ov_aid = override_acc_map.get(int(inv.id))
        ov_pair = acc_by_id.get(ov_aid) if ov_aid is not None else None
        resolved_je_id = int(inv.journal_entry_id) if inv.journal_entry_id is not None else None
        if resolved_je_id is None:
            snap = snapshot_hints.get(inv.id)
            if snap:
                for ref in snap.get("voucher_context") or []:
                    cand = snap_je_lookup.get((int(inv.entity_id), str(ref.get("period") or ""), str(ref.get("number") or "")))
                    if cand is not None:
                        resolved_je_id = cand
                        break
                if resolved_je_id is None and snap.get("group_match") and inv.period_ym:
                    resolved_je_id = snap_je_lookup.get((int(inv.entity_id), str(inv.period_ym), str(snap["group_match"].get("voucher_no") or "")))
        je_info = je_info_map.get(resolved_je_id) if resolved_je_id is not None else None
        items.append({**dto.model_dump(),"raw_invoice_fields":raw_fields_by_invoice.get(raw_key, {}) if raw_key else {},
            "archive_readonly":inv.period_ym < START and inv.entity_id in archive_entities,
            "original_lines":original_lines.get(inv.original_invoice_id, []),
            "pair_candidates":pair_hints.get(inv.id, [])[:5],
            "allocation_status":bridge_view["assignment_status"],
            "project_claim_status":bridge_view["claim_status"],
            "coffee_linked_amount":cache["coffee_amounts"].get(inv.id, {}).get("linked"),
            "coffee_available_amount":cache["coffee_amounts"].get(inv.id, {}).get("available"),
            "coffee_order_links":cache["coffee_orders"].get(inv.id, []),
            "project_claims":[claim for allocation in allocs for claim in allocation["claim_targets"]],
            "allocation_count":len(allocs),"legacy_only":bridge_view["legacy_only"],
            "accounting_account_id": ov_aid,
            "accounting_account_code": ov_pair[0] if ov_pair else None,
            "accounting_account_name": ov_pair[1] if ov_pair else None,
            "booked_account_code": je_info["primary_code"] if je_info else None,
            "booked_account_name": je_info["primary_name"] if je_info else None,
            "suggested_account_reason": recommendation["reason"] if recommendation else "发票品名规则",
            "suggested_account_samples": recommendation["samples"] if recommendation else 0,
            "suggested_account_code": sug_code,
            "suggested_account_name": sug_name,
            "suggested_matched_rule": bool(sug.get("matched_rule", True)),
            "journal_entry_id": resolved_je_id,
            "journal_entry_no": je_info["entry_no"] if je_info else None,
            "journal_entry_status": je_info["status"] if je_info else None,
            "journal_entry_period_ym": je_info["period_ym"] if je_info else None,
            "booked_subjects": je_info.get("subjects", {}) if je_info else {},
            "historical_subject_hints": history_hints.get(inv.id, []),
            "cloud_subject_snapshot": snapshot_hints.get(inv.id),
            "invoice_review": None if resolved_je_id else reviews.get(inv.id),
            "accounting_account_editable": not resolved_je_id and inv.tax_status != "void"})
    return {"items": items, "total": total,
            "scope_total": scope_total, "unassigned": unassigned, "page": page, "page_size": page_size}


@router.get("/invoices/{invoice_id}/preview")
def invoice_face_preview(
    invoice_id: int,
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
    actor: CurrentUser = Depends(get_current_user),
) -> dict[str, object]:
    """Simulated invoice face rebuilt from the archived Excel original. Read-only."""
    if not (set(actor.roles) & set(FINANCE_READ_ROLES)) and "ops_clerk" not in actor.roles:
        raise AppError("FORBIDDEN", "当前账号无权预览发票票面", status_code=403)
    invoice = db.get(Invoice, invoice_id)
    if invoice is None:
        raise AppError("INVOICE_NOT_FOUND", "发票不存在", status_code=404)
    if not (set(actor.roles) & set(FINANCE_READ_ROLES)):
        _, scoped_conds = _authorize_scoped_invoice_read(
            db, actor, entity_id=invoice.entity_id, allow_any_scoped_line=True
        )
        allowed = db.scalar(select(Invoice.id).where(Invoice.id == invoice.id, *scoped_conds))
        if not allowed:
            raise AppError("FORBIDDEN", "无该经营主体和业务线发票查看权限", status_code=403)
    entity = db.get(Entity, invoice.entity_id)
    return invoice_preview.build(db, storage, invoice, entity)


class InvoiceBusinessLineUpdate(BaseModel):
    business_line_id: int | None = None


@router.patch("/invoices/{invoice_id}/business-line", response_model=InvoiceOut)
def update_invoice_business_line(
    invoice_id: int,
    payload: InvoiceBusinessLineUpdate,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
) -> InvoiceOut:
    inv = service.update_invoice_business_line(db, invoice_id, payload.business_line_id, actor)
    return service.serialize_invoices(db, [inv])[0]


class InvoiceBusinessLineBatchUpdate(BaseModel):
    invoice_ids: list[int]
    business_line_id: int | None = None


@router.post("/invoices/business-line/batch")
def batch_update_invoice_business_line(
    payload: InvoiceBusinessLineBatchUpdate,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
) -> dict[str, object]:
    result = service.batch_update_invoice_business_line(
        db, payload.invoice_ids, payload.business_line_id, actor
    )
    return {
        "updated": service.serialize_invoices(db, result["updated"]),
        "updated_count": len(result["updated"]),
        "skipped": result["skipped"],
    }


@router.get("/invoices/input", response_model=list[InvoiceOut])
def list_input_invoices(
    entity_id: int | None = None,
    period_ym: str | None = None,
    tax_status: str | None = None,
    only_available_for_advance: bool = False,
    employee_party_id: int | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*FINANCE_READ_ROLES)),
) -> list[InvoiceOut]:
    stmt = (
        select(Invoice)
        .where(Invoice.direction == "input")
        .order_by(Invoice.issue_date.desc(), Invoice.id.desc())
        .offset(offset)
        .limit(limit)
    )
    if entity_id is not None:
        stmt = stmt.where(Invoice.entity_id == entity_id)
    if period_ym:
        stmt = stmt.where(Invoice.period_ym == period_ym)
    if tax_status:
        stmt = stmt.where(Invoice.tax_status == tax_status)
    if only_available_for_advance:
        stmt = stmt.offset(None).limit(None).where(Invoice.is_red.is_(False), Invoice.tax_status != "void", Invoice.currency_code == "CNY")
        result = []
        target = offset + limit
        scan_offset = 0
        while len(result) < target:
            batch = list(db.scalars(stmt.limit(200).offset(scan_offset)))
            if not batch:
                break
            result.extend(service.advance_options(db, service.serialize_invoices(db, batch), employee_party_id, target - len(result)))
            if len(batch) < 200:
                break
            scan_offset += len(batch)
        return result[offset:target]
    rows = service.serialize_invoices(db, list(db.execute(stmt).scalars().all()))
    return rows


@router.post("/invoices/input", response_model=InvoiceOut)
def create_input_invoice(
    payload: InvoiceCreateRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
) -> InvoiceOut:
    inv = service.create_invoice(db, direction="input", payload=payload, actor=actor)
    return service.serialize_invoices(db, [inv])[0]


@router.get("/invoices/output", response_model=list[InvoiceOut])
def list_output_invoices(
    entity_id: int | None = None,
    period_ym: str | None = None,
    tax_status: str | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*FINANCE_READ_ROLES)),
) -> list[InvoiceOut]:
    stmt = (
        select(Invoice)
        .where(Invoice.direction == "output")
        .order_by(Invoice.issue_date.desc(), Invoice.id.desc())
        .offset(offset)
        .limit(limit)
    )
    if entity_id is not None:
        stmt = stmt.where(Invoice.entity_id == entity_id)
    if period_ym:
        stmt = stmt.where(Invoice.period_ym == period_ym)
    if tax_status:
        stmt = stmt.where(Invoice.tax_status == tax_status)
    return service.serialize_invoices(db, list(db.execute(stmt).scalars().all()))


@router.post("/invoices/output", response_model=InvoiceOut)
def create_output_invoice(
    payload: InvoiceCreateRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
) -> InvoiceOut:
    inv = service.create_invoice(db, direction="output", payload=payload, actor=actor)
    return service.serialize_invoices(db, [inv])[0]


@router.post("/invoices/{invoice_id}/tax-cert-change", response_model=ApprovalRequestOut)
def submit_invoice_tax_cert_change(
    invoice_id: int,
    payload: InvoiceTaxCertChangeRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
) -> ApprovalRequestOut:
    req = service.submit_invoice_tax_cert_change(db, invoice_id, payload, actor)
    return ledger_service.serialize_approval_requests(db, [req])[0]


@router.post("/invoices/{invoice_id}/link-subledger")
def link_invoice_subledger(
    invoice_id: int,
    payload: InvoiceSubledgerLinkRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
) -> dict[str, object]:
    link = service.link_invoice_to_subledger(db, invoice_id, payload, actor)
    return {
        "id": link.id,
        "invoice_id": link.invoice_id,
        "subledger_item_id": link.subledger_item_id,
        "linked_amount": str(link.linked_amount),
        "memo": link.memo,
    }


class LinkOriginalInvoiceIn(BaseModel):
    original_invoice_id: int | None = None
    original_invoice_no: str = ""
    reason: str = ""


@router.get("/invoice-anomalies")
def invoice_anomalies(
    entity_id: int | None = None,
    period_ym: str | None = Query(default=None, max_length=7),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*FINANCE_READ_ROLES)),
):
    from .invoice_anomalies import get_invoice_anomalies
    return get_invoice_anomalies(db, entity_id=entity_id, period_ym=period_ym)


@router.post("/invoices/{invoice_id}/link-original")
def link_original_invoice(
    invoice_id: int,
    payload: LinkOriginalInvoiceIn,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
):
    from .invoice_anomalies import link_red_invoice
    return link_red_invoice(db, invoice_id, payload.original_invoice_id, actor, original_no=payload.original_invoice_no.strip(), reason=payload.reason.strip())


@router.get("/vat-summary")
def vat_summary(
    entity_id: int,
    period_ym: str = Query(min_length=7, max_length=7),
    urban_tax_rate: float = Query(default=0.07, ge=0, le=1),
    edu_rate: float = Query(default=0.03, ge=0, le=1),
    local_edu_rate: float = Query(default=0.02, ge=0, le=1),
    surcharge_half_relief: bool = Query(default=False),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*FINANCE_READ_ROLES)),
):
    from decimal import Decimal
    from .tax_summary import get_vat_summary
    return get_vat_summary(
        db,
        entity_id=entity_id,
        period_ym=period_ym,
        urban_tax_rate=Decimal(str(urban_tax_rate)),
        edu_rate=Decimal(str(edu_rate)),
        local_edu_rate=Decimal(str(local_edu_rate)),
        surcharge_half_relief=surcharge_half_relief,
    )


# ---------------------------------------------------------------------------
# Operating Expenses & Allocations
# ---------------------------------------------------------------------------

@router.get("/expenses", response_model=list[OperatingExpenseOut])
def list_expenses(
    entity_id: int | None = None,
    period_ym: str | None = None,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*FINANCE_READ_ROLES)),
) -> list[OperatingExpenseOut]:
    stmt = select(OperatingExpense).order_by(OperatingExpense.expense_date.desc(), OperatingExpense.id.desc())
    if entity_id is not None:
        stmt = stmt.where(OperatingExpense.entity_id == entity_id)
    if period_ym:
        stmt = stmt.where(OperatingExpense.period_ym == period_ym)
    return service.serialize_operating_expenses(db, list(db.execute(stmt).scalars().all()))


@router.post("/expenses", response_model=OperatingExpenseOut)
def create_expense(
    payload: OperatingExpenseCreateRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
) -> OperatingExpenseOut:
    exp = service.create_operating_expense(db, payload, actor)
    return service.serialize_operating_expenses(db, [exp])[0]


@router.post("/expenses/{expense_id}/allocate", response_model=list[ExpenseAllocationOut])
def allocate_expense(
    expense_id: int,
    payload: ExpenseAllocateRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
) -> list[ExpenseAllocationOut]:
    service.allocate_operating_expense(db, expense_id, payload, actor)
    exp = db.execute(select(OperatingExpense).where(OperatingExpense.id == expense_id)).scalar_one()
    return service.serialize_operating_expenses(db, [exp])[0].allocations


@router.post("/expense-allocations/{allocation_id}/recall")
def recall_expense_allocation(
    allocation_id: int,
    payload: ExpenseRecallRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
) -> dict[str, object]:
    alloc = service.recall_expense_allocation(db, allocation_id, payload, actor)
    return {
        "id": alloc.id,
        "allocation_no": alloc.allocation_no,
        "status": alloc.status,
        "recall_journal_entry_id": alloc.recall_journal_entry_id,
    }


# ---------------------------------------------------------------------------
# Personal Advances (Hard Rule: Invoice Required)
# ---------------------------------------------------------------------------

@router.get("/personal-advances", response_model=list[PersonalAdvanceOut])
def list_personal_advances(
    entity_id: int | None = None,
    status: str | None = None,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*FINANCE_READ_ROLES)),
) -> list[PersonalAdvanceOut]:
    stmt = select(PersonalAdvance).order_by(PersonalAdvance.claim_date.desc(), PersonalAdvance.id.desc())
    if entity_id is not None:
        stmt = stmt.where(PersonalAdvance.entity_id == entity_id)
    if status:
        stmt = stmt.where(PersonalAdvance.status == status)
    return service.serialize_personal_advances(db, list(db.execute(stmt).scalars().all()))


@router.post("/personal-advances")
def create_personal_advance(
    payload: PersonalAdvanceCreateRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
) -> dict[str, object]:
    adv, req = service.create_personal_advance(db, payload, actor)
    return {
        "advance": service.serialize_personal_advances(db, [adv])[0],
        "approval_request": ledger_service.serialize_approval_requests(db, [req])[0],
    }


# ---------------------------------------------------------------------------
# E-Commerce Tax Reconciliation & Unbilled Pool FIFO
# ---------------------------------------------------------------------------

@router.get("/tax-reconciliations", response_model=list[TaxReconPeriodOut])
def list_tax_reconciliations(
    entity_id: int | None = None,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*FINANCE_READ_ROLES)),
) -> list[TaxReconPeriodOut]:
    stmt = select(TaxReconciliationPeriod).order_by(TaxReconciliationPeriod.period_ym.desc(), TaxReconciliationPeriod.id.desc())
    if entity_id is not None:
        stmt = stmt.where(TaxReconciliationPeriod.entity_id == entity_id)
    return service.serialize_tax_reconciliations(db, list(db.execute(stmt).scalars().all()))


@router.post("/tax-reconciliations", response_model=TaxReconPeriodOut)
def create_tax_reconciliation(
    payload: TaxReconCreateRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
) -> TaxReconPeriodOut:
    recon = service.create_tax_reconciliation(db, payload, actor)
    return service.serialize_tax_reconciliations(db, [recon])[0]


@router.post("/tax-reconciliations/{recon_id}/confirm", response_model=TaxReconPeriodOut)
def confirm_tax_reconciliation(
    recon_id: int,
    payload: TaxReconConfirmRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
) -> TaxReconPeriodOut:
    recon = service.confirm_tax_reconciliation(db, recon_id, payload, actor)
    return service.serialize_tax_reconciliations(db, [recon])[0]


@router.get("/tax-unbilled-cohorts", response_model=list[TaxUnbilledCohortOut])
def list_tax_unbilled_cohorts(
    entity_id: int | None = None,
    only_open: bool = False,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_roles(*FINANCE_READ_ROLES)),
) -> list[TaxUnbilledCohortOut]:
    stmt = select(TaxUnbilledCohort).order_by(TaxUnbilledCohort.source_period_ym.asc(), TaxUnbilledCohort.id.asc())
    if entity_id is not None:
        stmt = stmt.where(TaxUnbilledCohort.entity_id == entity_id)
    if only_open:
        stmt = stmt.where(TaxUnbilledCohort.remaining_amount > 0)
    return service.serialize_tax_cohorts(list(db.execute(stmt).scalars().all()))

@router.post("/invoice-queue/{direction}",status_code=202)
def submit_invoice_files(direction: Literal["input","output"], files:list[UploadFile]=File(...),
                         entity_id:int=Form(...),
                         storage: StorageBackend = Depends(get_storage),
                         actor:CurrentUser=Depends(require_roles(*FINANCE_WRITE_ROLES))):
    from .invoice_queue import enqueue
    if storage.backend_name != "r2":
        raise AppError("STORAGE", "未连接 R2", status_code=409)
    return enqueue(files,actor.id,direction,entity_id)


@router.get("/invoice-queue/{direction}")
def invoice_jobs(
    direction: Literal["input", "output", "lemon_sync", "all"],
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*FINANCE_READ_ROLES)),
):
    from .invoice_queue import recent
    return recent(actor.id, direction, db=db)


@router.delete("/invoice-queue/jobs/{job_id}")
def delete_invoice_job(
    job_id: int,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
):
    from .invoice_queue import delete_job
    return delete_job(actor.id, job_id, db=db)


@router.delete("/invoice-queue/{direction}")
def clear_invoice_jobs(
    direction: Literal["input", "output", "lemon_sync", "all"],
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
):
    from .invoice_queue import clear
    return clear(actor.id, direction, db=db)

class SupplementLinkRequest(BaseModel):
    invoice_id: int
    cohort_id: int
    reconciliation_id: int
    sales_reference: str
    sales_order_id: int | None = None
    amount: str

@router.post("/tax-supplement-links")
def create_supplement_link(payload: SupplementLinkRequest, db: Session = Depends(get_db),
                           actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES))):
    from app.modules.treasury.supplement import link_supplement
    from decimal import Decimal, InvalidOperation
    try:
        amount = Decimal(payload.amount)
        if not amount.is_finite() or amount > Decimal("9999999999999999"):
            raise ValueError()
    except (InvalidOperation, ValueError):
        raise AppError("INVALID_AMOUNT", "Invalid amount", status_code=400)
    link = link_supplement(db, payload.invoice_id, payload.cohort_id, payload.reconciliation_id,
                           payload.sales_reference, amount, actor, payload.sales_order_id)
    return {"id":link.id}

@router.get("/tax-supplement-links")
def list_supplement_links(entity_id: int, db: Session = Depends(get_db),
                          _: CurrentUser = Depends(require_roles(*FINANCE_READ_ROLES))):
    from app.modules.treasury.models import TaxSupplementLink
    rows = db.scalars(select(TaxSupplementLink).join(Invoice, Invoice.id == TaxSupplementLink.invoice_id)
        .where(Invoice.entity_id == entity_id).order_by(TaxSupplementLink.id.desc())).all()
    return [{"id":r.id,"invoice_id":r.invoice_id,"cohort_id":r.cohort_id,
             "reconciliation_id":r.reconciliation_period_id,"sales_reference":r.sales_reference,
             "sales_order_id":r.sales_order_id,"amount":str(r.amount)} for r in rows]


class InvoiceAccountingAccountIn(BaseModel):
    accounting_account_id: int | None = None


@router.patch("/invoices/{invoice_id}/accounting-account")
def set_invoice_accounting_account(
    invoice_id: int,
    payload: InvoiceAccountingAccountIn,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES)),
) -> dict[str, object]:
    return save_choices(db, "invoice", [invoice_id], payload.accounting_account_id, actor)


class AccountSelection(BaseModel):
    kind: Literal["invoice", "bank"]
    ids: list[int]
    account_id: int | None


@router.patch("/account-selection")
def set_account_selection(payload: AccountSelection, db: Session = Depends(get_db),
                          actor: CurrentUser = Depends(require_roles(*FINANCE_WRITE_ROLES))):
    return save_choices(db, payload.kind, payload.ids, payload.account_id, actor)
