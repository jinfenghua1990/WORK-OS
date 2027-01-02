from __future__ import annotations

import hashlib
import json
import re
import secrets
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import Numeric, String, cast, func, literal, null, or_, select, union_all
from sqlalchemy.orm import Session

from app.core.cache import get_or_set
from app.core.errors import AppError
from app.core.precision import parse_decimal, quantize_money, quantize_rate, quantize_tax_rate
from app.core.storage import StorageBackend
from app.modules.evidence.raw_payloads import RawPayloadReader
from app.modules.evidence.bank_projection import BANK_DISPLAY_KEY, BANK_HEADERS_KEY
from app.modules.evidence.models import EvidenceFile, EvidenceLink, ImportBatch, ImportRawRow, ImportStagedRow
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import BusinessLine, Currency, Entity, Party
from app.modules.foundation.service import write_audit_log
from app.modules.ledger import service as ledger_service
from app.modules.ledger.models import Account, AccountingPeriod, ApprovalRequest, SubledgerItem
from app.modules.ledger.schemas import (
    JournalEntryCreateRequest,
    JournalLineIn,
    SubledgerItemCreateRequest,
    SubledgerSettleRequest,
)
from app.modules.treasury.models import (
    BankAccount,
    BankStatement,
    BankTransaction,
    BankTxAllocation,
    ExpenseAllocation,
    Invoice,
    InvoiceLine,
    InvoiceSubledgerLink,
    InvoiceTaxEvent,
    OperatingExpense,
    PersonalAdvance,
    PersonalAdvanceItem,
    TaxReconciliationPeriod,
    TaxUnbilledCohort,
    TaxUnbilledOffset,
)
from app.modules.treasury.schemas import (
    BankAccountCreateRequest,
    BankAccountOut,
    BankStatementCreateRequest,
    BankStatementOut,
    BankTransactionOut,
    BankTxAllocationOut,
    BankTxClaimRequest,
    BankTxDimensionsUpdateRequest,
    BankTxDirectionTotalOut,
    BankTxPeriodCountOut,
    BankTxReclassifyRequest,
    BankTxSummaryOut,
    ExpenseAllocateRequest,
    ExpenseAllocationOut,
    ExpenseRecallRequest,
    ImportSyncResultOut,
    InvoiceCreateRequest,
    InvoiceLineOut,
    InvoiceOut,
    InvoiceSubledgerLinkRequest,
    InvoiceTaxCertChangeRequest,
    OperatingExpenseCreateRequest,
    OperatingExpenseOut,
    PersonalAdvanceCreateRequest,
    PersonalAdvanceItemOut,
    PersonalAdvanceOut,
    TaxReconConfirmRequest,
    TaxReconCreateRequest,
    TaxReconPeriodOut,
    TaxUnbilledCohortOut,
    TaxUnbilledOffsetOut,
)

RED_BLUE_NO_RE = re.compile(r"(?:被红冲蓝字(?:数电)?发?票号码|对应正数发票[^号码]*号码)[：:\s]*([0-9A-Za-z-]+)")
ORDER_REF_RE = re.compile(r"(?:订单号|单号|Order)[：:\s#]*([A-Za-z0-9_-]{6,32})", re.IGNORECASE)
STANDARD_TAX_RATES = [
    Decimal("0.000000"),
    Decimal("0.010000"),
    Decimal("0.030000"),
    Decimal("0.050000"),
    Decimal("0.060000"),
    Decimal("0.090000"),
    Decimal("0.130000"),
]


def _gen_no(prefix: str, ref_date: date | None = None) -> str:
    d = ref_date or datetime.now(timezone.utc).date()
    return f"{prefix}-{d.strftime('%Y%m')}-{secrets.token_hex(6).upper()}"


def _resolve_bank_import_source_key(
    staged_source_key: str | None,
    norm: dict[str, Any],
    raw_d: dict[str, Any],
    batch_id: int,
    row_number: int,
) -> str:
    explicit = str(staged_source_key or norm.get("source_key") or "").strip()
    if explicit:
        return explicit[:128]
    biz_date = str(norm.get("biz_date") or raw_d.get("交易日期") or "").strip()
    amount = str(norm.get("amount") or raw_d.get("交易金额") or raw_d.get("发生额") or "").strip()
    if biz_date and amount:
        fingerprint = {
            "d": biz_date,
            "dir": str(norm.get("direction") or raw_d.get("借贷标志") or "").strip().lower(),
            "amt": amount,
            "cur": str(norm.get("currency_code") or "CNY").strip().upper(),
            "acct": str(norm.get("account_ref") or raw_d.get("账号") or "").strip(),
            "cp": str(norm.get("counterparty") or raw_d.get("对方户名") or "").strip(),
            "sum": str(norm.get("summary") or raw_d.get("摘要") or "").strip(),
            "bal": str(norm.get("balance") or raw_d.get("账户余额") or raw_d.get("余额") or "").strip(),
        }
        digest = hashlib.sha256(
            json.dumps(fingerprint, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).hexdigest()[:32]
        return f"auto:{digest}"
    return f"batch{batch_id}:r{row_number}"[:128]


def _get_entity_and_minor(db: Session, entity_id: int) -> tuple[Entity, int]:
    entity = db.execute(select(Entity).where(Entity.id == entity_id)).scalar_one_or_none()
    if not entity:
        raise AppError("ENTITY_NOT_FOUND", f"主体 ID {entity_id} 不存在", status_code=404)
    curr = db.execute(select(Currency).where(Currency.code == entity.base_currency)).scalar_one_or_none()
    return entity, (curr.minor_unit if curr else 2)


def _get_currency_map(db: Session) -> dict[str, int]:
    # Currency precision is effectively static reference data; avoid a remote
    # round trip on every invoice serialization. create_currency invalidates it.
    def load() -> tuple[tuple[str, int], ...]:
        return tuple((c.code, c.minor_unit) for c in db.execute(select(Currency)).scalars().all())

    return dict(get_or_set("treasury:currency_map", 300.0, load))


def _get_account_maps(db: Session) -> tuple[dict[int, tuple[str, str]], dict[str, str]]:
    # Chart of accounts is small, slowly changing reference data. Page loads
    # need both id and code lookups for every register row.
    def load() -> tuple[tuple[int, str, str], ...]:
        return tuple(
            (int(aid), str(code), str(name))
            for aid, code, name in db.execute(select(Account.id, Account.code, Account.name)).all()
        )

    rows = get_or_set("treasury:account_maps", 300.0, load)
    by_id = {aid: (code, name) for aid, code, name in rows}
    by_code = {code: name for _, code, name in rows}
    return by_id, by_code


def _parse_iso_date(val: str | None) -> date | None:
    if not val:
        return None
    s = str(val).strip().replace("/", "-").replace(".", "-")
    if len(s) >= 10:
        s = s[:10]
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def _infer_tax_rate(amount_excl_tax: Decimal, tax_amount: Decimal) -> Decimal:
    if amount_excl_tax == Decimal("0") or tax_amount == Decimal("0"):
        return Decimal("0.000000")
    raw_rate = abs(tax_amount) / abs(amount_excl_tax)
    best = min(STANDARD_TAX_RATES, key=lambda r: abs(r - raw_rate))
    if abs(best - raw_rate) <= Decimal("0.008"):
        return best
    clamped = min(max(raw_rate, Decimal("0")), Decimal("1"))
    return quantize_tax_rate(clamped)


def _extract_order_refs(text: str) -> list[str]:
    if not text:
        return []
    found = ORDER_REF_RE.findall(text)
    dedup: list[str] = []
    for ref in found:
        if ref not in dedup:
            dedup.append(ref)
    return dedup


def _get_or_create_party(
    db: Session,
    entity_id: int,
    name: str,
    party_role: str,
    actor: CurrentUser,
) -> tuple[Party | None, bool]:
    clean = (name or "").strip()
    if not clean:
        return None, False
    existing = db.execute(select(Party).where(Party.name == clean)).scalar_one_or_none()
    if existing:
        return existing, False
    code = f"PTY-{secrets.token_hex(4).upper()}"
    party = Party(
        entity_id=entity_id,
        code=code,
        name=clean[:128],
        party_roles=[party_role],
        is_active=True,
        created_by=actor.id,
    )
    db.add(party)
    db.flush()
    return party, True


# ---------------------------------------------------------------------------
# Bank Accounts, Statements & Transactions
# ---------------------------------------------------------------------------

def create_bank_account(db: Session, payload: BankAccountCreateRequest, actor: CurrentUser) -> BankAccount:
    _get_entity_and_minor(db, payload.entity_id)
    currencies = _get_currency_map(db)
    curr = payload.currency_code.strip().upper()
    if curr != "CNY":
        raise AppError("CNY_REQUIRED", "仅支持人民币 CNY", status_code=400)
    if curr not in currencies:
        raise AppError("INVALID_CURRENCY", f"币种代码无效: {curr}", status_code=400)

    code = payload.account_code.strip()
    exists = db.execute(
        select(BankAccount).where(BankAccount.entity_id == payload.entity_id, BankAccount.account_code == code)
    ).scalar_one_or_none()
    if exists:
        raise AppError("DUPLICATE_BANK_ACCOUNT", f"该主体下银行账户编码 {code} 已存在", status_code=409)

    if payload.gl_account_id is not None:
        gl_acc = db.execute(select(Account).where(Account.id == payload.gl_account_id)).scalar_one_or_none()
        if not gl_acc:
            raise AppError("ACCOUNT_NOT_FOUND", f"会计科目 ID {payload.gl_account_id} 不存在", status_code=404)
    else:
        gl_acc = ledger_service.get_account_by_code(db, "1002")

    ba = BankAccount(
        entity_id=payload.entity_id,
        account_code=code,
        account_name=payload.account_name.strip(),
        bank_name=payload.bank_name.strip(),
        account_number_mask=payload.account_number_mask.strip(),
        currency_code=curr,
        gl_account_id=gl_acc.id,
        is_active=True,
        created_by=actor.id,
    )
    db.add(ba)
    db.flush()
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="bank_account.create",
        resource_type="bank_account",
        resource_id=ba.id,
        after_snapshot={"account_code": ba.account_code, "account_name": ba.account_name, "currency_code": ba.currency_code},
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(ba)
    return ba


def create_bank_statement(db: Session, payload: BankStatementCreateRequest, actor: CurrentUser) -> BankStatement:
    ba = db.execute(select(BankAccount).where(BankAccount.id == payload.bank_account_id)).scalar_one_or_none()
    if not ba or ba.entity_id != payload.entity_id:
        raise AppError("BANK_ACCOUNT_NOT_FOUND", "银行账户不存在或不属于当前主体", status_code=404)
    currencies = _get_currency_map(db)
    minor = currencies.get(ba.currency_code, 2)
    opening = quantize_money(payload.opening_balance, minor_unit=minor, field_name="opening_balance")
    closing = quantize_money(payload.closing_balance, minor_unit=minor, field_name="closing_balance")

    existing = db.execute(
        select(BankStatement).where(
            BankStatement.bank_account_id == ba.id,
            BankStatement.period_ym == payload.period_ym,
        )
    ).scalar_one_or_none()
    if existing:
        raise AppError("DUPLICATE_BANK_STATEMENT", f"该账户 {payload.period_ym} 月度对账单已存在", status_code=409)

    stmt = BankStatement(
        entity_id=payload.entity_id,
        bank_account_id=ba.id,
        period_ym=payload.period_ym,
        currency_code=ba.currency_code,
        opening_balance=opening,
        closing_balance=closing,
        evidence_file_id=payload.evidence_file_id,
        status="draft",
        note=payload.note.strip(),
        created_by=actor.id,
    )
    db.add(stmt)
    db.flush()
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="bank_statement.create",
        resource_type="bank_statement",
        resource_id=stmt.id,
        after_snapshot={
            "bank_account_id": ba.id,
            "period_ym": stmt.period_ym,
            "opening_balance": str(opening),
            "closing_balance": str(closing),
        },
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(stmt)
    return stmt


def update_bank_tx_dimensions(
    db: Session,
    tx_id: int,
    payload: BankTxDimensionsUpdateRequest,
    actor: CurrentUser,
) -> BankTransaction:
    tx = db.execute(select(BankTransaction).where(BankTransaction.id == tx_id).with_for_update()).scalar_one_or_none()
    if not tx:
        raise AppError("BANK_TX_NOT_FOUND", f"银行流水 ID {tx_id} 不存在", status_code=404)
    if tx.journal_entry_id:
        raise AppError("SOURCE_LOCKED", "流水已关联凭证，请先核对原凭证", status_code=409)
    if tx.claim_status != "unclaimed":
        raise AppError(
            "BANK_TX_DIMENSIONS_LOCKED",
            f"该流水已认领（{tx.claim_status}），归属维度不可修改；已过账凭证只能通过红冲处理",
            status_code=409,
        )
    # Hard lock check: financial processing dimensions are read-only once period is closed
    ledger_service.ensure_period_open(db, tx.entity_id, tx.tx_date)

    before = {
        "business_line_id": tx.business_line_id,
        "project_id": tx.project_id,
        "party_id": tx.party_id,
        "processing_memo": tx.processing_memo,
    }
    tx.business_line_id = payload.business_line_id
    tx.project_id = payload.project_id
    tx.party_id = payload.party_id
    tx.processing_memo = payload.processing_memo.strip()

    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="bank_tx.update_dimensions",
        resource_type="bank_transaction",
        resource_id=tx.id,
        before_snapshot=before,
        after_snapshot={
            "business_line_id": tx.business_line_id,
            "project_id": tx.project_id,
            "party_id": tx.party_id,
            "processing_memo": tx.processing_memo,
        },
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(tx)
    return tx


# ---------------------------------------------------------------------------
# Bank transaction accounting modes
#   subledger         -> settle AR/AP through SubledgerService (never re-recognizes revenue/expense)
#   direct            -> post to real accounts chosen by the accountant (draft + dual approval)
#   internal_transfer -> move cash between two bank accounts (never revenue/expense)
#   suspense          -> park in the suspense account until classified
# ---------------------------------------------------------------------------

ACCOUNTING_MODES = ("subledger", "direct", "internal_transfer", "suspense")


def _non_leaf_account_codes(db: Session) -> set[str]:
    """Account codes referenced as a parent by any account, i.e. NOT postable leaves."""
    rows = db.execute(select(Account.parent_code).where(Account.parent_code.is_not(None))).scalars().all()
    return {r for r in rows if r}


def _resolve_postable_account(db: Session, account_id: int) -> Account:
    """Load an account and enforce: exists, active, leaf-level. Never hardcodes codes."""
    acc = db.execute(select(Account).where(Account.id == account_id)).scalar_one_or_none()
    if not acc:
        raise AppError("ACCOUNT_NOT_FOUND", f"会计科目 ID {account_id} 不存在", status_code=404)
    if not acc.is_active:
        raise AppError("ACCOUNT_INACTIVE", f"会计科目 {acc.code} {acc.name} 已停用，禁止记账", status_code=409)
    if acc.code in _non_leaf_account_codes(db):
        raise AppError(
            "ACCOUNT_NOT_LEAF",
            f"会计科目 {acc.code} {acc.name} 不是末级科目，禁止记账；请选择其下属明细科目",
            status_code=409,
        )
    return acc


def _resolve_suspense_account(db: Session) -> Account:
    """Resolve the suspense account by category, never by a hardcoded code."""
    rows = (
        db.execute(
            select(Account).where(Account.category == "suspense", Account.is_active.is_(True)).order_by(Account.code)
        )
        .scalars()
        .all()
    )
    if not rows:
        raise AppError(
            "SUSPENSE_ACCOUNT_MISSING",
            "科目表中没有有效的暂挂类科目（category=suspense），无法暂挂",
            status_code=409,
        )
    if len(rows) > 1:
        codes = ", ".join(a.code for a in rows)
        raise AppError(
            "SUSPENSE_ACCOUNT_AMBIGUOUS",
            f"存在多个有效暂挂科目（{codes}），请停用多余科目后再暂挂",
            status_code=409,
        )
    return rows[0]


def _match_party_by_counterparty(db: Session, entity_id: int, counterparty_raw: str) -> Party | None:
    """Match the immutable bank counterparty text against the party master, exact name only."""
    name = (counterparty_raw or "").strip()
    if not name:
        return None
    return db.execute(
        select(Party).where(
            Party.name == name,
            Party.is_active.is_(True),
            (Party.entity_id == entity_id) | (Party.entity_id.is_(None)),
        )
    ).scalars().first()


def _validate_aux_dimensions(
    acc: Account,
    *,
    business_line_id: int | None,
    project_id: int | None,
    party_id: int | None,
    line_label: str,
) -> None:
    missing: list[str] = []
    if acc.requires_party and party_id is None:
        missing.append("往来单位")
    if acc.requires_business_line and business_line_id is None:
        missing.append("业务线")
    if acc.requires_project and project_id is None:
        missing.append("项目")
    if missing:
        raise AppError(
            "AUX_DIMENSION_REQUIRED",
            f"{line_label}科目 {acc.code} {acc.name} 要求辅助核算：{'、'.join(missing)} 未指定",
            status_code=400,
        )


def _prepare_allocations(
    db: Session,
    tx: BankTransaction,
    payload: BankTxClaimRequest,
    actor: CurrentUser,
) -> list[tuple[BankTxAllocation, Account]]:
    """Validate split lines and build allocation rows. Sum must equal the original amount exactly."""
    if not payload.allocations:
        raise AppError("ALLOCATION_REQUIRED", "直接科目记账必须至少指定一条会计科目分摊", status_code=400)

    currencies = _get_currency_map(db)
    minor = currencies.get(tx.currency_code, 2)
    tx_amount = quantize_money(tx.amount, minor_unit=minor, field_name="tx.amount")

    rows: list[tuple[BankTxAllocation, Account]] = []
    total = Decimal("0")
    for idx, line in enumerate(payload.allocations, start=1):
        label = f"第 {idx} 行"
        acc = _resolve_postable_account(db, line.account_id)
        amt = quantize_money(line.amount, minor_unit=minor, field_name="allocations.amount")
        if amt <= Decimal("0"):
            raise AppError("ALLOCATION_AMOUNT_POSITIVE", f"{label}分摊金额必须大于 0", status_code=400)

        bl_id = line.business_line_id if line.business_line_id is not None else payload.business_line_id
        proj_id = line.project_id if line.project_id is not None else payload.project_id
        party_id = line.party_id if line.party_id is not None else payload.party_id

        if party_id is None and acc.requires_party:
            matched = _match_party_by_counterparty(db, tx.entity_id, tx.counterparty_raw)
            if matched is None:
                raise AppError(
                    "PARTY_REQUIRED",
                    f"{label}科目 {acc.code} {acc.name} 要求往来辅助核算；原始交易对方"
                    f"「{tx.counterparty_raw or '空'}」未匹配到往来单位档案，请人工指定",
                    status_code=400,
                )
            party_id = matched.id

        _validate_aux_dimensions(
            acc,
            business_line_id=bl_id,
            project_id=proj_id,
            party_id=party_id,
            line_label=label,
        )

        total += amt
        rows.append(
            (
                BankTxAllocation(
                    bank_tx_id=tx.id,
                    line_no=idx,
                    account_id=acc.id,
                    amount=amt,
                    business_line_id=bl_id,
                    project_id=proj_id,
                    party_id=party_id,
                    memo=line.memo.strip(),
                    created_by=actor.id,
                ),
                acc,
            )
        )

    if total != tx_amount:
        raise AppError(
            "ALLOCATION_SUM_MISMATCH",
            f"分摊金额合计 {total} 与银行流水原始金额 {tx_amount} 不一致，禁止记账",
            status_code=400,
        )
    return rows


def _direct_journal_lines(
    *,
    tx: BankTransaction,
    cash_account_id: int,
    allocations: list[tuple[BankTxAllocation, Account]],
    rate: Decimal,
    amount: Decimal,
) -> list[JournalLineIn]:
    """Bank receipt: Dr cash / Cr accounts. Bank payment: Dr accounts / Cr cash."""
    is_in = tx.direction == "in"
    lines: list[JournalLineIn] = [
        JournalLineIn(
            account_id=cash_account_id,
            business_line_id=tx.business_line_id,
            project_id=tx.project_id,
            party_id=None,
            memo=f"银行流水 {tx.source_key}",
            currency_code=tx.currency_code,
            orig_debit=amount if is_in else Decimal("0"),
            orig_credit=Decimal("0") if is_in else amount,
            exchange_rate=rate,
            rate_date=tx.tx_date,
        )
    ]
    for alloc, acc in allocations:
        lines.append(
            JournalLineIn(
                account_id=acc.id,
                business_line_id=alloc.business_line_id,
                project_id=alloc.project_id,
                party_id=alloc.party_id,
                memo=alloc.memo or f"{tx.source_key} {acc.code} {acc.name}",
                currency_code=tx.currency_code,
                orig_debit=Decimal("0") if is_in else alloc.amount,
                orig_credit=alloc.amount if is_in else Decimal("0"),
                exchange_rate=rate,
                rate_date=tx.tx_date,
            )
        )
    return lines


def _register_bank_tx_approval(
    db: Session,
    *,
    tx: BankTransaction,
    approval_type: str,
    request_note: str,
    payload_json: dict[str, Any],
    actor: CurrentUser,
) -> ApprovalRequest:
    return ledger_service.create_approval_request(
        db,
        entity_id=tx.entity_id,
        approval_type=approval_type,
        target_type="bank_transaction",
        target_id=str(tx.id),
        request_note=request_note,
        payload_json=payload_json,
        actor=actor,
        commit=False,
    )


def list_postable_accounts(db: Session, category: str | None = None) -> list[dict[str, Any]]:
    """Active leaf-level accounts of the shared chart of accounts, safe to offer for direct posting."""
    non_leaf = _non_leaf_account_codes(db)
    stmt = select(Account).where(Account.is_active.is_(True)).order_by(Account.code)
    if category:
        stmt = stmt.where(Account.category == category)
    rows = db.execute(stmt).scalars().all()
    return [
        {
            "id": a.id,
            "code": a.code,
            "name": a.name,
            "category": a.category,
            "normal_side": a.normal_side,
            "requires_party": a.requires_party,
            "requires_business_line": a.requires_business_line,
            "requires_project": a.requires_project,
        }
        for a in rows
        if a.code not in non_leaf
    ]


def claim_bank_transaction(
    db: Session,
    tx_id: int,
    payload: BankTxClaimRequest,
    actor: CurrentUser,
) -> dict[str, Any]:
    """Claim a bank transaction under one of four accounting modes.

    subledger         -> settle AR/AP via SubledgerService; never re-recognizes revenue or expense.
    direct            -> post to accountant-chosen real accounts as a DRAFT entry, then dual approval.
    internal_transfer -> move cash between two bank accounts; never revenue or expense.
    suspense          -> park in the suspense account until classified (reclassify later).

    Every mode writes an idempotency key, and no mode posts a final entry without dual approval
    except suspense parking (which recognizes neither revenue nor expense).
    """
    tx = db.execute(select(BankTransaction).where(BankTransaction.id == tx_id).with_for_update()).scalar_one_or_none()
    if not tx:
        raise AppError("BANK_TX_NOT_FOUND", f"银行流水 ID {tx_id} 不存在", status_code=404)
    if tx.claim_status != "unclaimed":
        raise AppError("BANK_TX_ALREADY_CLAIMED", f"该银行流水当前状态为 {tx.claim_status}，不可重复认领", status_code=409)
    if tx.journal_entry_id:
        raise AppError("SOURCE_LOCKED", "流水已关联凭证，请先核对原凭证", status_code=409)

    mode = payload.resolved_mode
    if mode not in ACCOUNTING_MODES:
        raise AppError("ACCOUNTING_MODE_INVALID", f"不支持的核算方式: {mode}", status_code=400)

    entity, base_minor = _get_entity_and_minor(db, tx.entity_id)
    ledger_service.ensure_period_open(db, tx.entity_id, tx.tx_date)
    ba = db.execute(select(BankAccount).where(BankAccount.id == tx.bank_account_id)).scalar_one()

    if tx.currency_code != "CNY" or ba.currency_code != "CNY" or entity.base_currency != "CNY":
        raise AppError("CNY_REQUIRED", "仅支持人民币银行流水和账户", status_code=400)
    original_party_id = tx.party_id
    original_dimensions = {"business_line_id": tx.business_line_id, "project_id": tx.project_id,
                           "processing_memo": tx.processing_memo}
    if payload.business_line_id is not None:
        tx.business_line_id = payload.business_line_id
    if payload.project_id is not None:
        tx.project_id = payload.project_id
    if payload.party_id is not None:
        tx.party_id = payload.party_id
    if payload.note.strip():
        tx.processing_memo = payload.note.strip()
    tx.accounting_mode = mode

    currencies = _get_currency_map(db)
    orig_minor = currencies.get(tx.currency_code, 2)
    amt = quantize_money(tx.amount, minor_unit=orig_minor)
    rate = quantize_rate(payload.settlement_rate)
    if tx.currency_code == entity.base_currency and rate != Decimal("1.00000000"):
        raise AppError("BASE_CURRENCY_RATE_INVALID", f"本位币({tx.currency_code})汇率必须为 1.00000000", status_code=400)
    is_in = tx.direction == "in"

    if mode == "direct":
        allocations = _prepare_allocations(db, tx, payload, actor)
        je = ledger_service.create_journal_entry(
            db,
            JournalEntryCreateRequest(
                entity_id=tx.entity_id,
                entry_date=tx.tx_date,
                entry_type="auto",
                description=f"银行流水直接科目记账({tx.source_key}) - {tx.raw_summary}"[:400],
                source_type="bank_tx_direct",
                source_id=str(tx.id),
                idempotency_key=f"bank_direct:{tx.id}",
                evidence_file_id=tx.evidence_file_id,
                lines=_direct_journal_lines(
                    tx=tx,
                    cash_account_id=ba.gl_account_id,
                    allocations=allocations,
                    rate=rate,
                    amount=amt,
                ),
            ),
            actor,
            auto_post=False,
            commit=False,
        )
        for alloc, _acc in allocations:
            alloc.journal_entry_id = je.id
            db.add(alloc)
        tx.claim_status = "pending_approval"
        tx.journal_entry_id = je.id
        req = _register_bank_tx_approval(
            db,
            tx=tx,
            approval_type="bank_tx_direct",
            request_note=payload.note.strip() or f"银行流水 {tx.source_key} 直接科目记账（草稿凭证 {je.entry_no}）",
            payload_json={
                "bank_tx_id": tx.id,
                "source_key": tx.source_key,
                "journal_entry_id": je.id,
                "journal_entry_no": je.entry_no,
                "amount": str(amt),
                "currency_code": tx.currency_code,
            },
            actor=actor,
        )
        write_audit_log(
            db,
            actor_user_id=actor.id,
            actor_username=actor.username,
            action="bank_tx.claim_direct",
            resource_type="bank_transaction",
            resource_id=tx.id,
            after_snapshot={
                "accounting_mode": mode,
                "journal_entry_id": je.id,
                "approval_request_id": req.id,
                "allocation_count": len(allocations),
            },
            ip_address=actor.ip_address,
        )
        db.commit()
        db.refresh(req)
        if payload.auto_approve and ledger_service.can_owner_self_approve(actor):
            req = ledger_service.approve_request(db, req.id, "老板单人直通自动确认", actor)
            db.refresh(tx)
        return {
            "status": tx.claim_status,
            "accounting_mode": mode,
            "bank_transaction_id": tx.id,
            "journal_entry_id": je.id,
            "journal_entry_no": je.entry_no,
            "approval_request_id": req.id,
            "approval_request_no": req.request_no,
        }

    if mode == "internal_transfer":
        if not payload.counter_bank_account_id:
            raise AppError("COUNTER_BANK_ACCOUNT_REQUIRED", "内部银行转账必须选择对方银行账户", status_code=400)
        if payload.counter_bank_account_id == tx.bank_account_id:
            raise AppError("COUNTER_BANK_ACCOUNT_SAME", "对方银行账户不能与本笔流水所在账户相同", status_code=409)
        counter = db.execute(
            select(BankAccount).where(BankAccount.id == payload.counter_bank_account_id)
        ).scalar_one_or_none()
        if not counter or counter.entity_id != tx.entity_id:
            raise AppError("COUNTER_BANK_ACCOUNT_NOT_FOUND", "对方银行账户不存在或不属于当前主体", status_code=404)
        if counter.currency_code != tx.currency_code:
            raise AppError(
                "CURRENCY_MISMATCH",
                f"内部转账要求同币种：本笔 {tx.currency_code}，对方账户 {counter.currency_code}",
                status_code=409,
            )
        counter_acc = db.execute(select(Account).where(Account.id == counter.gl_account_id)).scalar_one()
        cash_acc = db.execute(select(Account).where(Account.id == ba.gl_account_id)).scalar_one()
        for acc in (cash_acc, counter_acc):
            if acc.category != "asset":
                raise AppError(
                    "INTERNAL_TRANSFER_NOT_ASSET",
                    f"内部转账双方科目必须是资产类；科目 {acc.code} {acc.name} 类别为 {acc.category}，"
                    "禁止产生营业收入或营业费用",
                    status_code=409,
                )
        # Out of this account -> Dr counter / Cr cash; into this account -> Dr cash / Cr counter
        debit_acc_id = counter_acc.id if not is_in else cash_acc.id
        credit_acc_id = cash_acc.id if not is_in else counter_acc.id
        je = ledger_service.create_journal_entry(
            db,
            JournalEntryCreateRequest(
                entity_id=tx.entity_id,
                entry_date=tx.tx_date,
                entry_type="auto",
                description=f"内部银行转账({tx.source_key}) {ba.account_code} → {counter.account_code}"[:400],
                source_type="bank_tx_internal_transfer",
                source_id=str(tx.id),
                idempotency_key=f"bank_transfer:{tx.id}",
                evidence_file_id=tx.evidence_file_id,
                lines=[
                    JournalLineIn(
                        account_id=debit_acc_id,
                        business_line_id=tx.business_line_id,
                        project_id=tx.project_id,
                        party_id=None,
                        memo=f"内部转账 {tx.source_key}",
                        currency_code=tx.currency_code,
                        orig_debit=amt,
                        orig_credit=Decimal("0"),
                        exchange_rate=rate,
                        rate_date=tx.tx_date,
                    ),
                    JournalLineIn(
                        account_id=credit_acc_id,
                        business_line_id=tx.business_line_id,
                        project_id=tx.project_id,
                        party_id=None,
                        memo=f"内部转账 {tx.source_key}",
                        currency_code=tx.currency_code,
                        orig_debit=Decimal("0"),
                        orig_credit=amt,
                        exchange_rate=rate,
                        rate_date=tx.tx_date,
                    ),
                ],
            ),
            actor,
            auto_post=False,
            commit=False,
        )
        tx.claim_status = "pending_approval"
        tx.counter_bank_account_id = counter.id
        tx.journal_entry_id = je.id
        req = _register_bank_tx_approval(
            db,
            tx=tx,
            approval_type="bank_tx_transfer",
            request_note=payload.note.strip()
            or f"内部银行转账 {tx.source_key}：{ba.account_code} → {counter.account_code}（草稿凭证 {je.entry_no}）",
            payload_json={
                "bank_tx_id": tx.id,
                "source_key": tx.source_key,
                "journal_entry_id": je.id,
                "journal_entry_no": je.entry_no,
                "counter_bank_account_id": counter.id,
                "amount": str(amt),
                "currency_code": tx.currency_code,
            },
            actor=actor,
        )
        write_audit_log(
            db,
            actor_user_id=actor.id,
            actor_username=actor.username,
            action="bank_tx.claim_internal_transfer",
            resource_type="bank_transaction",
            resource_id=tx.id,
            after_snapshot={
                "accounting_mode": mode,
                "journal_entry_id": je.id,
                "counter_bank_account_id": counter.id,
                "approval_request_id": req.id,
            },
            ip_address=actor.ip_address,
        )
        db.commit()
        db.refresh(req)
        if payload.auto_approve and ledger_service.can_owner_self_approve(actor):
            req = ledger_service.approve_request(db, req.id, "老板单人直通自动确认", actor)
            db.refresh(tx)
        return {
            "status": tx.claim_status,
            "accounting_mode": mode,
            "bank_transaction_id": tx.id,
            "journal_entry_id": je.id,
            "journal_entry_no": je.entry_no,
            "approval_request_id": req.id,
            "approval_request_no": req.request_no,
        }

    if mode == "suspense":
        # Park in the suspense account ONLY — never direct revenue/expense
        suspense_acc = _resolve_suspense_account(db)
        je = ledger_service.create_journal_entry(
            db,
            JournalEntryCreateRequest(
                entity_id=tx.entity_id,
                entry_date=tx.tx_date,
                entry_type="auto",
                description=f"银行流水暂挂待分类({tx.source_key}) - {tx.raw_summary}"[:400],
                source_type="bank_tx_suspense",
                source_id=str(tx.id),
                idempotency_key=f"bank_suspense:{tx.id}",
                evidence_file_id=tx.evidence_file_id,
                lines=[
                    JournalLineIn(
                        account_id=ba.gl_account_id if is_in else suspense_acc.id,
                        business_line_id=tx.business_line_id,
                        project_id=tx.project_id,
                        party_id=tx.party_id,
                        memo=f"银行流水 {tx.source_key}",
                        currency_code=tx.currency_code,
                        orig_debit=amt,
                        orig_credit=Decimal("0"),
                        exchange_rate=rate,
                        rate_date=tx.tx_date,
                    ),
                    JournalLineIn(
                        account_id=suspense_acc.id if is_in else ba.gl_account_id,
                        business_line_id=tx.business_line_id,
                        project_id=tx.project_id,
                        party_id=tx.party_id,
                        memo=f"待分类资金往来 {tx.source_key}",
                        currency_code=tx.currency_code,
                        orig_debit=Decimal("0"),
                        orig_credit=amt,
                        exchange_rate=rate,
                        rate_date=tx.tx_date,
                    ),
                ],
            ),
            actor,
            auto_post=True,
            commit=False,
        )
        tx.claim_status = "claimed_suspense"
        tx.journal_entry_id = je.id
        tx.claimed_by = actor.id
        tx.claimed_at = datetime.now(timezone.utc)
        write_audit_log(
            db,
            actor_user_id=actor.id,
            actor_username=actor.username,
            action="bank_tx.claim_suspense",
            resource_type="bank_transaction",
            resource_id=tx.id,
            after_snapshot={"claim_status": tx.claim_status, "journal_entry_id": je.id},
            ip_address=actor.ip_address,
        )
        db.commit()
        db.refresh(tx)
        return {
            "status": "claimed_suspense",
            "accounting_mode": mode,
            "bank_transaction_id": tx.id,
            "journal_entry_id": je.id,
        }

    # mode == "subledger" -> Dual-person approval required (`bank_settlement`)
    if not payload.subledger_item_id:
        raise AppError("SUBLEDGER_ITEM_REQUIRED", "核销应收/应付认领必须指定往来子账 ID (subledger_item_id)", status_code=400)

    sl = db.execute(select(SubledgerItem).where(SubledgerItem.id == payload.subledger_item_id).with_for_update()).scalar_one_or_none()
    if not sl or sl.entity_id != tx.entity_id:
        raise AppError("SUBLEDGER_NOT_FOUND", "目标往来子账不存在或不属于当前主体", status_code=404)
    if sl.status not in {"open", "partial"}:
        raise AppError("SUBLEDGER_NOT_SETTLEABLE", f"往来项 {sl.item_no} 当前状态不可核销", status_code=409)
    if sl.currency_code != tx.currency_code:
        raise AppError("CURRENCY_MISMATCH", f"银行流水币种({tx.currency_code})与往来子账币种({sl.currency_code})不一致", status_code=409)

    allowed_in = {"ar", "advance_in"}
    allowed_out = {"ap", "employee_ap", "advance_out"}
    if tx.direction == "in" and sl.item_type not in allowed_in:
        raise AppError("BANK_DIRECTION_MISMATCH", "银行收入流水仅可核销应收账款(ar)或预收账款(advance_in)", status_code=409)
    if tx.direction == "out" and sl.item_type not in allowed_out:
        raise AppError("BANK_DIRECTION_MISMATCH", "银行支出流水仅可核销应付账款(ap/employee_ap)或预付账款(advance_out)", status_code=409)

    if tx.party_id is not None and tx.party_id != sl.party_id:
        raise AppError("BANK_PARTY_MISMATCH", "流水往来单位与待核销对象不一致", status_code=409)
    if sl.source_type == "input_expense":
        from app.modules.business_bridge.invoice_drafts import validate_payment
        if original_party_id not in (None, sl.party_id) or original_dimensions["business_line_id"] not in (None, sl.business_line_id):
            raise AppError("AP_DIMENSION_CONFLICT", "原流水单位或业务归属冲突，请先核对", status_code=409)
        validate_payment(db, sl, tx)
    reserved = db.scalar(select(func.sum(BankTransaction.amount)).where(
        BankTransaction.entity_id == sl.entity_id,
        BankTransaction.claimed_subledger_item_id == sl.id,
        BankTransaction.claim_status == "pending_approval")) or Decimal(0)
    remaining = sl.orig_amount - sl.settled_orig_amount - reserved
    if tx.amount > remaining:
        raise AppError(
            "OVER_SETTLEMENT_BLOCKED",
            f"银行流水金额 {tx.amount} 超过往来子账未核销余额 {remaining}",
            status_code=409,
        )

    settle_rate = quantize_rate(payload.settlement_rate)
    if tx.currency_code == entity.base_currency and settle_rate != Decimal("1.00000000"):
        raise AppError("BASE_CURRENCY_RATE_INVALID", f"本位币({tx.currency_code})核销汇率必须为 1.00000000", status_code=400)

    tx.claim_status = "pending_approval"
    tx.claimed_subledger_item_id = sl.id
    tx.party_id = tx.party_id or sl.party_id
    req = ledger_service.create_approval_request(
        db,
        entity_id=tx.entity_id,
        approval_type="bank_settlement",
        target_type="bank_transaction",
        target_id=str(tx.id),
        request_note=payload.note.strip() or f"银行流水 {tx.source_key} 认领核销 {sl.item_no}",
        payload_json={
            "bank_tx_id": tx.id,
            "source_key": tx.source_key,
            "tx_date": tx.tx_date.isoformat(),
            "amount": str(tx.amount),
            "currency_code": tx.currency_code,
            "subledger_item_id": sl.id,
            "subledger_item_no": sl.item_no,
            "original_party_id": original_party_id,
            "original_dimensions": original_dimensions,
            "settlement_rate": str(settle_rate),
            "cash_account_id": ba.gl_account_id,
        },
        actor=actor,
        commit=False,
    )
    db.commit()
    db.refresh(req)
    if payload.auto_approve and ledger_service.can_owner_self_approve(actor):
        req = ledger_service.approve_request(db, req.id, "老板单人直通自动确认", actor)
        db.refresh(tx)
    return {
        "status": tx.claim_status,
        "accounting_mode": mode,
        "bank_transaction_id": tx.id,
        "approval_request_id": req.id,
        "approval_request_no": req.request_no,
    }


def reclassify_bank_transaction(
    db: Session,
    tx_id: int,
    payload: BankTxReclassifyRequest,
    actor: CurrentUser,
) -> dict[str, Any]:
    """Move a transaction parked in the suspense account into real accounts.

    The original parking entry stays posted and untouched; a new draft entry reverses the suspense leg
    and posts to the chosen accounts. Only after dual approval is it posted.
    """
    tx = db.execute(select(BankTransaction).where(BankTransaction.id == tx_id).with_for_update()).scalar_one_or_none()
    if not tx:
        raise AppError("BANK_TX_NOT_FOUND", f"银行流水 ID {tx_id} 不存在", status_code=404)
    if tx.claim_status != "claimed_suspense":
        raise AppError(
            "RECLASSIFY_NOT_ALLOWED",
            f"仅暂挂待分类（claimed_suspense）的流水可重新分类，当前状态 {tx.claim_status}",
            status_code=409,
        )
    from app.modules.ledger.models import JournalEntry as _JournalEntry

    orig_je_status = (
        db.scalar(select(_JournalEntry.status).where(_JournalEntry.id == tx.journal_entry_id))
        if tx.journal_entry_id is not None
        else None
    )
    if orig_je_status != "posted":
        raise AppError(
            "SUSPENSE_JOURNAL_NOT_POSTED",
            f"原暂挂凭证未处于已过账状态（当前：{orig_je_status or '缺失'}），无法执行暂挂重分类",
            status_code=409,
        )
    entity, base_minor = _get_entity_and_minor(db, tx.entity_id)
    ledger_service.ensure_period_open(db, tx.entity_id, tx.tx_date)
    db.execute(select(BankAccount.id).where(BankAccount.id == tx.bank_account_id)).scalar_one()
    suspense_acc = _resolve_suspense_account(db)

    currencies = _get_currency_map(db)
    minor = currencies.get(tx.currency_code, 2)
    amt = quantize_money(tx.amount, minor_unit=minor, field_name="tx.amount")
    rate = Decimal("1.00000000")
    is_in = tx.direction == "in"

    claim_like = BankTxClaimRequest(
        accounting_mode="direct",
        allocations=payload.allocations,
        business_line_id=tx.business_line_id,
        project_id=tx.project_id,
        party_id=tx.party_id,
        note=payload.note,
    )
    allocations = _prepare_allocations(db, tx, claim_like, actor)

    # Parking entry was: in -> Dr cash / Cr suspense ; out -> Dr suspense / Cr cash.
    # Reclassification therefore: in -> Dr suspense / Cr target ; out -> Dr target / Cr suspense.
    lines: list[JournalLineIn] = [
        JournalLineIn(
            account_id=suspense_acc.id,
            business_line_id=tx.business_line_id,
            project_id=tx.project_id,
            party_id=None,
            memo=f"暂挂转出 {tx.source_key}",
            currency_code=tx.currency_code,
            orig_debit=amt if is_in else Decimal("0"),
            orig_credit=Decimal("0") if is_in else amt,
            exchange_rate=rate,
            rate_date=tx.tx_date,
        )
    ]
    for alloc, acc in allocations:
        lines.append(
            JournalLineIn(
                account_id=acc.id,
                business_line_id=alloc.business_line_id,
                project_id=alloc.project_id,
                party_id=alloc.party_id,
                memo=alloc.memo or f"{tx.source_key} 重分类 {acc.code} {acc.name}",
                currency_code=tx.currency_code,
                orig_debit=Decimal("0") if is_in else alloc.amount,
                orig_credit=alloc.amount if is_in else Decimal("0"),
                exchange_rate=rate,
                rate_date=tx.tx_date,
            )
        )

    je = ledger_service.create_journal_entry(
        db,
        JournalEntryCreateRequest(
            entity_id=tx.entity_id,
            entry_date=tx.tx_date,
            entry_type="auto",
            description=f"暂挂重新分类({tx.source_key}) - {tx.raw_summary}"[:400],
            source_type="bank_tx_reclassify",
            source_id=str(tx.id),
            idempotency_key=f"bank_reclass:{tx.id}",
            evidence_file_id=tx.evidence_file_id,
            lines=lines,
        ),
        actor,
        auto_post=False,
        commit=False,
    )
    for alloc, _acc in allocations:
        alloc.journal_entry_id = je.id
        db.add(alloc)
    parking_entry_id = tx.journal_entry_id
    tx.claim_status = "pending_approval"
    tx.journal_entry_id = je.id
    req = _register_bank_tx_approval(
        db,
        tx=tx,
        approval_type="bank_tx_reclass",
        request_note=payload.note.strip() or f"银行流水 {tx.source_key} 暂挂重新分类（草稿凭证 {je.entry_no}）",
        payload_json={
            "bank_tx_id": tx.id,
            "source_key": tx.source_key,
            "journal_entry_id": je.id,
            "journal_entry_no": je.entry_no,
            "amount": str(amt),
            "currency_code": tx.currency_code,
            "restore_status": "claimed_suspense",
            "restore_journal_entry_id": parking_entry_id,
        },
        actor=actor,
    )
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="bank_tx.reclassify",
        resource_type="bank_transaction",
        resource_id=tx.id,
        after_snapshot={
            "journal_entry_id": je.id,
            "approval_request_id": req.id,
            "allocation_count": len(allocations),
        },
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(req)
    if payload.auto_approve and ledger_service.can_owner_self_approve(actor):
        req = ledger_service.approve_request(db, req.id, "老板单人直通自动确认", actor)
        db.refresh(tx)
    return {
        "status": tx.claim_status,
        "accounting_mode": "direct",
        "bank_transaction_id": tx.id,
        "journal_entry_id": je.id,
        "journal_entry_no": je.entry_no,
        "approval_request_id": req.id,
        "approval_request_no": req.request_no,
    }


def _post_bank_tx_draft(db: Session, tx: BankTransaction, req: ApprovalRequest, actor: CurrentUser) -> None:
    """Shared approve path for direct / internal_transfer / reclassify: post the draft entry."""
    p = req.payload_json or {}
    je_id = int(p["journal_entry_id"])
    if tx.claim_status != "pending_approval" or tx.journal_entry_id != je_id:
        raise AppError("BANK_DRAFT_CHANGED", "银行流水与待审批凭证不一致", status_code=409)
    ledger_service.post_journal_entry_direct(db, je_id, actor, commit=False)
    tx.claim_status = "claimed_direct" if tx.accounting_mode != "internal_transfer" else "claimed_transfer"
    tx.journal_entry_id = je_id
    tx.claimed_by = actor.id
    tx.claimed_at = datetime.now(timezone.utc)
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="bank_tx.draft_posted",
        resource_type="bank_transaction",
        resource_id=tx.id,
        after_snapshot={"claim_status": tx.claim_status, "journal_entry_id": je_id},
        ip_address=actor.ip_address,
    )


def _discard_bank_tx_draft(db: Session, tx: BankTransaction, req: ApprovalRequest, actor: CurrentUser) -> None:
    """Shared reject path: leave NO posted entry behind, return the transaction to its prior state."""
    p = req.payload_json or {}
    je_id = int(p["journal_entry_id"])
    db.execute(
        BankTxAllocation.__table__.delete().where(
            BankTxAllocation.bank_tx_id == tx.id, BankTxAllocation.journal_entry_id == je_id
        )
    )
    # Reclassification rejects fall back to the still-posted parking entry; fresh claims go back to unclaimed.
    # The reference MUST be released before the draft entry is deleted, otherwise the FK from
    # bank_transactions.journal_entry_id blocks the delete.
    tx.claim_status = str(p.get("restore_status") or "unclaimed")
    restore_je = p.get("restore_journal_entry_id")
    tx.journal_entry_id = int(restore_je) if restore_je else None
    tx.counter_bank_account_id = None
    if not restore_je:
        tx.accounting_mode = None
    db.flush()
    ledger_service.delete_draft_journal_entry(db, je_id, actor, commit=False)
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="bank_tx.draft_discarded",
        resource_type="bank_transaction",
        resource_id=tx.id,
        after_snapshot={
            "claim_status": tx.claim_status,
            "discarded_journal_entry_id": je_id,
            "restored_journal_entry_id": tx.journal_entry_id,
        },
        ip_address=actor.ip_address,
    )


def _make_draft_handlers(approval_type: str) -> tuple[Any, Any]:
    def on_approve(db: Session, req: ApprovalRequest, actor: CurrentUser) -> None:
        tx = db.execute(select(BankTransaction).where(BankTransaction.id == int(req.target_id)).with_for_update()).scalar_one_or_none()
        if not tx:
            raise AppError("BANK_TX_NOT_FOUND", "关联银行流水不存在", status_code=404)
        _post_bank_tx_draft(db, tx, req, actor)

    def on_reject(db: Session, req: ApprovalRequest, actor: CurrentUser) -> None:
        tx = db.execute(select(BankTransaction).where(BankTransaction.id == int(req.target_id)).with_for_update()).scalar_one_or_none()
        if not tx:
            return
        _discard_bank_tx_draft(db, tx, req, actor)

    return on_approve, on_reject


def _on_approve_bank_settlement(db: Session, req: ApprovalRequest, actor: CurrentUser) -> None:
    tx = db.execute(select(BankTransaction).where(BankTransaction.id == int(req.target_id)).with_for_update()).scalar_one_or_none()
    if not tx:
        raise AppError("BANK_TX_NOT_FOUND", "关联银行流水不存在", status_code=404)
    p = req.payload_json or {}
    sl_id = int(p["subledger_item_id"])
    settle_rate = parse_decimal(p.get("settlement_rate", "1.00000000"))
    cash_acc_id = int(p["cash_account_id"])

    sl = db.get(SubledgerItem, sl_id, with_for_update=True)
    if (tx.claim_status != "pending_approval" or tx.claimed_subledger_item_id != sl_id
            or tx.subledger_settlement_id or tx.accounting_mode != "subledger"
            or tx.entity_id != req.entity_id or not sl or sl.entity_id != tx.entity_id
            or tx.currency_code != sl.currency_code or tx.currency_code != p["currency_code"]
            or tx.amount != Decimal(p["amount"]) or tx.tx_date.isoformat() != p["tx_date"]
            or (tx.party_id is not None and tx.party_id != sl.party_id)):
        raise AppError("BANK_SETTLEMENT_CHANGED", "核销申请与当前流水状态不一致", status_code=409)
    if sl.source_type == "input_expense":
        from app.modules.business_bridge.invoice_drafts import validate_payment
        validate_payment(db, sl, tx)
    settlement = ledger_service.settle_subledger_item(
        db,
        item_id=sl_id,
        approved_bank_tx=tx,
        payload=SubledgerSettleRequest(
            settlement_date=tx.tx_date,
            settled_orig_amount=tx.amount,
            settlement_rate=settle_rate,
            cash_account_id=cash_acc_id,
            memo=f"银行流水 {tx.source_key} 审批核销",
        ),
        actor=actor,
        commit=False,
    )
    tx.claim_status = "claimed_subledger"
    tx.subledger_settlement_id = settlement.id
    tx.journal_entry_id = settlement.journal_entry_id
    tx.claimed_by = actor.id
    tx.claimed_at = datetime.now(timezone.utc)


def _on_reject_bank_settlement(db: Session, req: ApprovalRequest, actor: CurrentUser) -> None:
    tx = db.execute(select(BankTransaction).where(BankTransaction.id == int(req.target_id)).with_for_update()).scalar_one_or_none()
    if tx and tx.claim_status == "pending_approval" and tx.claimed_subledger_item_id == req.payload_json.get("subledger_item_id"):
        tx.claim_status = "unclaimed"
        tx.claimed_subledger_item_id = None
        tx.accounting_mode = None
        tx.party_id = req.payload_json.get("original_party_id", tx.party_id)
        original = req.payload_json.get("original_dimensions", {})
        tx.project_id = original.get("project_id", tx.project_id)
        tx.business_line_id = original.get("business_line_id", tx.business_line_id)
        tx.processing_memo = original.get("processing_memo", tx.processing_memo)


# ---------------------------------------------------------------------------
# Invoices (Strict Input / Output Isolation)
# ---------------------------------------------------------------------------

def create_invoice(
    db: Session,
    *,
    direction: str,
    payload: InvoiceCreateRequest,
    actor: CurrentUser,
    commit: bool = True,
    import_context: tuple[Entity, int, dict[str, int]] | None = None,
) -> Invoice:
    if direction not in {"input", "output"}:
        raise AppError("INVOICE_DIRECTION_ISOLATED", f"无效发票方向: {direction}", status_code=400)

    if import_context is None:
        entity, base_minor = _get_entity_and_minor(db, payload.entity_id)
        currencies = _get_currency_map(db)
    else:
        entity, base_minor, currencies = import_context
        if entity.id != payload.entity_id:
            raise AppError("ENTITY_MISMATCH", "发票主体与导入主体不一致", status_code=409)
    curr = payload.currency_code.strip().upper()
    if curr != "CNY":
        raise AppError("CNY_REQUIRED", "仅支持人民币 CNY", status_code=400)
    if curr not in currencies:
        raise AppError("INVALID_CURRENCY", f"币种代码无效: {curr}", status_code=400)
    orig_minor = currencies[curr]

    rate = quantize_rate(payload.exchange_rate, field_name="exchange_rate")
    if curr == entity.base_currency and rate != Decimal("1.00000000"):
        raise AppError("BASE_CURRENCY_RATE_INVALID", f"本位币({curr})汇率必须为 1.00000000", status_code=400)

    if import_context is None:
        closed_period = db.execute(
            select(AccountingPeriod.id).where(
                AccountingPeriod.entity_id == entity.id,
                AccountingPeriod.period_ym == payload.issue_date.strftime("%Y-%m"),
                AccountingPeriod.status == "closed",
            ).limit(1)
        ).first()
        if closed_period is not None:
            raise AppError(
                "PERIOD_CLOSED",
                f"会计期间 {payload.issue_date.strftime('%Y-%m')} 已关账，禁止手工补录该期间发票",
                status_code=409,
            )

    inv_no = payload.invoice_no.strip()
    dup = db.execute(
        select(Invoice).where(
            Invoice.entity_id == entity.id,
            Invoice.direction == direction,
            Invoice.invoice_no == inv_no,
        )
    ).scalar_one_or_none()
    if dup:
        raise AppError("DUPLICATE_INVOICE_NO", f"该方向下发票号码 {inv_no} 已存在", status_code=409)

    zero = quantize_money("0", minor_unit=orig_minor)
    tot_excl = zero
    tot_tax = zero
    built_lines: list[InvoiceLine] = []
    for idx, ln in enumerate(payload.lines, start=1):
        tr = quantize_tax_rate(ln.tax_rate, field_name="tax_rate")
        if tr < Decimal("0") or tr > Decimal("1"):
            raise AppError("INVALID_TAX_RATE", f"第 {idx} 行税率超出 [0, 1] 范围", status_code=400)
        excl = quantize_money(ln.amount_excl_tax, minor_unit=orig_minor, field_name="amount_excl_tax")
        tax = quantize_money(ln.tax_amount, minor_unit=orig_minor, field_name="tax_amount")
        if import_context is None and ln.tax_treatment in ("zero_rate", "exempt", "non_taxable") and tax != zero:
            raise AppError("ZERO_TAX_MUST_BE_ZERO", f"第 {idx} 行免税/不征税/零税率明细税额必须为 0.00", status_code=422)
        line_total = quantize_money(excl + tax, minor_unit=orig_minor)
        tot_excl += excl
        tot_tax += tax
        built_lines.append(
            InvoiceLine(
                line_no=idx,
                item_name=ln.item_name.strip() or "默认应税明细",
                spec=(ln.spec or None),
                unit=(ln.unit or None),
                quantity=ln.quantity,
                unit_price=ln.unit_price,
                tax_rate=tr,
                tax_treatment=ln.tax_treatment,
                amount_excl_tax=excl,
                tax_amount=tax,
                total_amount=line_total,
            )
        )
    tot_amt = quantize_money(tot_excl + tot_tax, minor_unit=orig_minor)

    if payload.is_red:
        if tot_amt >= Decimal("0"):
            raise AppError("RED_INVOICE_MUST_BE_NEGATIVE", "红字发票价税合计必须小于 0", status_code=400)
    else:
        if tot_amt <= Decimal("0"):
            raise AppError("BLUE_INVOICE_MUST_BE_POSITIVE", "蓝字发票价税合计必须大于 0", status_code=400)

    orig_inv_id: int | None = None
    orig_inv_no: str | None = None
    bl_id = payload.business_line_id
    proj_id = payload.project_id
    party_id = payload.party_id
    counterparty_name = payload.counterparty_name.strip()

    if payload.original_invoice_id is not None:
        if not payload.is_red:
            raise AppError("BLUE_CANNOT_LINK_ORIGINAL", "仅红字发票可关联被红冲原蓝字发票", status_code=400)
        orig = db.execute(select(Invoice).where(Invoice.id == payload.original_invoice_id).with_for_update()).scalar_one_or_none()
        if not orig or orig.entity_id != entity.id:
            raise AppError("ORIGINAL_INVOICE_NOT_FOUND", "被红冲原蓝字发票不存在", status_code=404)
        if orig.direction != direction:
            raise AppError(
                "INVOICE_DIRECTION_ISOLATED",
                f"进销项强隔离拦截：原发票方向为 {orig.direction}，禁止跨方向红冲为 {direction}",
                status_code=409,
            )
        if orig.is_red:
            raise AppError("CANNOT_REVERSE_RED_INVOICE", "禁止对红字发票再次红冲", status_code=409)
        if orig.tax_status == "void" or orig.currency_code != curr:
            raise AppError("INVALID_ORIGINAL_INVOICE", "原蓝票已作废或币种不一致", status_code=409)
        if party_id and orig.party_id and party_id != orig.party_id:
            raise AppError("RED_PARTY_MISMATCH", "红票与原蓝票的往来单位不一致", status_code=409)
        existing_red_sum = db.execute(
            select(func.coalesce(func.sum(func.abs(Invoice.total_amount)), 0)).where(
                Invoice.original_invoice_id == orig.id, Invoice.is_red.is_(True), Invoice.tax_status != "void"
            )
        ).scalar_one()
        existing_red_dec = quantize_money(existing_red_sum, minor_unit=orig_minor)
        if existing_red_dec + abs(tot_amt) > orig.total_amount:
            raise AppError(
                "OVER_RED_REVERSAL_BLOCKED",
                f"超额红冲拦截：原蓝票金额 {orig.total_amount}，已红冲 {existing_red_dec}，本次 {abs(tot_amt)} 超限",
                status_code=409,
            )
        orig_inv_id = orig.id
        orig_inv_no = orig.invoice_no
        # Inherit classification from original blue invoice if not explicitly provided
        bl_id = bl_id or orig.business_line_id
        proj_id = proj_id or orig.project_id
        party_id = party_id or orig.party_id
        counterparty_name = counterparty_name or orig.counterparty_name

    if party_id is not None:
        p = db.get(Party, party_id)
        if not p or p.entity_id not in (None, entity.id):
            raise AppError("PARTY_NOT_FOUND", "往来单位不存在或不属于当前主体", status_code=404)
        if not counterparty_name:
            counterparty_name = p.name

    base_excl = quantize_money(tot_excl * rate, minor_unit=base_minor)
    base_tax = quantize_money(tot_tax * rate, minor_unit=base_minor)
    base_tot = quantize_money(base_excl + base_tax, minor_unit=base_minor)

    order_refs = list(payload.source_order_refs) if direction == "output" else []
    if direction == "output" and not order_refs and payload.remark:
        order_refs = _extract_order_refs(payload.remark)

    inv = Invoice(
        entity_id=entity.id,
        direction=direction,
        invoice_no=inv_no,
        invoice_code=payload.invoice_code.strip(),
        invoice_type=payload.invoice_type.strip() or "数电普通发票",
        is_red=payload.is_red,
        original_invoice_id=orig_inv_id,
        original_invoice_no=orig_inv_no,
        issue_date=payload.issue_date,
        period_ym=payload.issue_date.strftime("%Y-%m"),
        party_id=party_id,
        counterparty_name=counterparty_name,
        currency_code=curr,
        exchange_rate=rate,
        amount_excl_tax=tot_excl,
        tax_amount=tot_tax,
        total_amount=tot_amt,
        base_amount_excl_tax=base_excl,
        base_tax_amount=base_tax,
        base_total_amount=base_tot,
        tax_status="pending",
        business_line_id=bl_id,
        project_id=proj_id,
        source_order_refs=order_refs,
        remark=payload.remark.strip(),
        evidence_file_id=payload.evidence_file_id,
        source_system="manual",
        source_key=f"{direction}:{inv_no}",
        created_by=actor.id,
    )
    db.add(inv)
    db.flush()
    for ln in built_lines:
        ln.invoice_id = inv.id
        db.add(ln)
    db.flush()
    if direction == "input" and not inv.is_red:
        from app.core.finance_hooks import emit_finance_evidence
        emit_finance_evidence(
            db,
            entity_id=inv.entity_id,
            kind="invoice",
            records=[{"text": inv.remark or "", "amount": inv.total_amount, "date": inv.issue_date, "invoice_id": inv.id}],
            actor_id=actor.id,
        )

    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action=f"invoice.{direction}.create",
        resource_type="invoice",
        resource_id=inv.id,
        after_snapshot={
            "direction": direction,
            "invoice_no": inv.invoice_no,
            "is_red": inv.is_red,
            "total_amount": str(tot_amt),
            "lines_count": len(built_lines),
        },
        ip_address=actor.ip_address,
        flush=import_context is None,
    )
    if import_context is None and direction == "input":
        from app.modules.business_bridge.router import apply_supplier_rules
        apply_supplier_rules(db, [inv], actor)
    if commit:
        db.commit()
        db.refresh(inv)
    return inv


ALLOWED_TAX_CERT_TRANSITIONS: dict[str, set[str]] = {
    "pending": {"verified_deductible", "non_deductible", "void"},
    "verified_deductible": {"non_deductible"},
    "non_deductible": {"verified_deductible"},
    "void": set(),
}


def submit_invoice_tax_cert_change(
    db: Session,
    invoice_id: int,
    payload: InvoiceTaxCertChangeRequest,
    actor: CurrentUser,
) -> ApprovalRequest:
    inv = db.execute(select(Invoice).where(Invoice.id == invoice_id)).scalar_one_or_none()
    if not inv:
        raise AppError("INVOICE_NOT_FOUND", f"发票 ID {invoice_id} 不存在", status_code=404)
    if inv.tax_status == payload.to_status:
        raise AppError("TAX_STATUS_UNCHANGED", f"发票当前税务状态已为 {inv.tax_status}", status_code=409)
    allowed_targets = ALLOWED_TAX_CERT_TRANSITIONS.get(inv.tax_status, set())
    if payload.to_status not in allowed_targets:
        raise AppError(
            "INVALID_TAX_STATUS_TRANSITION",
            f"发票税务状态不允许从 {inv.tax_status} 变更为 {payload.to_status}",
            status_code=409,
        )
    ledger_service.ensure_period_open(db, inv.entity_id, payload.event_date)

    req = ledger_service.create_approval_request(
        db,
        entity_id=inv.entity_id,
        approval_type="tax_cert_change",
        target_type="invoice",
        target_id=str(inv.id),
        request_note=payload.note.strip() or f"发票 {inv.invoice_no} 认证状态变更 {inv.tax_status} -> {payload.to_status}",
        payload_json={
            "invoice_id": inv.id,
            "invoice_no": inv.invoice_no,
            "direction": inv.direction,
            "from_status": inv.tax_status,
            "to_status": payload.to_status,
            "event_date": payload.event_date.isoformat(),
            "tax_period_ym": payload.tax_period_ym,
            "evidence_file_id": payload.evidence_file_id,
            "note": payload.note.strip(),
        },
        actor=actor,
        commit=True,
    )
    if payload.auto_approve and ledger_service.can_owner_self_approve(actor):
        req = ledger_service.approve_request(db, req.id, "老板单人直通确认税务认证状态", actor)
    return req


def _on_approve_tax_cert_change(db: Session, req: ApprovalRequest, actor: CurrentUser) -> None:
    inv = db.execute(select(Invoice).where(Invoice.id == int(req.target_id)).with_for_update()).scalar_one_or_none()
    if not inv:
        raise AppError("INVOICE_NOT_FOUND", "关联发票不存在", status_code=404)
    p = req.payload_json or {}
    event_date = date.fromisoformat(p["event_date"])
    to_status = str(p["to_status"])
    expected_from = str(p.get("from_status") or "")
    from_status = inv.tax_status
    if expected_from and from_status != expected_from:
        raise AppError(
            "TAX_STATUS_CONFLICT",
            f"发票税务状态已变更为 {from_status}（审批申请时为 {expected_from}），请刷新后重新发起",
            status_code=409,
        )
    if to_status not in ALLOWED_TAX_CERT_TRANSITIONS.get(from_status, set()):
        raise AppError(
            "INVALID_TAX_STATUS_TRANSITION",
            f"发票税务状态不允许从 {from_status} 变更为 {to_status}",
            status_code=409,
        )
    tax_period_ym = str(p["tax_period_ym"])
    ev_id = p.get("evidence_file_id")
    note = str(p.get("note") or "")

    ledger_service.ensure_period_open(db, inv.entity_id, event_date)

    je_id: int | None = None
    # Input VAT transfer-out when moving from verified_deductible -> non_deductible
    if inv.direction == "input" and from_status == "verified_deductible" and to_status == "non_deductible" and abs(inv.base_tax_amount) > Decimal("0"):
        entity, base_minor = _get_entity_and_minor(db, inv.entity_id)
        exp_acc = ledger_service.get_account_by_code(db, "5602")
        vat_out_acc = ledger_service.get_account_by_code(db, "222100107")
        tax_abs = quantize_money(abs(inv.base_tax_amount), minor_unit=base_minor)
        je = ledger_service.create_journal_entry(
            db,
            JournalEntryCreateRequest(
                entity_id=inv.entity_id,
                entry_date=event_date,
                entry_type="auto",
                description=f"进项税额转出 发票 {inv.invoice_no}",
                source_type="invoice_tax_transfer_out",
                source_id=str(inv.id),
                idempotency_key=f"inv_tax_out:{inv.id}:{req.id}",
                evidence_file_id=ev_id,
                lines=[
                    JournalLineIn(
                        account_id=exp_acc.id,
                        business_line_id=inv.business_line_id,
                        project_id=inv.project_id,
                        party_id=inv.party_id,
                        memo=f"进项税转出费用化 {inv.invoice_no}",
                        currency_code=entity.base_currency,
                        orig_debit=tax_abs,
                        orig_credit=Decimal("0"),
                        exchange_rate=Decimal("1.00000000"),
                    ),
                    JournalLineIn(
                        account_id=vat_out_acc.id,
                        business_line_id=inv.business_line_id,
                        project_id=inv.project_id,
                        party_id=inv.party_id,
                        memo=f"应交税费-进项税额转出 {inv.invoice_no}",
                        currency_code=entity.base_currency,
                        orig_debit=Decimal("0"),
                        orig_credit=tax_abs,
                        exchange_rate=Decimal("1.00000000"),
                    ),
                ],
            ),
            actor,
            auto_post=True,
            commit=False,
        )
        je_id = je.id

    inv.tax_status = to_status
    inv.tax_cert_period_ym = tax_period_ym
    inv.tax_cert_note = note
    if ev_id:
        inv.tax_cert_evidence_id = ev_id

    db.add(
        InvoiceTaxEvent(
            invoice_id=inv.id,
            entity_id=inv.entity_id,
            from_status=from_status,
            to_status=to_status,
            event_date=event_date,
            tax_period_ym=tax_period_ym,
            evidence_file_id=ev_id,
            approval_request_id=req.id,
            journal_entry_id=je_id,
            note=note,
            created_by=actor.id,
        )
    )


def link_invoice_to_subledger(
    db: Session,
    invoice_id: int,
    payload: InvoiceSubledgerLinkRequest,
    actor: CurrentUser,
    *, commit: bool = True, reviewed_creditor: bool = False,
) -> InvoiceSubledgerLink:
    """Link invoice to AR/AP subledger item (M:N). Linking != payment != tax deduction."""
    inv = db.execute(select(Invoice).where(Invoice.id == invoice_id).with_for_update()).scalar_one_or_none()
    if not inv:
        raise AppError("INVOICE_NOT_FOUND", f"发票 ID {invoice_id} 不存在", status_code=404)
    sl = db.execute(select(SubledgerItem).where(SubledgerItem.id == payload.subledger_item_id).with_for_update()).scalar_one_or_none()
    if not sl or sl.entity_id != inv.entity_id:
        raise AppError("SUBLEDGER_NOT_FOUND", "目标往来子账不存在或不属于当前主体", status_code=404)

    if inv.direction == "input" and sl.item_type not in {"ap", "employee_ap", "advance_out"}:
        raise AppError("INVOICE_DIRECTION_ISOLATED", "进项发票仅可关联应付/预付往来子账，禁止关联应收子账", status_code=409)
    if inv.direction == "output" and sl.item_type not in {"ar", "advance_in"}:
        raise AppError("INVOICE_DIRECTION_ISOLATED", "销项发票仅可关联应收/预收往来子账，禁止关联应付子账", status_code=409)

    if inv.tax_status == "void" or sl.status == "cancelled":
        raise AppError("INACTIVE_LINK_SOURCE", "不能关联作废发票或已取消往来项", status_code=409)
    if inv.currency_code != "CNY" or sl.currency_code != "CNY":
        raise AppError("CNY_REQUIRED", "仅支持人民币关联", status_code=409)
    if inv.party_id and sl.item_type != "employee_ap" and inv.party_id != sl.party_id and not (
        reviewed_creditor and sl.source_type == "input_expense" and sl.source_id == str(inv.id)
        and sl.journal_entry_id and sl.journal_entry_id == inv.journal_entry_id
    ):
        raise AppError("INVOICE_PARTY_MISMATCH", "发票与往来项的单位不一致", status_code=409)
    currencies = _get_currency_map(db)
    minor = currencies.get(inv.currency_code, 2)
    amt = quantize_money(payload.linked_amount, minor_unit=minor, field_name="linked_amount")
    if amt <= Decimal("0"):
        raise AppError("INVALID_AMOUNT", "关联金额必须大于 0", status_code=400)

    already = db.execute(
        select(func.coalesce(func.sum(InvoiceSubledgerLink.linked_amount), 0)).where(
            InvoiceSubledgerLink.invoice_id == inv.id
        )
    ).scalar_one()
    already_dec = quantize_money(already, minor_unit=minor)
    ceiling = abs(inv.total_amount) if inv.is_red else _net_blue_amount(db, inv)
    if already_dec + amt > ceiling:
        raise AppError(
            "OVER_LINK_BLOCKED",
            f"超额关联拦截：发票可关联净额 {ceiling}，已关联 {already_dec}，本次 {amt} 超限",
            status_code=409,
        )

    # A red invoice is an adjustment to a linked blue invoice, never additional capacity.
    linked = db.scalar(select(func.sum(InvoiceSubledgerLink.linked_amount))
        .join(Invoice, Invoice.id == InvoiceSubledgerLink.invoice_id)
        .where(InvoiceSubledgerLink.subledger_item_id == sl.id,
               Invoice.is_red == inv.is_red, Invoice.tax_status != "void")) or Decimal("0")
    if linked + amt > sl.orig_amount:
        raise AppError("SUBLEDGER_OVER_LINK", "累计关联超过该往来项原始金额", status_code=409)
    if inv.is_red:
        blue_linked = db.scalar(select(func.sum(InvoiceSubledgerLink.linked_amount)).where(
            InvoiceSubledgerLink.subledger_item_id == sl.id,
            InvoiceSubledgerLink.invoice_id == inv.original_invoice_id)) or Decimal("0")
        red_linked = db.scalar(select(func.sum(InvoiceSubledgerLink.linked_amount))
            .join(Invoice, Invoice.id == InvoiceSubledgerLink.invoice_id)
            .where(InvoiceSubledgerLink.subledger_item_id == sl.id, Invoice.is_red.is_(True),
                   Invoice.original_invoice_id == inv.original_invoice_id, Invoice.tax_status != "void")) or Decimal("0")
        if red_linked + amt > blue_linked:
            raise AppError("RED_LINK_EXCEEDED", "红票超过该往来项已关联的原蓝票金额", status_code=409)

    link = InvoiceSubledgerLink(
        invoice_id=inv.id,
        subledger_item_id=sl.id,
        linked_amount=amt,
        memo=payload.memo.strip(),
        created_by=actor.id,
    )
    db.add(link)
    db.flush()
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="invoice.link_subledger",
        resource_type="invoice_subledger_link",
        resource_id=link.id,
        after_snapshot={"invoice_id": inv.id, "subledger_item_id": sl.id, "linked_amount": str(amt)},
        ip_address=actor.ip_address,
    )
    if commit:
        db.commit()
        db.refresh(link)
    return link


def update_invoice_business_line(
    db: Session,
    invoice_id: int,
    business_line_id: int | None,
    actor: CurrentUser,
) -> Invoice:
    from app.modules.business_bridge.router import assign_whole_invoice, invoice
    inv = invoice(db, invoice_id, True, check_archive=False)
    assign_whole_invoice(db,inv,business_line_id,actor,manual=True)
    db.commit()
    db.refresh(inv)
    return inv


BATCH_BUSINESS_LINE_LIMIT = 500


def batch_update_invoice_business_line(
    db: Session,
    invoice_ids: list[int],
    business_line_id: int | None,
    actor: CurrentUser,
) -> dict[str, Any]:
    """Assign one business line to many invoices in a single transaction.

    Posted and void invoices accept manual ownership labels without changing their accounting status.
    Unknown ids are a hard error: silently dropping them would hide a real
    mismatch between what the UI showed and what the server holds.
    """
    ids: list[int] = []
    for raw in invoice_ids:
        value = int(raw)
        if value not in ids:
            ids.append(value)
    if not ids:
        raise AppError("EMPTY_SELECTION", "未选择任何发票", status_code=400)
    if len(ids) > BATCH_BUSINESS_LINE_LIMIT:
        raise AppError(
            "BATCH_TOO_LARGE",
            f"单次最多调整 {BATCH_BUSINESS_LINE_LIMIT} 张发票，当前 {len(ids)} 张",
            status_code=400,
        )
    if business_line_id is not None:
        bl = db.execute(select(BusinessLine).where(BusinessLine.id == business_line_id)).scalar_one_or_none()
        if not bl or not bl.is_active:
            raise AppError("INVALID_BUSINESS_LINE", f"业务线 ID {business_line_id} 无效", status_code=400)

    from app.modules.business_bridge.router import lock_invoice_families, assign_whole_invoice
    lock_invoice_families(db,ids)
    rows = db.execute(select(Invoice).where(Invoice.id.in_(ids)).order_by(Invoice.id).with_for_update()).scalars().all()
    found = {inv.id: inv for inv in rows}
    missing = [i for i in ids if i not in found]
    if missing:
        raise AppError(
            "INVOICE_NOT_FOUND",
            f"以下发票不存在：{', '.join(str(i) for i in missing[:20])}",
            status_code=404,
        )

    updated: list[Invoice] = []
    skipped: list[dict[str, Any]] = []
    for inv in sorted(rows, key=lambda r: (bool(r.is_red), r.id)):
        assign_whole_invoice(db,inv,business_line_id,actor,manual=True)
        updated.append(inv)

    db.commit()
    if updated:
        # A single reload retains the requested ordering without one query per invoice.
        refreshed = {r.id: r for r in db.scalars(select(Invoice).where(Invoice.id.in_(ids))
                     .execution_options(populate_existing=True))}
        updated = [refreshed[r.id] for r in updated]
    return {"updated": updated, "skipped": skipped}


# ---------------------------------------------------------------------------
# Operating Expenses & Open-Period Allocations / Recall
# ---------------------------------------------------------------------------

def _net_blue_amount(db, inv):
    reds = db.scalar(select(func.sum(func.abs(Invoice.total_amount))).where(
        Invoice.original_invoice_id == inv.id, Invoice.is_red.is_(True), Invoice.tax_status != "void"
    )) or Decimal("0")
    return inv.total_amount - reds


def _reserve_invoice(db, invoice_id, entity_id, amount, *, advance_id=None, transfer=False, split_id=None):
    inv = db.scalar(select(Invoice).where(Invoice.id == invoice_id)
                    .with_for_update().execution_options(populate_existing=True))
    if not inv or inv.entity_id != entity_id or inv.direction != "input" or inv.is_red or inv.tax_status == "void":
        raise AppError("INVALID_INPUT_INVOICE", "须使用本主体有效的取得蓝票", status_code=409)
    if inv.currency_code != "CNY":
        raise AppError("CNY_REQUIRED", "仅支持人民币发票", status_code=409)
    if inv.journal_entry_id is not None:
        raise AppError("INVOICE_HAS_JOURNAL", "已有发票凭证，请勿重复登记费用或报销", status_code=409)
    net = _net_blue_amount(db, inv)
    if amount > net:
        raise AppError("INVOICE_NET_EXCEEDED", "金额超过扣除红冲后的发票余额", status_code=409)
    bound = select(PersonalAdvanceItem).where(
        PersonalAdvanceItem.invoice_id == inv.id, PersonalAdvanceItem.is_active_binding.is_(True))
    if advance_id is not None:
        bound = bound.where(PersonalAdvanceItem.advance_id != advance_id)
    used = Decimal("0")
    for row in db.scalars(bound):
        if split_id is None or row.expense_split_id in (None, split_id):
            raise AppError("INVOICE_ALREADY_BOUND_TO_ADVANCE", "该发票或付款份额已有报销记录", status_code=409)
        used += row.amount
    if used + amount > net:
        raise AppError("INVOICE_NET_EXCEEDED", "累计报销超过发票红冲后的净额", status_code=409)
    if not transfer and db.scalar(select(OperatingExpense.id).where(OperatingExpense.invoice_id == inv.id).limit(1)):
        raise AppError("EXPENSE_INVOICE_USED", "发票已登记经营费用，不能再次计费", status_code=409)
    return inv


def _check_supplier(inv, ap):
    if not inv.party_id or inv.party_id != ap.party_id or ap.currency_code != "CNY":
        raise AppError("AP_PARTY_MISMATCH", "请先核对发票供应商、应付单位和人民币币种", status_code=409)


def _meeting_share(db, inv, employee, business_line_id, project_id):
    """Resolve the effective employee from the expense, including mixed payments."""
    from app.modules.business_bridge.models import alloc, classify
    from app.modules.projects.models import (
        ExhibitionCostClaim, ExhibitionInvoiceLink, ExhibitionExpense, ExhibitionExpensePayerSplit,
    )
    from app.modules.foundation.models import User
    line = db.scalar(select(BusinessLine.id).where(BusinessLine.code == "exhibition"))
    if line is None:
        return None
    allocations = db.execute(select(alloc).where(alloc.c.invoice_id == inv.id, alloc.c.active.is_(True),
        alloc.c.business_line_id == line)).mappings().all()
    if not allocations and business_line_id != line:
        return None
    if len(allocations) != 1 or business_line_id != line:
        raise AppError("ADVANCE_EXHIBITION_SCOPE", "请核对会务发票归属", status_code=409)
    allocation = allocations[0]
    claims = db.execute(select(classify).where(classify.c.allocation_id == allocation["id"],
        classify.c.active.is_(True))).mappings().all()
    if len(claims) != 1:
        raise AppError("ADVANCE_EXHIBITION_UNCLAIMED", "请核对会务发票的有效领取记录", status_code=409)
    claim = claims[0]
    link = db.scalar(select(ExhibitionInvoiceLink).where(ExhibitionInvoiceLink.claim_id == claim["id"]))
    if (link.project_id if link else None) != project_id:
        raise AppError("ADVANCE_EXHIBITION_PROJECT", "报销所属会议与发票领取项目不一致", status_code=409)
    payer = link or db.get(ExhibitionCostClaim, claim["id"])
    if link and link.expense_id:
        payer = db.get(ExhibitionExpense, link.expense_id)
    uid = employee.employee_user_id
    user = db.get(User, uid) if uid else None
    if not user or not user.is_active or not payer:
        raise AppError("PAYER_MISMATCH", "请核对员工账号绑定及会务付款人", status_code=409)
    share_id = None
    if payer.payer_type == "mixed":
        shares = db.scalars(select(ExhibitionExpensePayerSplit).where(
            ExhibitionExpensePayerSplit.expense_id == payer.id,
            ExhibitionExpensePayerSplit.payer_type == "employee",
            ExhibitionExpensePayerSplit.payer_user_id == uid,
            ExhibitionExpensePayerSplit.reimbursement_intent == "pending")).all()
        if len(shares) != 1:
            raise AppError("PAYER_MISMATCH", "请核对该员工唯一的待报销份额", status_code=409)
        payer = shares[0]
        share_id = payer.id
    intent = payer.reimbursement_status if isinstance(payer, ExhibitionExpense) else payer.reimbursement_intent
    if payer.payer_type != "employee" or payer.payer_user_id != uid or intent != "pending":
        raise AppError("PAYER_MISMATCH", "只允许登记的待报销垫付人领取", status_code=409)
    cap = min(claim["net"] + claim["tax"], allocation["net"] + allocation["tax"])
    amount = getattr(payer, "amount", cap)
    if amount > cap:
        raise AppError("ADVANCE_EXHIBITION_AMOUNT", "付款份额超过发票已分配金额", status_code=409)
    return share_id, amount


def advance_options(db, rows, employee_id, limit):
    """Return only the remaining CNY amount payable to the selected employee."""
    from app.modules.business_bridge.models import alloc, classify
    from app.modules.projects.models import ExhibitionInvoiceLink
    employee = db.get(Party, employee_id) if employee_id else None
    if employee_id and (not employee or not employee.is_active or "employee" not in employee.party_roles):
        return []
    ids = [row.id for row in rows]
    project_map = dict(db.execute(select(alloc.c.invoice_id, ExhibitionInvoiceLink.project_id)
        .select_from(alloc).join(classify, classify.c.allocation_id == alloc.c.id)
        .join(ExhibitionInvoiceLink, ExhibitionInvoiceLink.claim_id == classify.c.id)
        .where(alloc.c.invoice_id.in_(ids), alloc.c.active.is_(True), classify.c.active.is_(True))).all())
    line = db.scalar(select(BusinessLine.id).where(BusinessLine.code == "exhibition"))
    meeting = set(db.scalars(select(alloc.c.invoice_id).where(alloc.c.invoice_id.in_(ids),
        alloc.c.business_line_id == line, alloc.c.active.is_(True)))) if line else set()
    bound = {}
    for item in db.scalars(select(PersonalAdvanceItem).where(
            PersonalAdvanceItem.invoice_id.in_(ids), PersonalAdvanceItem.is_active_binding.is_(True))):
        bound.setdefault(item.invoice_id, []).append(item)
    result = []
    for row in rows:
        if row.is_red or row.currency_code != "CNY" or row.tax_status == "void":
            continue
        if employee and employee.entity_id not in (None, row.entity_id):
            continue
        used = bound.get(row.id, [])
        available = Decimal(row.total_amount) - Decimal(row.red_flushed_amount) - sum(x.amount for x in used)
        if available <= 0:
            continue
        if row.id in meeting and employee:
            row.business_line_id = line
            row.project_id = project_map.get(row.id)
            try:
                share_id, amount = _meeting_share(db, row, employee, line, row.project_id)
            except AppError:
                continue
            if amount > available or any(x.expense_split_id in (None, share_id) for x in used):
                continue
            available = amount
        elif used:
            continue
        row.advance_amount = str(quantize_money(available, minor_unit=2))
        result.append(row)
        if len(result) == limit:
            break
    return result


def create_operating_expense(
    db: Session,
    payload: OperatingExpenseCreateRequest,
    actor: CurrentUser,
) -> OperatingExpense:
    entity, base_minor = _get_entity_and_minor(db, payload.entity_id)
    ledger_service.ensure_period_open(db, entity.id, payload.expense_date)

    exp_acc = db.execute(select(Account).where(Account.id == payload.account_id)).scalar_one_or_none()
    if not exp_acc or exp_acc.category != "expense":
        raise AppError("INVALID_EXPENSE_ACCOUNT", "费用科目必须为损益费用类科目(expense)", status_code=400)

    counter_acc = (
        db.execute(select(Account).where(Account.id == payload.counter_account_id)).scalar_one_or_none()
        if payload.counter_account_id
        else ledger_service.get_account_by_code(db, "2202")
    )
    if not counter_acc:
        raise AppError("ACCOUNT_NOT_FOUND", "对方科目不存在", status_code=404)

    currencies = _get_currency_map(db)
    curr = payload.currency_code.strip().upper()
    if curr != "CNY":
        raise AppError("CNY_REQUIRED", "仅支持人民币 CNY", status_code=400)
    if curr not in currencies:
        raise AppError("INVALID_CURRENCY", f"币种代码无效: {curr}", status_code=400)
    minor = currencies[curr]
    amt = quantize_money(payload.amount, minor_unit=minor, field_name="amount")
    if amt <= Decimal("0"):
        raise AppError("INVALID_AMOUNT", "费用金额必须大于 0", status_code=400)

    if payload.invoice_id is not None:
        invoice = _reserve_invoice(db, payload.invoice_id, entity.id, amt)
        if payload.party_id and invoice.party_id and invoice.party_id != payload.party_id:
            raise AppError("EXPENSE_PARTY_MISMATCH", "费用往来单位与发票不一致", status_code=409)
    exp_no = _gen_no("EXP", payload.expense_date)
    je = ledger_service.create_journal_entry(
        db,
        JournalEntryCreateRequest(
            entity_id=entity.id,
            entry_date=payload.expense_date,
            entry_type="auto",
            description=f"经营费用确认 {exp_no} - {payload.description.strip()}",
            source_type="operating_expense",
            source_id=exp_no,
            idempotency_key=f"opexp:{exp_no}",
            lines=[
                JournalLineIn(
                    account_id=exp_acc.id,
                    business_line_id=payload.business_line_id,
                    party_id=payload.party_id,
                    memo=payload.description.strip(),
                    currency_code=curr,
                    orig_debit=amt,
                    orig_credit=Decimal("0"),
                    exchange_rate=Decimal("1.00000000"),
                ),
                JournalLineIn(
                    account_id=counter_acc.id,
                    business_line_id=payload.business_line_id,
                    party_id=payload.party_id,
                    memo=f"费用挂账 {exp_no}",
                    currency_code=curr,
                    orig_debit=Decimal("0"),
                    orig_credit=amt,
                    exchange_rate=Decimal("1.00000000"),
                ),
            ],
        ),
        actor,
        auto_post=True,
        commit=False,
    )

    exp = OperatingExpense(
        expense_no=exp_no,
        entity_id=entity.id,
        expense_date=payload.expense_date,
        period_ym=payload.expense_date.strftime("%Y-%m"),
        account_id=exp_acc.id,
        business_line_id=payload.business_line_id,
        party_id=payload.party_id,
        invoice_id=payload.invoice_id,
        currency_code=curr,
        amount=amt,
        allocated_amount=quantize_money("0", minor_unit=minor),
        allocation_status="unallocated",
        description=payload.description.strip(),
        journal_entry_id=je.id,
        created_by=actor.id,
    )
    db.add(exp)
    db.flush()
    from app.core.finance_hooks import emit_finance_evidence
    emit_finance_evidence(
        db,
        entity_id=entity.id,
        kind="operating_expense",
        records=[{"text": exp.description or "", "amount": exp.amount, "date": exp.expense_date}],
        actor_id=actor.id,
    )
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="operating_expense.create",
        resource_type="operating_expense",
        resource_id=exp.id,
        after_snapshot={"expense_no": exp.expense_no, "amount": str(amt), "journal_entry_id": je.id},
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(exp)
    return exp


def allocate_operating_expense(
    db: Session,
    expense_id: int,
    payload: ExpenseAllocateRequest,
    actor: CurrentUser,
) -> list[ExpenseAllocation]:
    """Allocate expense across business lines/projects in open period; posts dimension reclass JE (net company expense unchanged)."""
    exp = db.execute(
        select(OperatingExpense).where(OperatingExpense.id == expense_id).with_for_update().execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if not exp:
        raise AppError("EXPENSE_NOT_FOUND", f"费用单 ID {expense_id} 不存在", status_code=404)

    ledger_service.ensure_period_open(db, exp.entity_id, exp.expense_date)
    ledger_service.ensure_period_open(db, exp.entity_id, payload.allocation_date)

    currencies = _get_currency_map(db)
    minor = currencies.get(exp.currency_code, 2)
    remaining = quantize_money(exp.amount - exp.allocated_amount, minor_unit=minor)

    split_total = quantize_money("0", minor_unit=minor)
    parsed_splits: list[tuple[int | None, int | None, Decimal, Decimal, str]] = []
    for idx, sp in enumerate(payload.splits, start=1):
        if sp.target_business_line_id is None and sp.target_project_id is None:
            raise AppError("ALLOCATION_TARGET_REQUIRED", f"第 {idx} 行分摊必须指定目标业务线或目标项目", status_code=400)
        amt = quantize_money(sp.allocated_amount, minor_unit=minor, field_name="allocated_amount")
        if amt <= Decimal("0"):
            raise AppError("INVALID_AMOUNT", f"第 {idx} 行分摊金额必须大于 0", status_code=400)
        ratio = (
            quantize_tax_rate(sp.allocation_ratio)
            if sp.allocation_ratio is not None
            else quantize_tax_rate(amt / exp.amount)
        )
        split_total += amt
        parsed_splits.append((sp.target_business_line_id, sp.target_project_id, ratio, amt, sp.memo.strip()))

    if split_total > remaining:
        raise AppError(
            "OVER_ALLOCATION_BLOCKED",
            f"超额分摊拦截：剩余可分摊余额 {remaining}，本次分摊合计 {split_total}",
            status_code=409,
        )

    # Dimension reclassification JE: Debit expense on target dimensions, Credit same expense account on original pool
    je_lines: list[JournalLineIn] = []
    for bl_id, proj_id, _, amt, memo in parsed_splits:
        je_lines.append(
            JournalLineIn(
                account_id=exp.account_id,
                business_line_id=bl_id,
                project_id=proj_id,
                party_id=exp.party_id,
                memo=memo or f"公共费用分摊转入 {exp.expense_no}",
                currency_code=exp.currency_code,
                orig_debit=amt,
                orig_credit=Decimal("0"),
                exchange_rate=Decimal("1.00000000"),
            )
        )
    je_lines.append(
        JournalLineIn(
            account_id=exp.account_id,
            business_line_id=exp.business_line_id,
            party_id=exp.party_id,
            memo=f"公共费用分摊转出 {exp.expense_no}",
            currency_code=exp.currency_code,
            orig_debit=Decimal("0"),
            orig_credit=split_total,
            exchange_rate=Decimal("1.00000000"),
        )
    )

    je = ledger_service.create_journal_entry(
        db,
        JournalEntryCreateRequest(
            entity_id=exp.entity_id,
            entry_date=payload.allocation_date,
            entry_type="auto",
            description=f"公共费用维度分摊 {exp.expense_no} (合计 {split_total})",
            source_type="expense_allocation",
            source_id=str(exp.id),
            lines=je_lines,
        ),
        actor,
        auto_post=True,
        commit=False,
    )

    created: list[ExpenseAllocation] = []
    for bl_id, proj_id, ratio, amt, memo in parsed_splits:
        alloc = ExpenseAllocation(
            allocation_no=_gen_no("ALC", payload.allocation_date),
            expense_id=exp.id,
            entity_id=exp.entity_id,
            allocation_date=payload.allocation_date,
            period_ym=payload.allocation_date.strftime("%Y-%m"),
            target_business_line_id=bl_id,
            target_project_id=proj_id,
            allocation_ratio=ratio,
            allocated_amount=amt,
            status="active",
            journal_entry_id=je.id,
            memo=memo,
            created_by=actor.id,
        )
        db.add(alloc)
        created.append(alloc)

    exp.allocated_amount = quantize_money(exp.allocated_amount + split_total, minor_unit=minor)
    exp.allocation_status = "allocated" if exp.allocated_amount >= exp.amount else "partial"
    db.flush()

    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="operating_expense.allocate",
        resource_type="operating_expense",
        resource_id=exp.id,
        after_snapshot={
            "allocated_now": str(split_total),
            "allocated_total": str(exp.allocated_amount),
            "allocation_status": exp.allocation_status,
            "journal_entry_id": je.id,
        },
        ip_address=actor.ip_address,
    )
    db.commit()
    for c in created:
        db.refresh(c)
    return created


def recall_expense_allocation(
    db: Session,
    allocation_id: int,
    payload: ExpenseRecallRequest,
    actor: CurrentUser,
) -> ExpenseAllocation:
    alloc_exp_id = db.execute(
        select(ExpenseAllocation.expense_id).where(ExpenseAllocation.id == allocation_id)
    ).scalar_one_or_none()
    if alloc_exp_id is None:
        raise AppError("ALLOCATION_NOT_FOUND", f"分摊记录 ID {allocation_id} 不存在", status_code=404)
    exp = db.execute(
        select(OperatingExpense).where(OperatingExpense.id == alloc_exp_id).with_for_update().execution_options(populate_existing=True)
    ).scalar_one()
    alloc = db.execute(
        select(ExpenseAllocation).where(ExpenseAllocation.id == allocation_id).with_for_update().execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if not alloc:
        raise AppError("ALLOCATION_NOT_FOUND", f"分摊记录 ID {allocation_id} 不存在", status_code=404)
    if alloc.status != "active":
        raise AppError("ALLOCATION_ALREADY_RECALLED", "该分摊记录已撤回", status_code=409)
    # Hard lock: cannot recall in a closed period
    ledger_service.ensure_period_open(db, alloc.entity_id, alloc.allocation_date)
    ledger_service.ensure_period_open(db, alloc.entity_id, payload.recall_date)

    currencies = _get_currency_map(db)
    minor = currencies.get(exp.currency_code, 2)
    amt = quantize_money(alloc.allocated_amount, minor_unit=minor)

    # Reverse dimension reclassification JE for this specific allocation
    rev_je = ledger_service.create_journal_entry(
        db,
        JournalEntryCreateRequest(
            entity_id=exp.entity_id,
            entry_date=payload.recall_date,
            entry_type="auto",
            description=f"撤回费用分摊 {alloc.allocation_no}：{payload.reason.strip()}",
            source_type="expense_allocation_recall",
            source_id=str(alloc.id),
            idempotency_key=f"alloc_recall:{alloc.id}",
            lines=[
                JournalLineIn(
                    account_id=exp.account_id,
                    business_line_id=exp.business_line_id,
                    party_id=exp.party_id,
                    memo=f"分摊撤回转回公共池 {alloc.allocation_no}",
                    currency_code=exp.currency_code,
                    orig_debit=amt,
                    orig_credit=Decimal("0"),
                    exchange_rate=Decimal("1.00000000"),
                ),
                JournalLineIn(
                    account_id=exp.account_id,
                    business_line_id=alloc.target_business_line_id,
                    project_id=alloc.target_project_id,
                    party_id=exp.party_id,
                    memo=f"分摊撤回冲销 {alloc.allocation_no}",
                    currency_code=exp.currency_code,
                    orig_debit=Decimal("0"),
                    orig_credit=amt,
                    exchange_rate=Decimal("1.00000000"),
                ),
            ],
        ),
        actor,
        auto_post=True,
        commit=False,
    )

    alloc.status = "recalled"
    alloc.recall_journal_entry_id = rev_je.id
    alloc.recalled_by = actor.id
    alloc.recalled_at = datetime.now(timezone.utc)

    exp.allocated_amount = quantize_money(max(Decimal("0"), exp.allocated_amount - amt), minor_unit=minor)
    exp.allocation_status = "unallocated" if exp.allocated_amount == Decimal("0") else "partial"

    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="expense_allocation.recall",
        resource_type="expense_allocation",
        resource_id=alloc.id,
        after_snapshot={
            "allocation_no": alloc.allocation_no,
            "recall_journal_entry_id": rev_je.id,
            "new_expense_allocated": str(exp.allocated_amount),
        },
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(alloc)
    return alloc


# ---------------------------------------------------------------------------
# Personal Advances (Hard Rule: 「见票报销，无票禁建」)
# ---------------------------------------------------------------------------

def create_personal_advance(
    db: Session,
    payload: PersonalAdvanceCreateRequest,
    actor: CurrentUser,
) -> tuple[PersonalAdvance, ApprovalRequest]:
    """Create personal reimbursement claim and submit for dual-person approval.
    HARD RULE: Every line MUST bind an existing, unvoided, unbound INPUT blue invoice.
    Zero-invoice creation is strictly blocked!
    """
    entity, base_minor = _get_entity_and_minor(db, payload.entity_id)
    ledger_service.ensure_period_open(db, entity.id, payload.claim_date)

    emp = db.execute(select(Party).where(Party.id == payload.employee_party_id)).scalar_one_or_none()
    if not emp or not emp.is_active or "employee" not in emp.party_roles or emp.entity_id not in (None, entity.id):
        raise AppError("PARTY_NOT_FOUND", f"员工往来单位 ID {payload.employee_party_id} 不存在", status_code=404)

    if not payload.items:
        raise AppError(
            "INVOICE_REQUIRED_FOR_ADVANCE",
            "强内控拦截：个人垫付实行「见票报销」，必须从进项发票池勾选至少一张已到位发票，严禁无票建单！",
            status_code=400,
        )

    currencies = _get_currency_map(db)
    curr = payload.currency_code.strip().upper()
    if curr != "CNY":
        raise AppError("CNY_REQUIRED", "仅支持人民币 CNY", status_code=400)
    if curr not in currencies:
        raise AppError("INVALID_CURRENCY", f"币种代码无效: {curr}", status_code=400)
    minor = currencies[curr]

    seen_invoice_ids: set[int] = set()
    claimed_ap_amounts: dict[int, Decimal] = {}
    built_items: list[PersonalAdvanceItem] = []
    total_amt = quantize_money("0", minor_unit=minor)

    # Serialize with project invoice allocation/claim/release operations.
    from app.modules.business_bridge.router import lock_invoice_families
    lock_invoice_families(db,[it.invoice_id for it in payload.items if it.invoice_id is not None])
    for idx, it in enumerate(payload.items, start=1):
        if it.invoice_id is None:
            raise AppError(
                "INVOICE_REQUIRED_FOR_ADVANCE",
                f"强内控拦截：第 {idx} 行缺少进项发票 ID！个人垫付「见票报销，无票禁建」",
                status_code=400,
            )
        if it.invoice_id in seen_invoice_ids:
            raise AppError("DUPLICATE_INVOICE_IN_ADVANCE", f"发票 ID {it.invoice_id} 在同一报销单中重复勾选", status_code=409)
        seen_invoice_ids.add(it.invoice_id)

        inv = db.execute(select(Invoice).where(Invoice.id == it.invoice_id)).scalar_one_or_none()
        if not inv or inv.entity_id != entity.id:
            raise AppError("INVOICE_NOT_FOUND", f"第 {idx} 行发票 ID {it.invoice_id} 不存在或不属于当前主体", status_code=404)
        if inv.direction != "input":
            raise AppError(
                "INVOICE_DIRECTION_ISOLATED",
                f"第 {idx} 行发票 {inv.invoice_no} 为销项发票，个人垫付仅允许勾选进项发票",
                status_code=409,
            )
        if inv.is_red or inv.tax_status == "void":
            raise AppError("INVALID_INVOICE_FOR_ADVANCE", f"发票 {inv.invoice_no} 为红票或已作废，不可用于个人报销", status_code=409)

        share = _meeting_share(db, inv, emp, it.business_line_id or inv.business_line_id, it.project_id or inv.project_id)
        split_id = share[0] if share else None
        line_amt = quantize_money(it.amount if it.amount is not None else inv.total_amount, minor_unit=minor, field_name="amount")
        if line_amt <= Decimal("0") or line_amt > inv.total_amount:
            raise AppError(
                "INVALID_ADVANCE_ITEM_AMOUNT",
                f"第 {idx} 行报销金额 {line_amt} 必须大于 0 且不超过发票总额 {inv.total_amount}",
                status_code=400,
            )

        exp_acc_id = it.expense_account_id
        target_ap_id = it.target_ap_subledger_id
        if share and line_amt != share[1]:
            raise AppError("ADVANCE_EXHIBITION_AMOUNT", "报销金额须等于待报销份额", status_code=409)
        inv = _reserve_invoice(db, inv.id, entity.id, line_amt, transfer=it.claim_mode == "ap_transfer", split_id=split_id)
        if it.claim_mode == "expense":
            if exp_acc_id is None:
                exp_acc_id = ledger_service.get_account_by_code(db, "5602").id
            else:
                acc = db.execute(select(Account).where(Account.id == exp_acc_id)).scalar_one_or_none()
                if not acc or acc.category != "expense":
                    raise AppError("INVALID_EXPENSE_ACCOUNT", f"第 {idx} 行费用科目无效", status_code=400)
            target_ap_id = None
        else:
            # ap_transfer: creditor transfer (Supplier AP -> Employee AP), NO duplicate expense
            if target_ap_id is None:
                raise AppError("TARGET_AP_REQUIRED", f"第 {idx} 行供应商应付债权转移必须指定 target_ap_subledger_id", status_code=400)
            ap_item = db.execute(
                select(SubledgerItem).where(SubledgerItem.id == target_ap_id).with_for_update().execution_options(populate_existing=True)
            ).scalar_one_or_none()
            if not ap_item or ap_item.entity_id != entity.id or ap_item.item_type != "ap":
                raise AppError("INVALID_TARGET_AP", f"第 {idx} 行目标子账不是有效的供应商应付(ap)", status_code=400)
            if ap_item.status not in {"open", "partial"}:
                raise AppError("TARGET_AP_CLOSED", f"目标供应商应付 {ap_item.item_no} 已结清或不可转移", status_code=409)
            _check_supplier(inv, ap_item)
            pending_ap = db.execute(
                select(func.coalesce(func.sum(PersonalAdvanceItem.amount), 0))
                .join(PersonalAdvance, PersonalAdvance.id == PersonalAdvanceItem.advance_id)
                .where(
                    PersonalAdvanceItem.target_ap_subledger_id == ap_item.id,
                    PersonalAdvanceItem.is_active_binding.is_(True),
                    PersonalAdvance.status == "pending_approval",
                )
            ).scalar_one()
            already_in_req = claimed_ap_amounts.get(ap_item.id, Decimal("0"))
            rem_ap = ap_item.orig_amount - ap_item.settled_orig_amount - Decimal(str(pending_ap)) - already_in_req
            if line_amt > rem_ap:
                raise AppError("OVER_AP_TRANSFER", f"债权转移金额 {line_amt} 超过供应商应付可用余额 {rem_ap}", status_code=409)
            claimed_ap_amounts[ap_item.id] = already_in_req + line_amt
            exp_acc_id = None

        total_amt += line_amt
        built_items.append(
            PersonalAdvanceItem(
                line_no=idx,
                invoice_id=inv.id,
                claim_mode=it.claim_mode,
                expense_account_id=exp_acc_id,
                target_ap_subledger_id=target_ap_id,
                business_line_id=it.business_line_id or inv.business_line_id,
                project_id=it.project_id or inv.project_id,
                amount=line_amt,
                is_active_binding=True,
                expense_split_id=split_id,
                memo=it.memo.strip() or f"垫付发票 {inv.invoice_no}",
            )
        )

    adv = PersonalAdvance(
        advance_no=_gen_no("ADV", payload.claim_date),
        entity_id=entity.id,
        employee_party_id=emp.id,
        claim_date=payload.claim_date,
        period_ym=payload.claim_date.strftime("%Y-%m"),
        currency_code=curr,
        total_amount=total_amt,
        status="pending_approval",
        memo=payload.memo.strip(),
        created_by=actor.id,
    )
    db.add(adv)
    db.flush()
    for bi in built_items:
        bi.advance_id = adv.id
        db.add(bi)
    db.flush()
    from app.core.finance_hooks import emit_finance_evidence
    emit_finance_evidence(
        db,
        entity_id=entity.id,
        kind="personal_advance",
        records=[{"text": adv.memo or "", "amount": adv.total_amount, "date": adv.claim_date}],
        actor_id=actor.id,
    )

    req = ledger_service.create_approval_request(
        db,
        entity_id=entity.id,
        approval_type="personal_advance_post",
        target_type="personal_advance",
        target_id=str(adv.id),
        request_note=payload.memo.strip() or f"个人垫付报销 {adv.advance_no} ({emp.name}, {total_amt} {curr})",
        payload_json={
            "advance_id": adv.id,
            "advance_no": adv.advance_no,
            "employee_name": emp.name,
            "total_amount": str(total_amt),
            "invoice_count": len(built_items),
        },
        actor=actor,
        commit=False,
    )
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="personal_advance.create_and_submit",
        resource_type="personal_advance",
        resource_id=adv.id,
        after_snapshot={
            "advance_no": adv.advance_no,
            "total_amount": str(total_amt),
            "invoice_ids": list(seen_invoice_ids),
            "approval_request_id": req.id,
        },
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(adv)
    db.refresh(req)
    if payload.auto_approve and ledger_service.can_owner_self_approve(actor):
        req = ledger_service.approve_request(db, req.id, "老板单人直通自动确认", actor)
        db.refresh(adv)
    return adv, req


def _on_approve_personal_advance(db: Session, req: ApprovalRequest, actor: CurrentUser) -> None:
    adv = db.execute(select(PersonalAdvance).where(PersonalAdvance.id == int(req.target_id))).scalar_one_or_none()
    if not adv:
        raise AppError("ADVANCE_NOT_FOUND", "关联个人垫付报销单不存在", status_code=404)
    if adv.status != "pending_approval":
        raise AppError("INVALID_ADVANCE_STATE", f"报销单状态为 {adv.status}，不可过账", status_code=409)

    ledger_service.ensure_period_open(db, adv.entity_id, adv.claim_date)
    items = db.execute(
        select(PersonalAdvanceItem).where(PersonalAdvanceItem.advance_id == adv.id).order_by(PersonalAdvanceItem.line_no)
    ).scalars().all()
    if not items:
        raise AppError("INVOICE_REQUIRED_FOR_ADVANCE", "报销单无关联发票明细，禁止过账", status_code=409)

    emp_ap_acc = ledger_service.get_account_by_code(db, "2241")
    currencies = _get_currency_map(db)
    minor = currencies.get(adv.currency_code, 2)

    je_lines: list[JournalLineIn] = []
    employee = db.get(Party, adv.employee_party_id)
    if not employee or not employee.is_active or "employee" not in employee.party_roles or employee.entity_id not in (None, adv.entity_id):
        raise AppError("EMPLOYEE_INVALID", "员工归属或状态发生变化", status_code=409)
    from app.modules.business_bridge.router import lock_invoice_families
    lock_invoice_families(db, [item.invoice_id for item in items])
    for it in sorted(items, key=lambda row: row.invoice_id):
        if not it.is_active_binding:
            raise AppError("INVOICE_RELEASED", "报销发票已解除绑定", status_code=409)
        inv = _reserve_invoice(db, it.invoice_id, adv.entity_id, it.amount,
                               advance_id=adv.id, transfer=it.claim_mode == "ap_transfer", split_id=it.expense_split_id)
        share = _meeting_share(db, inv, employee, it.business_line_id, it.project_id)
        if (share and share != (it.expense_split_id, it.amount)) or (not share and it.expense_split_id):
            raise AppError("PAYER_SHARE_CHANGED", "垫付份额已变化，请重新核对", status_code=409)
        amt = quantize_money(it.amount, minor_unit=minor)
        if it.claim_mode == "expense":
            je_lines.append(
                JournalLineIn(
                    account_id=int(it.expense_account_id),
                    business_line_id=it.business_line_id,
                    project_id=it.project_id,
                    party_id=adv.employee_party_id,
                    memo=it.memo or f"个人垫付费用 {adv.advance_no}",
                    currency_code=adv.currency_code,
                    orig_debit=amt,
                    orig_credit=Decimal("0"),
                    exchange_rate=Decimal("1.00000000"),
                )
            )
        else:
            # Creditor transfer: Dr Supplier AP (2202), settling supplier AP without duplicating expense
            ap_item = db.execute(select(SubledgerItem).where(SubledgerItem.id == it.target_ap_subledger_id).with_for_update()).scalar_one()
            _check_supplier(inv, ap_item)
            if ap_item.status not in {"open", "partial"} or ap_item.entity_id != adv.entity_id:
                raise AppError("TARGET_AP_CLOSED", "应付单状态已变化", status_code=409)
            rem = quantize_money(ap_item.orig_amount - ap_item.settled_orig_amount, minor_unit=minor)
            if amt > rem:
                raise AppError("OVER_AP_TRANSFER", f"供应商应付 {ap_item.item_no} 余额不足，无法完成债权转移", status_code=409)
            je_lines.append(
                JournalLineIn(
                    account_id=ap_item.account_id,
                    business_line_id=it.business_line_id or ap_item.business_line_id,
                    project_id=it.project_id,
                    party_id=ap_item.party_id,
                    memo=f"个人代付债权转移({ap_item.item_no} -> {adv.advance_no})",
                    currency_code=adv.currency_code,
                    orig_debit=amt,
                    orig_credit=Decimal("0"),
                    exchange_rate=Decimal("1.00000000"),
                )
            )
            ap_item.settled_orig_amount = quantize_money(ap_item.settled_orig_amount + amt, minor_unit=minor)
            ap_item.settled_base_amount = quantize_money(ap_item.settled_base_amount + amt, minor_unit=minor)
            ap_item.status = "settled" if ap_item.settled_orig_amount >= ap_item.orig_amount else "partial"

    je_lines.append(
        JournalLineIn(
            account_id=emp_ap_acc.id,
            party_id=adv.employee_party_id,
            memo=f"个人垫付应付款 {adv.advance_no}",
            currency_code=adv.currency_code,
            orig_debit=Decimal("0"),
            orig_credit=quantize_money(adv.total_amount, minor_unit=minor),
            exchange_rate=Decimal("1.00000000"),
        )
    )

    je = ledger_service.create_journal_entry(
        db,
        JournalEntryCreateRequest(
            entity_id=adv.entity_id,
            entry_date=adv.claim_date,
            entry_type="auto",
            description=f"个人垫付报销过账 {adv.advance_no} {adv.memo}".strip(),
            source_type="personal_advance",
            source_id=str(adv.id),
            idempotency_key=f"personal_advance:{adv.id}",
            lines=je_lines,
        ),
        actor,
        auto_post=True,
        commit=False,
    )

    emp_sl = ledger_service.create_subledger_item(
        db,
        SubledgerItemCreateRequest(
            item_type="employee_ap",
            entity_id=adv.entity_id,
            party_id=adv.employee_party_id,
            account_id=emp_ap_acc.id,
            doc_date=adv.claim_date,
            currency_code=adv.currency_code,
            orig_amount=adv.total_amount,
            exchange_rate=Decimal("1.00000000"),
            source_type="personal_advance",
            source_id=str(adv.id),
            idempotency_key=f"emp_ap:{adv.id}",
            memo=f"个人垫付报销 {adv.advance_no}",
            auto_post_journal=False,
        ),
        actor,
        commit=False,
    )
    emp_sl.journal_entry_id = je.id

    adv.status = "posted"
    adv.journal_entry_id = je.id
    adv.employee_subledger_item_id = emp_sl.id
    adv.posted_by = actor.id
    adv.posted_at = datetime.now(timezone.utc)


def _on_reject_personal_advance(db: Session, req: ApprovalRequest, actor: CurrentUser) -> None:
    adv = db.execute(select(PersonalAdvance).where(PersonalAdvance.id == int(req.target_id))).scalar_one_or_none()
    if adv and adv.status == "pending_approval":
        adv.status = "rejected"
        items = db.execute(select(PersonalAdvanceItem).where(PersonalAdvanceItem.advance_id == adv.id)).scalars().all()
        for it in items:
            it.is_active_binding = False


# ---------------------------------------------------------------------------
# E-Commerce Tax Reconciliation & Unbilled Pool FIFO
# ---------------------------------------------------------------------------

def _sum_output_invoices_for_period(
    db: Session,
    entity_id: int,
    period_ym: str,
    tax_rate: Decimal,
    base_minor: int,
) -> tuple[Decimal, Decimal]:
    """Sum blue and red (magnitude) output invoices excl-tax for entity + period + tax_rate."""
    rows = db.execute(
        select(Invoice.is_red, InvoiceLine.amount_excl_tax)
        .join(InvoiceLine, InvoiceLine.invoice_id == Invoice.id)
        .where(
            Invoice.entity_id == entity_id,
            Invoice.direction == "output",
            Invoice.period_ym == period_ym,
            Invoice.tax_status != "void",
            InvoiceLine.tax_rate == tax_rate,
        )
    ).all()
    zero = quantize_money("0", minor_unit=base_minor)
    blue = zero
    red = zero
    for is_red, excl in rows:
        val = quantize_money(excl, minor_unit=base_minor)
        if is_red or val < Decimal("0"):
            red += abs(val)
        else:
            blue += val
    return blue, red


def unbilled_tax_amount(sales: Decimal, rate: Decimal) -> Decimal:
    return quantize_money(sales * rate, minor_unit=2)


def create_tax_reconciliation(
    db: Session,
    payload: TaxReconCreateRequest,
    actor: CurrentUser,
) -> TaxReconciliationPeriod:
    entity, base_minor = _get_entity_and_minor(db, payload.entity_id)
    tr = quantize_tax_rate(payload.tax_rate, field_name="tax_rate")

    existing = db.execute(
        select(TaxReconciliationPeriod).where(
            TaxReconciliationPeriod.entity_id == entity.id,
            TaxReconciliationPeriod.period_ym == payload.period_ym,
            TaxReconciliationPeriod.tax_rate == tr,
        )
    ).scalar_one_or_none()
    if existing:
        raise AppError("DUPLICATE_TAX_RECON", f"{payload.period_ym} 税率 {tr} 的税务对账快照已存在", status_code=409)

    auto_blue, auto_red = _sum_output_invoices_for_period(db, entity.id, payload.period_ym, tr, base_minor)
    blue = quantize_money(payload.blue_output_excl_tax, minor_unit=base_minor) if payload.blue_output_excl_tax is not None else auto_blue
    red = quantize_money(abs(payload.red_output_excl_tax), minor_unit=base_minor) if payload.red_output_excl_tax is not None else auto_red
    taxable_sales = quantize_money(payload.taxable_sales_excl_tax, minor_unit=base_minor)

    net_invoiced = quantize_money(blue - red, minor_unit=base_minor)
    unbilled_adj = quantize_money(taxable_sales - net_invoiced, minor_unit=base_minor)

    current_pool = db.execute(
        select(func.coalesce(func.sum(TaxUnbilledCohort.remaining_amount), 0)).where(
            TaxUnbilledCohort.entity_id == entity.id,
            TaxUnbilledCohort.tax_rate == tr,
        )
    ).scalar_one()
    pool_dec = quantize_money(current_pool, minor_unit=base_minor)

    recon = TaxReconciliationPeriod(
        entity_id=entity.id,
        period_ym=payload.period_ym,
        tax_rate=tr,
        taxable_sales_excl_tax=taxable_sales,
        blue_output_excl_tax=blue,
        red_output_excl_tax=red,
        net_invoiced_excl_tax=net_invoiced,
        unbilled_adjustment=unbilled_adj,
        closing_unbilled_pool=quantize_money(pool_dec + unbilled_adj, minor_unit=base_minor),
        evidence_file_id=payload.evidence_file_id,
        status="draft",
        note=payload.note.strip(),
        created_by=actor.id,
    )
    db.add(recon)
    db.flush()
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="tax_recon.create",
        resource_type="tax_reconciliation_period",
        resource_id=recon.id,
        after_snapshot={
            "period_ym": recon.period_ym,
            "tax_rate": str(tr),
            "unbilled_adjustment": str(unbilled_adj),
        },
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(recon)
    return recon


def confirm_tax_reconciliation(
    db: Session,
    recon_id: int,
    payload: TaxReconConfirmRequest,
    actor: CurrentUser,
) -> TaxReconciliationPeriod:
    """Confirm tax declaration period and roll FIFO unbilled pool (hard block on negative over-offset)."""
    recon = db.execute(
        select(TaxReconciliationPeriod).where(TaxReconciliationPeriod.id == recon_id).with_for_update()
    ).scalar_one_or_none()
    if not recon:
        raise AppError("TAX_RECON_NOT_FOUND", f"税务对账期间 ID {recon_id} 不存在", status_code=404)
    if recon.status != "draft":
        raise AppError("TAX_RECON_ALREADY_CONFIRMED", "该税务对账期间已确认滚动，不可重复确认", status_code=409)

    ev_id = payload.evidence_file_id or recon.evidence_file_id
    if not ev_id:
        raise AppError(
            "TAX_DECLARATION_EVIDENCE_REQUIRED",
            "必须挂接已归档的增值税申报原件(evidence_file_id)后，方可确认并滚动未开票余额池",
            status_code=400,
        )
    if not db.execute(select(EvidenceFile).where(EvidenceFile.id == ev_id)).scalar_one_or_none():
        raise AppError("EVIDENCE_NOT_FOUND", f"申报原件 ID {ev_id} 不存在", status_code=404)

    entity, base_minor = _get_entity_and_minor(db, recon.entity_id)
    period_date = date.fromisoformat(f"{recon.period_ym}-01")
    ledger_service.ensure_period_open(db, entity.id, period_date)

    adj = quantize_money(recon.unbilled_adjustment, minor_unit=base_minor)
    open_cohorts = db.execute(
        select(TaxUnbilledCohort)
        .where(
            TaxUnbilledCohort.entity_id == entity.id,
            TaxUnbilledCohort.tax_rate == recon.tax_rate,
            TaxUnbilledCohort.remaining_amount > 0,
        )
        .order_by(TaxUnbilledCohort.source_period_ym.asc(), TaxUnbilledCohort.id.asc())
        .with_for_update()
    ).scalars().all()
    total_available = quantize_money(sum((c.remaining_amount for c in open_cohorts), Decimal("0")), minor_unit=base_minor)

    if adj > Decimal("0"):
        db.add(
            TaxUnbilledCohort(
                entity_id=entity.id,
                source_period_ym=recon.period_ym,
                tax_rate=recon.tax_rate,
                original_amount=adj,
                remaining_amount=adj,
                reconciliation_period_id=recon.id,
                note=f"{recon.period_ym} 申报入池",
                created_by=actor.id,
            )
        )
        closing_pool = quantize_money(total_available + adj, minor_unit=base_minor)
    elif adj < Decimal("0"):
        need_offset = abs(adj)
        if need_offset > total_available:
            raise AppError(
                "UNBILLED_POOL_INSUFFICIENT",
                f"未开票余额池超额冲减硬阻断：本期需冲减 {need_offset}，但当前可冲减 FIFO 总余额仅为 {total_available}",
                status_code=409,
            )
        rem_to_offset = need_offset
        for cohort in open_cohorts:
            if rem_to_offset <= Decimal("0"):
                break
            take = min(cohort.remaining_amount, rem_to_offset)
            take = quantize_money(take, minor_unit=base_minor)
            cohort.remaining_amount = quantize_money(cohort.remaining_amount - take, minor_unit=base_minor)
            db.add(
                TaxUnbilledOffset(
                    reconciliation_period_id=recon.id,
                    cohort_id=cohort.id,
                    offset_period_ym=recon.period_ym,
                    offset_amount=take,
                )
            )
            rem_to_offset = quantize_money(rem_to_offset - take, minor_unit=base_minor)
        closing_pool = quantize_money(total_available - need_offset, minor_unit=base_minor)
    else:
        closing_pool = total_available

    # Declaration offsets are tax tracking only. Revenue and output VAT are
    # recognized by the originating transaction, never by this reconciliation.
    je_id = None

    recon.evidence_file_id = ev_id
    recon.closing_unbilled_pool = closing_pool
    recon.status = "confirmed"
    recon.journal_entry_id = je_id
    recon.confirmed_by = actor.id
    recon.confirmed_at = datetime.now(timezone.utc)
    if payload.note.strip():
        recon.note = payload.note.strip()

    db.add(
        EvidenceLink(
            evidence_file_id=ev_id,
            target_type="tax_reconciliation_period",
            target_id=str(recon.id),
            relation_role="tax_declaration_proof",
            created_by=actor.id,
        )
    )
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="tax_recon.confirm_fifo",
        resource_type="tax_reconciliation_period",
        resource_id=recon.id,
        after_snapshot={
            "period_ym": recon.period_ym,
            "unbilled_adjustment": str(adj),
            "closing_unbilled_pool": str(closing_pool),
            "journal_entry_id": je_id,
        },
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(recon)
    return recon


# ---------------------------------------------------------------------------
# Idempotent Materialization from L1 Confirmed/Posted Import Batches
# ---------------------------------------------------------------------------

def sync_from_posted_imports(
    db: Session,
    *,
    entity_id: int | None,
    actor: CurrentUser,
    storage=None,
    batch_ids: list[int] | None = None,
    commit: bool = True,
) -> ImportSyncResultOut:
    """Materialize L1 posted import_batches (bank_statement, invoice_input, invoice_output) into L3 tables idempotently."""
    default_entity = (
        db.execute(select(Entity).where(Entity.id == entity_id)).scalar_one_or_none()
        if entity_id
        else db.execute(select(Entity).order_by(Entity.id)).scalars().first()
    )
    if not default_entity:
        raise AppError("ENTITY_NOT_FOUND", "未找到可用经营主体", status_code=404)

    currencies = _get_currency_map(db)
    bank_gl_acc = ledger_service.get_account_by_code(db, "1002")

    stmt = (
        select(ImportBatch)
        .where(
            ImportBatch.status == "posted",
            ImportBatch.batch_type == "bank_statement",
        )
        .order_by(ImportBatch.id)
    )
    if entity_id:
        stmt = stmt.where(or_(ImportBatch.entity_id == entity_id, ImportBatch.entity_id.is_(None)))
    if batch_ids is not None:
        stmt = stmt.where(ImportBatch.id.in_(batch_ids))
    batches = db.execute(stmt).scalars().all()

    # Serialize synchronization across workers; both old and new source keys remain stable.
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended("bank-import-sync", 0))))
    seen_bank_keys: set[tuple[int, str]] = set()
    seen_bank_identities: set[tuple[int, str]] = set()
    from app.modules.evidence.bank_identity import bank_identity

    bank_accounts_created = 0
    bank_tx_created = 0
    bank_tx_skipped = 0
    invoices_created = 0
    invoices_skipped = 0
    red_linked = 0
    parties_created = 0

    reader = RawPayloadReader(storage)
    for batch in batches:
        eff_entity_id = batch.entity_id or default_entity.id
        staged_rows = db.execute(
            select(ImportStagedRow, ImportRawRow)
            .join(ImportRawRow, ImportRawRow.id == ImportStagedRow.raw_row_id)
            .where(
                ImportStagedRow.batch_id == batch.id,
                ImportStagedRow.validation_status.in_(("valid", "warning")),
            )
            .order_by(ImportStagedRow.row_number)
        ).all()

        if batch.batch_type == "bank_statement":
            for staged, raw in staged_rows:
                norm = staged.normalized_data or {}
                if norm.get("dedup_skipped"):
                    bank_tx_skipped += 1
                    continue
                raw_d = reader.read(raw) or {}
                identity = bank_identity(norm, raw_d)
                if identity and (eff_entity_id, identity) in seen_bank_identities:
                    bank_tx_skipped += 1
                    continue
                acct_ref = (norm.get("account") or raw_d.get("账户") or "DEFAULT").strip()
                ba = db.execute(
                    select(BankAccount).where(
                        BankAccount.entity_id == eff_entity_id,
                        BankAccount.account_code == acct_ref,
                    )
                ).scalar_one_or_none()
                if not ba:
                    curr = (norm.get("currency") or raw_d.get("币种") or "CNY").strip().upper()
                    if curr != "CNY":
                        raise AppError("CNY_REQUIRED", "仅支持人民币 CNY", status_code=400)
                    if curr not in currencies:
                        curr = "CNY"
                    ba = BankAccount(
                        entity_id=eff_entity_id,
                        account_code=acct_ref[:48],
                        account_name=f"公户 {acct_ref}",
                        bank_name="导入识别账户",
                        account_number_mask=acct_ref[:64],
                        currency_code=curr,
                        gl_account_id=bank_gl_acc.id,
                        is_active=True,
                        created_by=actor.id,
                    )
                    db.add(ba)
                    db.flush()
                    bank_accounts_created += 1

                source_key = _resolve_bank_import_source_key(
                    staged.source_key, norm, raw_d, batch.id, staged.row_number
                )
                if (eff_entity_id, source_key) in seen_bank_keys:
                    bank_tx_skipped += 1
                    continue
                dup = db.execute(
                    select(BankTransaction.import_batch_id).where(
                        BankTransaction.entity_id == eff_entity_id,
                        BankTransaction.source_system == "import",
                        BankTransaction.source_key == source_key,
                    )
                ).first()
                if dup is not None:
                    if identity and dup[0] == batch.id:
                        seen_bank_identities.add((eff_entity_id, identity))
                    seen_bank_keys.add((eff_entity_id, source_key))
                    bank_tx_skipped += 1
                    continue

                tx_date = _parse_iso_date(norm.get("biz_date") or raw_d.get("交易日期"))
                if not tx_date:
                    bank_tx_skipped += 1
                    continue

                raw_dir = (norm.get("direction") or raw_d.get("收支方向") or "").strip().lower()
                raw_amt_str = norm.get("amount_normalized") or norm.get("amount") or raw_d.get("金额") or "0"
                raw_amt = parse_decimal(raw_amt_str)
                if raw_amt == Decimal("0"):
                    bank_tx_skipped += 1
                    continue
                if any(k in raw_dir for k in ("收入", "转入", "收", "in", "credit", "贷")):
                    direction = "in"
                elif any(k in raw_dir for k in ("支出", "转出", "支", "out", "debit", "借")):
                    direction = "out"
                else:
                    direction = "in" if raw_amt > Decimal("0") else "out"

                curr = (norm.get("currency") or raw_d.get("币种") or ba.currency_code).strip().upper()
                if curr != "CNY":
                    raise AppError("CNY_REQUIRED", "仅支持人民币 CNY", status_code=400)
                if curr not in currencies:
                    curr = "CNY"
                amt = quantize_money(abs(raw_amt), minor_unit=currencies[curr])

                db.add(
                    BankTransaction(
                        entity_id=eff_entity_id,
                        bank_account_id=ba.id,
                        import_batch_id=batch.id,
                        evidence_file_id=batch.evidence_file_id,
                        tx_date=tx_date,
                        period_ym=tx_date.strftime("%Y-%m"),
                        direction=direction,
                        amount=amt,
                        currency_code=curr,
                        raw_summary=(norm.get("summary") or raw_d.get("摘要") or "").strip(),
                        counterparty_raw=(norm.get("counterparty") or raw_d.get("往来单位") or raw_d.get("对方户名") or "").strip()[:255],
                        raw_account_ref=acct_ref[:64],
                        source_system="import",
                        source_key=source_key[:128],
                        claim_status="unclaimed",
                        created_by=actor.id,
                    )
                )
                seen_bank_keys.add((eff_entity_id, source_key))
                if identity:
                    seen_bank_identities.add((eff_entity_id, identity))
                bank_tx_created += 1


    db.flush()

    # 银行流水导入后通过解耦事件钩子复核采购关联（支持订单号强匹配与金额/日期二级候选）。
    if bank_tx_created:
        from app.core.finance_hooks import emit_finance_evidence
        records_by_entity: dict[int, list[dict]] = {}
        for tx in db.scalars(select(BankTransaction).where(BankTransaction.import_batch_id.in_([b.id for b in batches]),
                                                           BankTransaction.direction == "out")).all():
            records_by_entity.setdefault(tx.entity_id, []).append({
                "text": tx.raw_summary or "",
                "amount": tx.amount,
                "date": tx.tx_date,
            })
        for eid, recs in records_by_entity.items():
            emit_finance_evidence(db, entity_id=eid, kind="bank_tx", records=recs, actor_id=actor.id)

    # Invoices are materialized only by the dedicated two-sheet preview/confirm flow.
    # Do not infer tax, counterparty, subject or red invoice links from generic rows.

    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="treasury.sync_from_imports",
        resource_type="treasury",
        resource_id=default_entity.id,
        after_snapshot={
            "batches_scanned": len(batches),
            "bank_transactions_created": bank_tx_created,
            "invoices_created": invoices_created,
            "red_invoices_linked": red_linked,
        },
        ip_address=actor.ip_address,
    )
    if commit:
        db.commit()
    else:
        db.flush()

    return ImportSyncResultOut(
        batches_scanned=len(batches),
        bank_accounts_created=bank_accounts_created,
        bank_transactions_created=bank_tx_created,
        bank_transactions_skipped=bank_tx_skipped,
        invoices_created=invoices_created,
        invoices_skipped=invoices_skipped,
        red_invoices_linked=red_linked,
        parties_created=parties_created,
    )


# ---------------------------------------------------------------------------
# Serializers
# ---------------------------------------------------------------------------

def serialize_bank_accounts(db: Session, rows: list[BankAccount]) -> list[BankAccountOut]:
    if not rows:
        return []
    acc_ids = {r.gl_account_id for r in rows}
    accs = {a.id: a for a in db.execute(select(Account).where(Account.id.in_(acc_ids))).scalars().all()}
    return [
        BankAccountOut(
            id=r.id,
            entity_id=r.entity_id,
            account_code=r.account_code,
            account_name=r.account_name,
            bank_name=r.bank_name,
            account_number_mask=r.account_number_mask,
            currency_code=r.currency_code,
            gl_account_id=r.gl_account_id,
            gl_account_code=accs[r.gl_account_id].code if r.gl_account_id in accs else None,
            is_active=r.is_active,
            created_at=r.created_at,
        )
        for r in rows
    ]


def serialize_bank_statements(db: Session, rows: list[BankStatement]) -> list[BankStatementOut]:
    if not rows:
        return []
    currencies = _get_currency_map(db)
    ba_ids = {r.bank_account_id for r in rows}
    bas = {b.id: b for b in db.execute(select(BankAccount).where(BankAccount.id.in_(ba_ids))).scalars().all()}
    return [
        BankStatementOut(
            id=r.id,
            entity_id=r.entity_id,
            bank_account_id=r.bank_account_id,
            bank_account_name=bas[r.bank_account_id].account_name if r.bank_account_id in bas else None,
            period_ym=r.period_ym,
            currency_code=r.currency_code,
            opening_balance=str(quantize_money(r.opening_balance, minor_unit=currencies.get(r.currency_code, 2))),
            closing_balance=str(quantize_money(r.closing_balance, minor_unit=currencies.get(r.currency_code, 2))),
            evidence_file_id=r.evidence_file_id,
            status=r.status,
            note=r.note,
            created_at=r.created_at,
        )
        for r in rows
    ]


def bank_tx_conditions(
    *,
    entity_id: int | None = None,
    bank_account_id: int | None = None,
    period_ym: str | None = None,
    claim_status: str | None = None,
    direction: str | None = None,
    keyword: str | None = None,
) -> list[Any]:
    """Shared SQL predicates so the list and its summary can never drift apart."""
    conditions: list[Any] = []
    if entity_id is not None:
        conditions.append(BankTransaction.entity_id == entity_id)
    if bank_account_id is not None:
        conditions.append(BankTransaction.bank_account_id == bank_account_id)
    if period_ym:
        conditions.append(BankTransaction.period_ym == period_ym)
    if claim_status:
        conditions.append(BankTransaction.claim_status == ("unclaimed" if claim_status=="linked" else claim_status))
        if claim_status == "linked":
            conditions.append(BankTransaction.journal_entry_id.is_not(None))
        elif claim_status == "unclaimed":
            from app.modules.ledger.archive_cutover import archived_condition
            conditions.extend([BankTransaction.journal_entry_id.is_(None), ~archived_condition(BankTransaction)])
    if direction:
        conditions.append(BankTransaction.direction == direction)
    if keyword and keyword.strip():
        like = f"%{keyword.strip()}%"
        conditions.append(
            or_(
                BankTransaction.source_key.ilike(like),
                BankTransaction.raw_summary.ilike(like),
                BankTransaction.counterparty_raw.ilike(like),
                BankTransaction.raw_account_ref.ilike(like),
            )
        )
    return conditions


def summarize_bank_transactions(
    db: Session,
    *,
    entity_id: int | None = None,
    bank_account_id: int | None = None,
    period_ym: str | None = None,
    claim_status: str | None = None,
    direction: str | None = None,
    keyword: str | None = None,
) -> BankTxSummaryOut:
    """Accurate workbench counters independent of the list page limit.

    Facet rules:
    - ``by_status`` ignores the status filter, so tab badges stay stable while browsing a status.
    - ``periods`` ignores period/status filters, so the month selector never collapses to itself.
    - ``total`` / ``by_direction`` / date range honor every filter, including status.
    """
    all_conditions = bank_tx_conditions(
        entity_id=entity_id,
        bank_account_id=bank_account_id,
        period_ym=period_ym,
        claim_status=claim_status,
        direction=direction,
        keyword=keyword,
    )
    status_conditions = bank_tx_conditions(
        entity_id=entity_id,
        bank_account_id=bank_account_id,
        period_ym=period_ym,
        direction=direction,
        keyword=keyword,
    )
    period_conditions = bank_tx_conditions(
        entity_id=entity_id,
        bank_account_id=bank_account_id,
        direction=direction,
        keyword=keyword,
    )

    from sqlalchemy import case
    from app.modules.ledger.archive_cutover import archived_condition
    status_key = case((archived_condition(BankTransaction), "archived"), ((BankTransaction.claim_status == "unclaimed") &
                       BankTransaction.journal_entry_id.is_not(None), "linked"),
                      else_=BankTransaction.claim_status).label("display_status")
    status_rows = db.execute(
        select(status_key, func.count(BankTransaction.id))
        .where(*status_conditions)
        .group_by(status_key)
    ).all()
    period_rows = db.execute(
        select(BankTransaction.period_ym, func.count(BankTransaction.id))
        .where(*period_conditions)
        .group_by(BankTransaction.period_ym)
        .order_by(BankTransaction.period_ym.desc())
    ).all()
    dir_rows = db.execute(
        select(
            BankTransaction.direction,
            BankTransaction.currency_code,
            func.coalesce(func.sum(BankTransaction.amount), 0),
        )
        .where(*all_conditions)
        .group_by(BankTransaction.direction, BankTransaction.currency_code)
        .order_by(BankTransaction.direction, BankTransaction.currency_code)
    ).all()
    total = db.execute(select(func.count(BankTransaction.id)).where(*all_conditions)).scalar_one()
    earliest, latest = db.execute(
        select(func.min(BankTransaction.tx_date), func.max(BankTransaction.tx_date)).where(*all_conditions)
    ).one()

    currencies = _get_currency_map(db)
    by_direction = [
        BankTxDirectionTotalOut(
            direction=row_direction,
            currency_code=row_currency,
            total_amount=str(quantize_money(row_total, minor_unit=currencies.get(row_currency, 2))),
        )
        for row_direction, row_currency, row_total in dir_rows
    ]

    return BankTxSummaryOut(
        total=int(total or 0),
        by_status={str(row_status): int(row_count) for row_status, row_count in status_rows},
        by_direction=by_direction,
        periods=[
            BankTxPeriodCountOut(period_ym=str(row_period), count=int(row_count))
            for row_period, row_count in period_rows
        ],
        earliest_date=earliest,
        latest_date=latest,
    )


def _bank_original_rows(
    db: Session, rows: list[BankTransaction], storage: StorageBackend | None = None
) -> dict[int, tuple[list[str], list[str], str, str]]:
    """Reconstruct source presentation from hash-verified original bytes, not normalized fields."""
    from app.core.config import get_settings
    from app.core.storage import get_storage_backend
    from app.modules.evidence.service import download_evidence_bytes
    from app.modules.evidence.original_view import bank_source_grid
    batch_ids = {row.import_batch_id for row in rows if row.import_batch_id is not None}
    if not batch_ids:
        return {}
    batches = {b.id: b for b in db.execute(select(ImportBatch).where(ImportBatch.id.in_(batch_ids))).scalars()}
    file_ids = {b.evidence_file_id for b in batches.values()}
    evidence_files = (
        {f.id: f for f in db.execute(select(EvidenceFile).where(EvidenceFile.id.in_(file_ids))).scalars()}
        if file_ids else {}
    )
    by_key = {}
    for staged, raw in db.execute(
        select(ImportStagedRow, ImportRawRow).join(ImportRawRow, ImportRawRow.id == ImportStagedRow.raw_row_id)
        .where(ImportStagedRow.batch_id.in_(batch_ids), ImportStagedRow.validation_status.in_(("valid", "warning")))
        .order_by(ImportStagedRow.row_number)
    ):
        norm = staged.normalized_data or {}
        legacy_key = str(staged.source_key or norm.get("source_key") or f"batch{staged.batch_id}:r{staged.row_number}").strip()[:128]
        by_key.setdefault((staged.batch_id, legacy_key), (raw, norm))
        stable_key = _resolve_bank_import_source_key(staged.source_key, norm, {}, staged.batch_id, staged.row_number)
        if stable_key != legacy_key:
            by_key.setdefault((staged.batch_id, stable_key), (raw, norm))
    result = {}
    grids = {}
    reader = RawPayloadReader(storage)
    for tx in rows:
        batch = batches.get(tx.import_batch_id)
        entry = by_key.get((tx.import_batch_id, tx.source_key))
        if not batch or not entry or batch.evidence_file_id != tx.evidence_file_id:
            continue
        raw, norm = entry
        cells = norm.get(BANK_DISPLAY_KEY)
        headers = (batch.summary_json or {}).get(BANK_HEADERS_KEY)
        if BANK_DISPLAY_KEY in norm:
            if isinstance(cells, list) and isinstance(headers, list) and headers:
                source_file=evidence_files.get(batch.evidence_file_id)
                result[tx.id]=(headers + [""] * max(0,len(cells)-len(headers)),cells,
                               batch.batch_code,source_file.original_filename if source_file else "")
            # A None display means no safe original presentation was found at import.
            continue
        if batch.evidence_file_id not in grids:
            try:
                backend = storage or get_storage_backend(get_settings())
                ef, data = download_evidence_bytes(db, backend, batch.evidence_file_id)
                grids[batch.evidence_file_id] = bank_source_grid(data, ef.original_filename)
            except Exception:
                # Historical missing or unsupported originals remain visible as system records.
                grids[batch.evidence_file_id] = ([], [])
        headers, original = grids[batch.evidence_file_id]
        index = raw.row_number - 1
        if headers and 0 <= index < len(original):
            cells, parsed = original[index]
            if parsed == reader.read(raw):
                # Extra cells without a header must still remain visible.
                source_file = evidence_files.get(batch.evidence_file_id)
                result[tx.id] = (
                    headers + [""] * max(0, len(cells) - len(headers)),
                    cells,
                    batch.batch_code,
                    source_file.original_filename if source_file else "",
                )
    return result


def serialize_bank_transactions(
    db: Session, rows: list[BankTransaction], storage: StorageBackend | None = None
) -> list[BankTransactionOut]:
    if not rows:
        return []
    from app.modules.ledger.archive_cutover import enabled, START
    archived = enabled(db, 1) if any(r.entity_id == 1 and r.period_ym < START for r in rows) else False
    original_rows = _bank_original_rows(db, rows, storage)
    currencies = _get_currency_map(db)
    ba_ids = {r.bank_account_id for r in rows}
    ba_ids |= {r.counter_bank_account_id for r in rows if r.counter_bank_account_id is not None}
    party_ids = {r.party_id for r in rows if r.party_id is not None}
    tx_ids = [r.id for r in rows]
    bas = {b.id: b for b in db.execute(select(BankAccount).where(BankAccount.id.in_(ba_ids))).scalars().all()}
    parties = {p.id: p for p in db.execute(select(Party).where(Party.id.in_(party_ids))).scalars().all()} if party_ids else {}

    alloc_rows = (
        db.execute(
            select(BankTxAllocation)
            .where(BankTxAllocation.bank_tx_id.in_(tx_ids))
            .order_by(BankTxAllocation.bank_tx_id, BankTxAllocation.line_no)
        )
        .scalars()
        .all()
    )
    alloc_acc_ids = {a.account_id for a in alloc_rows}
    alloc_party_ids = {a.party_id for a in alloc_rows if a.party_id is not None}
    accs = {a.id: a for a in db.execute(select(Account).where(Account.id.in_(alloc_acc_ids))).scalars().all()} if alloc_acc_ids else {}
    alloc_parties = (
        {p.id: p for p in db.execute(select(Party).where(Party.id.in_(alloc_party_ids))).scalars().all()}
        if alloc_party_ids
        else {}
    )
    alloc_map: dict[int, list[BankTxAllocationOut]] = {}
    tx_minor = {r.id: currencies.get(r.currency_code, 2) for r in rows}
    for a in alloc_rows:
        acc = accs.get(a.account_id)
        alloc_map.setdefault(a.bank_tx_id, []).append(
            BankTxAllocationOut(
                id=a.id,
                line_no=a.line_no,
                account_id=a.account_id,
                account_code=acc.code if acc else None,
                account_name=acc.name if acc else None,
                account_category=acc.category if acc else None,
                amount=str(quantize_money(a.amount, minor_unit=tx_minor.get(a.bank_tx_id, 2))),
                business_line_id=a.business_line_id,
                project_id=a.project_id,
                party_id=a.party_id,
                party_name=alloc_parties[a.party_id].name if a.party_id in alloc_parties else None,
                memo=a.memo,
                journal_entry_id=a.journal_entry_id,
            )
        )

    return [
        BankTransactionOut(
            id=r.id,
            entity_id=r.entity_id,
            bank_account_id=r.bank_account_id,
            bank_account_code=bas[r.bank_account_id].account_code if r.bank_account_id in bas else None,
            bank_account_name=bas[r.bank_account_id].account_name if r.bank_account_id in bas else None,
            import_batch_id=r.import_batch_id,
            evidence_file_id=r.evidence_file_id,
            original_headers=original_rows[r.id][0] if r.id in original_rows else None,
            original_cells=original_rows[r.id][1] if r.id in original_rows else None,
            source_batch_code=original_rows[r.id][2] if r.id in original_rows else None,
            source_file_name=original_rows[r.id][3] if r.id in original_rows else None,
            tx_date=r.tx_date,
            period_ym=r.period_ym,
            direction=r.direction,
            amount=str(quantize_money(r.amount, minor_unit=currencies.get(r.currency_code, 2))),
            currency_code=r.currency_code,
            raw_summary=r.raw_summary,
            counterparty_raw=r.counterparty_raw,
            raw_account_ref=r.raw_account_ref,
            source_system=r.source_system,
            source_key=r.source_key,
            archived=archived and r.entity_id == 1 and r.period_ym < START,
            claim_status=r.claim_status,
            accounting_mode=r.accounting_mode,
            counter_bank_account_id=r.counter_bank_account_id,
            counter_bank_account_code=bas[r.counter_bank_account_id].account_code
            if r.counter_bank_account_id in bas
            else None,
            counter_bank_account_name=bas[r.counter_bank_account_id].account_name
            if r.counter_bank_account_id in bas
            else None,
            business_line_id=r.business_line_id,
            project_id=r.project_id,
            party_id=r.party_id,
            party_name=parties[r.party_id].name if r.party_id in parties else None,
            claimed_subledger_item_id=r.claimed_subledger_item_id,
            subledger_settlement_id=r.subledger_settlement_id,
            journal_entry_id=r.journal_entry_id,
            allocations=alloc_map.get(r.id, []),
            processing_memo=r.processing_memo,
            claimed_by=r.claimed_by,
            claimed_at=r.claimed_at,
            created_at=r.created_at,
        )
        for r in rows
    ]


def invoice_pair_hints(db, ids):
    """Reference only. Never count a candidate as a confirmed offset."""
    from sqlalchemy.orm import aliased
    red, blue = aliased(Invoice), aliased(Invoice)
    hints = {}
    from .invoice_anomalies import extract_original_ref
    query = select(red.id, red.invoice_no, blue.id, blue.invoice_no, blue.issue_date, red.remark).select_from(red).join(
        blue, (blue.entity_id == red.entity_id) & (blue.direction == red.direction)
        & (blue.counterparty_name == red.counterparty_name) & (blue.currency_code == red.currency_code)
        & (blue.issue_date <= red.issue_date) & (blue.total_amount == -red.total_amount)
        & (blue.tax_amount == -red.tax_amount) & (blue.amount_excl_tax == -red.amount_excl_tax)
    ).where(
        red.is_red.is_(True), blue.is_red.is_(False), red.tax_status != "void", blue.tax_status != "void",
        red.original_invoice_id.is_(None), (red.original_invoice_no.is_(None) | (red.original_invoice_no == "")),
        func.trim(red.counterparty_name) != "", (red.id.in_(ids) | blue.id.in_(ids)),
        ~select(Invoice.id).where(Invoice.original_invoice_id == blue.id, Invoice.is_red.is_(True),
                                  Invoice.tax_status != "void").exists()
    ).order_by(blue.issue_date.desc(), blue.id.desc(), red.id.desc())
    for rid, rno, bid, bno, day, note in db.execute(query):
        if extract_original_ref(note)[1]:
            continue
        hints.setdefault(rid, []).append(f"{day} · {bno}")
        hints.setdefault(bid, []).append(rno)
    return hints


def serialize_invoices(db: Session, rows: list[Invoice]) -> list[InvoiceOut]:
    from .invoice_anomalies import extract_original_ref
    if not rows:
        return []
    currencies = _get_currency_map(db)
    inv_ids = [r.id for r in rows]
    lines = db.execute(
        select(InvoiceLine).where(InvoiceLine.invoice_id.in_(inv_ids)).order_by(InvoiceLine.invoice_id, InvoiceLine.line_no)
    ).scalars().all()
    lines_map: dict[int, list[InvoiceLineOut]] = {}
    inv_curr = {r.id: currencies.get(r.currency_code, 2) for r in rows}
    for ln in lines:
        m = inv_curr.get(ln.invoice_id, 2)
        lines_map.setdefault(ln.invoice_id, []).append(
            InvoiceLineOut(
                id=ln.id,
                line_no=ln.line_no,
                item_name=ln.item_name,
                tax_rate=str(quantize_tax_rate(ln.tax_rate)),
                amount_excl_tax=str(quantize_money(ln.amount_excl_tax, minor_unit=m)),
                tax_amount=str(quantize_money(ln.tax_amount, minor_unit=m)),
                total_amount=str(quantize_money(ln.total_amount, minor_unit=m)),
            )
        )

    # One round trip resolves linked-subledger totals, active advance binding
    # flags and red-invoice offsets for the page.
    combined = [
        select(
            literal("link").label("kind"),
            InvoiceSubledgerLink.invoice_id.label("invoice_id"),
            func.coalesce(func.sum(InvoiceSubledgerLink.linked_amount), 0).label("amount"),
            cast(null(), String).label("ref"),
        )
        .where(InvoiceSubledgerLink.invoice_id.in_(inv_ids))
        .group_by(InvoiceSubledgerLink.invoice_id),
        select(
            literal("bound").label("kind"),
            PersonalAdvanceItem.invoice_id.label("invoice_id"),
            cast(null(), Numeric).label("amount"),
            cast(null(), String).label("ref"),
        )
        .where(
            PersonalAdvanceItem.invoice_id.in_(inv_ids),
            PersonalAdvanceItem.is_active_binding.is_(True),
        ),
    ]
    blue_ids = [r.id for r in rows if not r.is_red]
    if blue_ids:
        combined.append(
            select(
                literal("red").label("kind"),
                Invoice.original_invoice_id.label("invoice_id"),
                func.abs(Invoice.total_amount).label("amount"),
                Invoice.invoice_no.label("ref"),
            ).where(
                Invoice.original_invoice_id.in_(blue_ids),
                Invoice.is_red.is_(True),
                Invoice.tax_status != "void",
            )
        )
    link_sums: dict[int, Decimal] = {}
    bound_ids: set[int] = set()
    red_refs_map: dict[int, list[str]] = {}
    red_sum_map: dict[int, Decimal] = {}
    for kind, inv_id, amount, ref in db.execute(union_all(*combined)).all():
        if inv_id is None:
            continue
        inv_id = int(inv_id)
        if kind == "link":
            link_sums[inv_id] = amount
        elif kind == "bound":
            bound_ids.add(inv_id)
        else:
            red_refs_map.setdefault(inv_id, []).append(ref)
            red_sum_map[inv_id] = red_sum_map.get(inv_id, Decimal("0")) + abs(Decimal(amount))

    from app.modules.business_bridge.models import alloc
    unmirrored_ids = [r.id for r in rows]
    alloc_line_map: dict[int, int] = {}
    if unmirrored_ids:
        by_inv: dict[int, list[tuple[int, Decimal, Decimal]]] = {}
        for iid, bl_id, net, tax in db.execute(
            select(alloc.c.invoice_id, alloc.c.business_line_id, alloc.c.net, alloc.c.tax)
            .where(alloc.c.invoice_id.in_(unmirrored_ids), alloc.c.active.is_(True))
            .order_by(alloc.c.id)
        ).all():
            by_inv.setdefault(int(iid), []).append((int(bl_id), Decimal(net), Decimal(tax)))
        inv_by_id = {r.id: r for r in rows}
        for iid, parts in by_inv.items():
            inv = inv_by_id[iid]
            if len(parts) == 1 and parts[0][1] == inv.amount_excl_tax and parts[0][2] == inv.tax_amount:
                alloc_line_map[iid] = parts[0][0]

    party_ids = {r.party_id for r in rows if r.party_id is not None}
    party_tax_map: dict[int, str | None] = {}
    if party_ids:
        for pid, tax_id in db.execute(select(Party.id, Party.tax_id).where(Party.id.in_(party_ids))).all():
            party_tax_map[int(pid)] = tax_id

    out: list[InvoiceOut] = []
    for r in rows:
        m = inv_curr.get(r.id, 2)
        if r.is_red:
            red_offset_status = "red"
            red_flushed_amt = abs(Decimal(r.total_amount))
            red_offset_nos = [r.original_invoice_no] if r.original_invoice_no else []
        else:
            red_flushed_amt = red_sum_map.get(r.id, Decimal("0"))
            if red_flushed_amt <= Decimal("0"):
                red_offset_status = "none"
            elif red_flushed_amt >= Decimal(r.total_amount):
                red_offset_status = "full"
            else:
                red_offset_status = "partial"
            red_offset_nos = red_refs_map.get(r.id, [])
        out.append(
            InvoiceOut(
                id=r.id,
                entity_id=r.entity_id,
                direction=r.direction,
                invoice_no=r.invoice_no,
                invoice_code=r.invoice_code,
                invoice_type=r.invoice_type,
                is_red=r.is_red,
                original_invoice_id=r.original_invoice_id,
                original_invoice_no=r.original_invoice_no or (extract_original_ref(r.remark)[1] if r.is_red else None),
                issue_date=r.issue_date,
                period_ym=r.period_ym,
                party_id=r.party_id,
                counterparty_name=r.counterparty_name,
                counterparty_tax_id=party_tax_map.get(r.party_id) if r.party_id is not None else None,
                currency_code=r.currency_code,
                exchange_rate=str(quantize_rate(r.exchange_rate)),
                amount_excl_tax=str(quantize_money(r.amount_excl_tax, minor_unit=m)),
                tax_amount=str(quantize_money(r.tax_amount, minor_unit=m)),
                total_amount=str(quantize_money(r.total_amount, minor_unit=m)),
                base_amount_excl_tax=str(quantize_money(r.base_amount_excl_tax, minor_unit=2)),
                base_tax_amount=str(quantize_money(r.base_tax_amount, minor_unit=2)),
                base_total_amount=str(quantize_money(r.base_total_amount, minor_unit=2)),
                tax_status=r.tax_status,
                tax_cert_period_ym=r.tax_cert_period_ym,
                tax_cert_note=r.tax_cert_note,
                business_line_id=alloc_line_map.get(r.id, r.business_line_id),
                project_id=r.project_id,
                source_order_refs=r.source_order_refs or [],
                remark=r.remark,
                import_batch_id=r.import_batch_id,
                evidence_file_id=r.evidence_file_id,
                linked_subledger_total=str(quantize_money(link_sums.get(r.id, Decimal("0")), minor_unit=m)),
                bound_to_advance=r.id in bound_ids,
                red_offset_status=red_offset_status,
                red_flushed_amount=str(quantize_money(red_flushed_amt, minor_unit=m)),
                red_offset_invoice_nos=red_offset_nos,
                lines=lines_map.get(r.id, []),
                created_at=r.created_at,
            )
        )
    return out


def serialize_operating_expenses(db: Session, rows: list[OperatingExpense]) -> list[OperatingExpenseOut]:
    if not rows:
        return []
    currencies = _get_currency_map(db)
    exp_ids = [r.id for r in rows]
    allocs = db.execute(
        select(ExpenseAllocation).where(ExpenseAllocation.expense_id.in_(exp_ids)).order_by(ExpenseAllocation.id)
    ).scalars().all()
    acc_ids = {r.account_id for r in rows}
    bl_ids = {r.business_line_id for r in rows if r.business_line_id} | {
        a.target_business_line_id for a in allocs if a.target_business_line_id
    }
    accs = {a.id: a for a in db.execute(select(Account).where(Account.id.in_(acc_ids))).scalars().all()}
    bls = {b.id: b for b in db.execute(select(BusinessLine).where(BusinessLine.id.in_(bl_ids))).scalars().all()} if bl_ids else {}

    exp_minor = {r.id: currencies.get(r.currency_code, 2) for r in rows}
    allocs_map: dict[int, list[ExpenseAllocationOut]] = {}
    for a in allocs:
        m = exp_minor.get(a.expense_id, 2)
        allocs_map.setdefault(a.expense_id, []).append(
            ExpenseAllocationOut(
                id=a.id,
                allocation_no=a.allocation_no,
                expense_id=a.expense_id,
                allocation_date=a.allocation_date,
                period_ym=a.period_ym,
                target_business_line_id=a.target_business_line_id,
                target_business_line_name=bls[a.target_business_line_id].name if a.target_business_line_id in bls else None,
                target_project_id=a.target_project_id,
                allocation_ratio=str(quantize_tax_rate(a.allocation_ratio)),
                allocated_amount=str(quantize_money(a.allocated_amount, minor_unit=m)),
                status=a.status,
                journal_entry_id=a.journal_entry_id,
                recall_journal_entry_id=a.recall_journal_entry_id,
                memo=a.memo,
                created_at=a.created_at,
            )
        )

    return [
        OperatingExpenseOut(
            id=r.id,
            expense_no=r.expense_no,
            entity_id=r.entity_id,
            expense_date=r.expense_date,
            period_ym=r.period_ym,
            account_id=r.account_id,
            account_code=accs[r.account_id].code if r.account_id in accs else None,
            account_name=accs[r.account_id].name if r.account_id in accs else None,
            business_line_id=r.business_line_id,
            business_line_name=bls[r.business_line_id].name if r.business_line_id in bls else None,
            party_id=r.party_id,
            invoice_id=r.invoice_id,
            currency_code=r.currency_code,
            amount=str(quantize_money(r.amount, minor_unit=exp_minor[r.id])),
            allocated_amount=str(quantize_money(r.allocated_amount, minor_unit=exp_minor[r.id])),
            remaining_amount=str(quantize_money(r.amount - r.allocated_amount, minor_unit=exp_minor[r.id])),
            allocation_status=r.allocation_status,
            description=r.description,
            journal_entry_id=r.journal_entry_id,
            allocations=allocs_map.get(r.id, []),
            created_at=r.created_at,
        )
        for r in rows
    ]


def serialize_personal_advances(db: Session, rows: list[PersonalAdvance]) -> list[PersonalAdvanceOut]:
    if not rows:
        return []
    currencies = _get_currency_map(db)
    adv_ids = [r.id for r in rows]
    items = db.execute(
        select(PersonalAdvanceItem).where(PersonalAdvanceItem.advance_id.in_(adv_ids)).order_by(PersonalAdvanceItem.line_no)
    ).scalars().all()
    emp_ids = {r.employee_party_id for r in rows}
    inv_ids = {it.invoice_id for it in items}
    acc_ids = {it.expense_account_id for it in items if it.expense_account_id}

    emps = {p.id: p for p in db.execute(select(Party).where(Party.id.in_(emp_ids))).scalars().all()}
    invs = {i.id: i for i in db.execute(select(Invoice).where(Invoice.id.in_(inv_ids))).scalars().all()} if inv_ids else {}
    accs = {a.id: a for a in db.execute(select(Account).where(Account.id.in_(acc_ids))).scalars().all()} if acc_ids else {}
    adv_minor = {r.id: currencies.get(r.currency_code, 2) for r in rows}

    items_map: dict[int, list[PersonalAdvanceItemOut]] = {}
    for it in items:
        inv = invs.get(it.invoice_id)
        acc = accs.get(it.expense_account_id) if it.expense_account_id else None
        items_map.setdefault(it.advance_id, []).append(
            PersonalAdvanceItemOut(
                id=it.id,
                line_no=it.line_no,
                invoice_id=it.invoice_id,
                invoice_no=inv.invoice_no if inv else None,
                counterparty_name=inv.counterparty_name if inv else None,
                claim_mode=it.claim_mode,
                expense_account_id=it.expense_account_id,
                expense_account_code=acc.code if acc else None,
                target_ap_subledger_id=it.target_ap_subledger_id,
                business_line_id=it.business_line_id,
                project_id=it.project_id,
                amount=str(quantize_money(it.amount, minor_unit=adv_minor[it.advance_id])),
                is_active_binding=it.is_active_binding,
                memo=it.memo,
            )
        )

    return [
        PersonalAdvanceOut(
            id=r.id,
            advance_no=r.advance_no,
            entity_id=r.entity_id,
            employee_party_id=r.employee_party_id,
            employee_name=emps[r.employee_party_id].name if r.employee_party_id in emps else None,
            claim_date=r.claim_date,
            period_ym=r.period_ym,
            currency_code=r.currency_code,
            total_amount=str(quantize_money(r.total_amount, minor_unit=adv_minor[r.id])),
            status=r.status,
            employee_subledger_item_id=r.employee_subledger_item_id,
            journal_entry_id=r.journal_entry_id,
            memo=r.memo,
            items=items_map.get(r.id, []),
            created_at=r.created_at,
        )
        for r in rows
    ]


def serialize_tax_reconciliations(db: Session, rows: list[TaxReconciliationPeriod]) -> list[TaxReconPeriodOut]:
    if not rows:
        return []
    recon_ids = [r.id for r in rows]
    offsets = db.execute(
        select(TaxUnbilledOffset, TaxUnbilledCohort.source_period_ym)
        .join(TaxUnbilledCohort, TaxUnbilledCohort.id == TaxUnbilledOffset.cohort_id)
        .where(TaxUnbilledOffset.reconciliation_period_id.in_(recon_ids))
        .order_by(TaxUnbilledOffset.id)
    ).all()
    off_map: dict[int, list[TaxUnbilledOffsetOut]] = {}
    for off, src_ym in offsets:
        off_map.setdefault(off.reconciliation_period_id, []).append(
            TaxUnbilledOffsetOut(
                id=off.id,
                reconciliation_period_id=off.reconciliation_period_id,
                cohort_id=off.cohort_id,
                cohort_source_period_ym=src_ym,
                offset_period_ym=off.offset_period_ym,
                offset_amount=str(quantize_money(off.offset_amount, minor_unit=2)),
                created_at=off.created_at,
            )
        )
    return [
        TaxReconPeriodOut(
            id=r.id,
            entity_id=r.entity_id,
            period_ym=r.period_ym,
            tax_rate=str(quantize_tax_rate(r.tax_rate)),
            taxable_sales_excl_tax=str(quantize_money(r.taxable_sales_excl_tax, minor_unit=2)),
            blue_output_excl_tax=str(quantize_money(r.blue_output_excl_tax, minor_unit=2)),
            red_output_excl_tax=str(quantize_money(r.red_output_excl_tax, minor_unit=2)),
            net_invoiced_excl_tax=str(quantize_money(r.net_invoiced_excl_tax, minor_unit=2)),
            unbilled_adjustment=str(quantize_money(r.unbilled_adjustment, minor_unit=2)),
            closing_unbilled_pool=str(quantize_money(r.closing_unbilled_pool, minor_unit=2)),
            unbilled_tax_adjustment=str(unbilled_tax_amount(r.unbilled_adjustment, r.tax_rate)),
            closing_unbilled_tax=str(unbilled_tax_amount(r.closing_unbilled_pool, r.tax_rate)),
            evidence_file_id=r.evidence_file_id,
            status=r.status,
            journal_entry_id=r.journal_entry_id,
            note=r.note,
            offsets=off_map.get(r.id, []),
            created_at=r.created_at,
        )
        for r in rows
    ]


def serialize_tax_cohorts(rows: list[TaxUnbilledCohort]) -> list[TaxUnbilledCohortOut]:
    return [
        TaxUnbilledCohortOut(
            id=r.id,
            entity_id=r.entity_id,
            source_period_ym=r.source_period_ym,
            tax_rate=str(quantize_tax_rate(r.tax_rate)),
            original_amount=str(quantize_money(r.original_amount, minor_unit=2)),
            remaining_amount=str(quantize_money(r.remaining_amount, minor_unit=2)),
            reconciliation_period_id=r.reconciliation_period_id,
            note=r.note,
            created_at=r.created_at,
        )
        for r in rows
    ]


def register_l3_approval_handlers() -> None:
    ledger_service.register_approval_handler(
        "bank_settlement",
        on_approve=_on_approve_bank_settlement,
        on_reject=_on_reject_bank_settlement,
    )
    ledger_service.register_approval_handler(
        "tax_cert_change",
        on_approve=_on_approve_tax_cert_change,
    )
    ledger_service.register_approval_handler(
        "personal_advance_post",
        on_approve=_on_approve_personal_advance,
        on_reject=_on_reject_personal_advance,
    )
    for _mode_type in ("bank_tx_direct", "bank_tx_transfer", "bank_tx_reclass"):
        _approve, _reject = _make_draft_handlers(_mode_type)
        ledger_service.register_approval_handler(_mode_type, on_approve=_approve, on_reject=_reject)


# Register immediately on module import (L3 -> L2 unidirectional)
register_l3_approval_handlers()
