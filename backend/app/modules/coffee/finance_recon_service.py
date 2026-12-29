"""Conservative read-only reconciliation between Coffee PurchaseSources and public Treasury records."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, func, inspect as sa_inspect, select
from sqlalchemy.orm import Session, aliased

from app.core.errors import AppError
from app.core.finance_hooks import register_finance_evidence_listener
from app.core.precision import quantize_money
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import Party
from app.modules.foundation.service import write_audit_log
from app.modules.treasury.models import (
    BankTransaction,
    Invoice,
    OperatingExpense,
    PersonalAdvance,
    PersonalAdvanceItem,
)

from app.modules.ledger.models import JournalEntry

from .models import CoffeePurchaseFinanceLink, GoodsReceipt, GoodsReceiptLine, PurchaseSource
from .invoice_pool import (
    _coffee_cap_subqueries,
    _coffee_cap_value,
    coffee_invoice_cap,
    coffee_invoice_caps_batch,
    load_invoices_with_caps,
)
from .order_reference import contains_order_reference
from .schemas import (
    FinanceCandidateOut,
    FinanceCheckSummaryOut,
    FinanceLinkCreateRequest,
    FinanceLinkRecordOut,
    FinanceReconciliationDetailOut,
)

FINANCE_READ_ROLES = {"owner", "finance_approver", "finance_clerk", "viewer"}
FINANCE_WRITE_ROLES = {"owner", "finance_approver", "finance_clerk"}


def _can_read_finance(actor: CurrentUser | None) -> bool:
    if actor is None:
        return True
    return bool(actor.roles & FINANCE_READ_ROLES)


def _require_finance_write(actor: CurrentUser) -> None:
    if not (actor.roles & FINANCE_WRITE_ROLES):
        raise AppError("FORBIDDEN", "仅财务授权人员可关联或解除采购财务记录", status_code=403)


def _party_name_map(db: Session, party_ids: set[int]) -> dict[int, str]:
    if not party_ids:
        return {}
    rows = db.execute(select(Party.id, Party.name).where(Party.id.in_(party_ids))).all()
    return {pid: name for pid, name in rows}


def _reference_only(link: CoffeePurchaseFinanceLink) -> bool:
    return link.status == "pending_confirm" and link.match_mode == "manual" and link.linked_amount == 0


def _adv_status_label(st: str) -> str:
    return {
        "draft": "草稿(未提交)",
        "pending_approval": "审核中",
        "posted": "已批准(待付款)",
        "settled": "已付款",
        "rejected": "已驳回",
    }.get(st, st)


def _inv_status_label(inv: Invoice) -> str:
    if inv.is_red:
        return "红字发票"
    return {
        "pending": "待认证",
        "verified_deductible": "已认证可抵扣",
        "non_deductible": "不可抵扣",
        "void": "作废",
    }.get(inv.tax_status, inv.tax_status)


def _bank_status_label(st: str) -> str:
    return {
        "unclaimed": "待认领",
        "pending_approval": "认领审批中",
        "claimed_subledger": "已核销子账",
        "claimed_suspense": "暂挂往来",
        "claimed_direct": "已确认支出",
        "claimed_transfer": "内部划转",
        "ignored": "已忽略",
    }.get(st, st)


def _is_non_historical_posted_je(db: Session, je_id: int | None) -> bool:
    if not je_id:
        return False
    je_src = db.scalar(select(JournalEntry.source_type).where(JournalEntry.id == je_id))
    return not str(je_src or "").startswith("lemon_backfill:")


def _upsert_auto_link(
    db: Session,
    *,
    source: PurchaseSource,
    link_kind: str,
    target_id: int,
    linked_amount: Decimal | None,
    match_mode: str,
    match_basis: str,
    status: str,
    actor_id: int,
) -> None:
    model = {"invoice": Invoice, "bank_tx": BankTransaction, "personal_advance": PersonalAdvance,
             "operating_expense": OperatingExpense}[link_kind]
    if link_kind == "invoice":
        from app.modules.business_bridge.router import lock_invoice_families
        lock_invoice_families(db, [target_id])
    target = db.get(model, target_id, with_for_update=True, populate_existing=True)
    if not target or target.currency_code != "CNY" or source.currency_code != "CNY":
        return
    # A claim or reversal may have changed the target while waiting for its lock.
    if target.entity_id != source.entity_id:
        return
    if link_kind == "bank_tx" and (target.direction != "out" or target.claim_status in {"ignored", "claimed_transfer"}):
        return
    if link_kind == "personal_advance" and target.status == "rejected":
        return
    if link_kind == "invoice" and (target.direction != "input" or target.is_red or target.tax_status == "void"):
        return
    if link_kind == "invoice" and (_is_non_historical_posted_je(db, target.journal_entry_id) or coffee_invoice_cap(db, target) <= 0):
        return
    if status == "active" and (not linked_amount or linked_amount > _available(db, link_kind, target, source.id)):
        status, match_mode = "pending_confirm", "candidate"
    if status == "pending_confirm":
        match_mode = "candidate"
    existing = db.execute(
        select(CoffeePurchaseFinanceLink).where(
            CoffeePurchaseFinanceLink.purchase_source_id == source.id,
            CoffeePurchaseFinanceLink.link_kind == link_kind,
            CoffeePurchaseFinanceLink.target_id == target_id,
            CoffeePurchaseFinanceLink.status != "released",
        )
    ).scalar_one_or_none()
    if existing:
        # Only upgrade an automatically generated candidate when stronger evidence arrives.
        if existing.status == "pending_confirm" and existing.match_mode == "candidate" and status == "active":
            before = {"status": existing.status, "match_mode": existing.match_mode, "amount": str(existing.linked_amount)}
            existing.status = status
            existing.match_mode = match_mode
            existing.match_basis = match_basis[:500]
            existing.linked_amount = linked_amount
            write_audit_log(db, actor_user_id=actor_id, actor_username="system",
                            action="coffee.purchase_finance.auto_upgrade", resource_type="purchase_finance_link",
                            resource_id=existing.id, before_snapshot=before,
                            after_snapshot={"status": status, "match_mode": match_mode, "amount": str(linked_amount), "basis": match_basis})
            db.flush()
        return
    # Also do not re-create if user explicitly released this exact candidate before
    released_before = db.execute(
        select(CoffeePurchaseFinanceLink.id).where(
            CoffeePurchaseFinanceLink.purchase_source_id == source.id,
            CoffeePurchaseFinanceLink.link_kind == link_kind,
            CoffeePurchaseFinanceLink.target_id == target_id,
            CoffeePurchaseFinanceLink.status == "released",
        )
    ).first()
    if released_before:
        return
    db.add(
        CoffeePurchaseFinanceLink(
            entity_id=source.entity_id,
            purchase_source_id=source.id,
            link_kind=link_kind,
            target_id=target_id,
            linked_amount=linked_amount,
            match_mode=match_mode,
            match_basis=match_basis[:500],
            status=status,
            created_by=actor_id,
        )
    )
    db.flush()


def _available(db, kind, target, exclude_source_id=None, *, precomputed_total: Decimal | None = None):
    if target.currency_code != "CNY":
        return Decimal("0")
    if precomputed_total is not None:
        total = precomputed_total
    elif kind == "invoice":
        total = coffee_invoice_cap(db, target)
    elif kind == "personal_advance":
        total = target.total_amount if target.status != "rejected" else Decimal("0")
    else:
        total = target.amount
    q = select(func.sum(CoffeePurchaseFinanceLink.linked_amount)).where(
        CoffeePurchaseFinanceLink.link_kind == kind,
        CoffeePurchaseFinanceLink.target_id == target.id,
        CoffeePurchaseFinanceLink.status == "active",
    )
    if exclude_source_id is not None:
        q = q.where(CoffeePurchaseFinanceLink.purchase_source_id != exclude_source_id)
    return max(Decimal("0"), total - (db.scalar(q) or Decimal("0")))


def _invoice_available_amount(db, inv, exclude_source_id=None, *, precomputed_cap: Decimal | None = None):
    return Decimal("0") if inv.is_red else _available(db, "invoice", inv, exclude_source_id, precomputed_total=precomputed_cap)


def _invoice_available_amounts_batch(
    db: Session,
    invoices: list[Invoice],
    exclude_source_id: int | None = None,
) -> tuple[dict[int, Decimal], dict[int, Decimal]]:
    """Return (available_by_inv_id, cap_by_inv_id) for N invoices in at most 2 SQL queries."""
    if not invoices:
        return {}, {}
    caps = coffee_invoice_caps_batch(db, invoices)
    blue_ids = [inv.id for inv in invoices if not inv.is_red and inv.currency_code == "CNY"]
    used_by_id: dict[int, Decimal] = {}
    if blue_ids:
        q = (
            select(
                CoffeePurchaseFinanceLink.target_id,
                func.coalesce(func.sum(CoffeePurchaseFinanceLink.linked_amount), 0),
            )
            .where(
                CoffeePurchaseFinanceLink.link_kind == "invoice",
                CoffeePurchaseFinanceLink.target_id.in_(blue_ids),
                CoffeePurchaseFinanceLink.status == "active",
            )
            .group_by(CoffeePurchaseFinanceLink.target_id)
        )
        if exclude_source_id is not None:
            q = q.where(CoffeePurchaseFinanceLink.purchase_source_id != exclude_source_id)
        used_by_id = {int(tid): Decimal(amt or 0) for tid, amt in db.execute(q).all()}
    avail = {
        inv.id: (
            Decimal("0")
            if inv.is_red or inv.currency_code != "CNY"
            else max(Decimal("0"), caps.get(inv.id, Decimal("0")) - used_by_id.get(inv.id, Decimal("0")))
        )
        for inv in invoices
    }
    return avail, caps


def purchase_reference_amount(db: Session, source: PurchaseSource) -> Decimal | None:
    """采购金额仅用于核对，不代表付款。"""
    amount = db.scalar(
        select(func.sum(GoodsReceiptLine.line_cost_total))
        .join(GoodsReceipt, GoodsReceipt.id == GoodsReceiptLine.receipt_id)
        .where(GoodsReceipt.purchase_source_id == source.id,
               GoodsReceipt.entity_id == source.entity_id,
               GoodsReceipt.status != "reversed", GoodsReceipt.po_id.is_(None))
    )
    if amount is not None and amount > 0:
        return quantize_money(amount)
    return source.paid_amount if source.paid_amount is not None and source.paid_amount > 0 else None


def run_conservative_auto_match(db: Session, source: PurchaseSource, actor_id: int) -> None:
    """Level 1 exact match on platform_order_no; Level 2 candidate match -> pending_confirm."""
    order_no = (source.platform_order_no or "").strip()
    eid = source.entity_id
    ref_date = source.order_date or source.paid_at
    reference_amount = purchase_reference_amount(db, source)

    # --- 1. Personal Advances ---
    pa_exact: list[PersonalAdvance] = []
    if len(order_no) >= 4:
        pa_exact = list(
            db.execute(
                select(PersonalAdvance).where(
                    PersonalAdvance.entity_id == eid,
                    PersonalAdvance.status != "rejected",
                    PersonalAdvance.memo.contains(order_no, autoescape=True),
                )
            ).scalars().all()
        )
    pa_exact = [pa for pa in pa_exact if contains_order_reference(pa.memo, order_no)]
    if len(pa_exact) == 1:
        pa = pa_exact[0]
        _upsert_auto_link(
            db,
            source=source,
            link_kind="personal_advance",
            target_id=pa.id,
            linked_amount=pa.total_amount,
            match_mode="exact",
            match_basis=f"一级强匹配：个人垫付备注含订单号 {order_no}",
            status="active" if (reference_amount is None or pa.total_amount <= reference_amount) else "pending_confirm",
            actor_id=actor_id,
        )
        # Cascade invoices attached to this personal advance
        pa_items = db.execute(
            select(PersonalAdvanceItem).where(
                PersonalAdvanceItem.advance_id == pa.id,
                PersonalAdvanceItem.is_active_binding.is_(True),
            )
        ).scalars().all()
        for pi in pa_items:
            inv = db.get(Invoice, pi.invoice_id)
            if inv and inv.entity_id == eid and inv.direction == "input" and inv.tax_status != "void":
                avail = _invoice_available_amount(db, inv, exclude_source_id=source.id)
                if avail > Decimal("0"):
                    _upsert_auto_link(
                        db,
                        source=source,
                        link_kind="invoice",
                        target_id=inv.id,
                        linked_amount=min(avail, Decimal(pi.amount)),
                        match_mode="exact",
                        match_basis=f"一级强匹配：经由个人垫付 {pa.advance_no} 关联发票",
                        status="active",
                        actor_id=actor_id,
                    )
    elif len(pa_exact) > 1:
        for pa in pa_exact[:5]:
            _upsert_auto_link(
                db,
                source=source,
                link_kind="personal_advance",
                target_id=pa.id,
                linked_amount=pa.total_amount,
                match_mode="candidate",
                match_basis=f"多笔个人垫付含订单号 {order_no}，需人工确认",
                status="pending_confirm",
                actor_id=actor_id,
            )
    elif reference_amount is not None and ref_date is not None:
        q_cand = select(PersonalAdvance).where(
            PersonalAdvance.entity_id == eid,
            PersonalAdvance.status != "rejected",
            PersonalAdvance.total_amount == reference_amount,
            PersonalAdvance.claim_date >= ref_date - timedelta(days=14),
            PersonalAdvance.claim_date <= ref_date + timedelta(days=30),
        )
        if source.payer_party_id is not None:
            q_cand = q_cand.where(PersonalAdvance.employee_party_id == source.payer_party_id)
        for pa in db.execute(q_cand.limit(5)).scalars().all():
            _upsert_auto_link(
                db,
                source=source,
                link_kind="personal_advance",
                target_id=pa.id,
                linked_amount=pa.total_amount,
                match_mode="candidate",
                match_basis="二级候选：同主体、金额一致且日期相近，需人工确认",
                status="pending_confirm",
                actor_id=actor_id,
            )

    # --- 2. Operating Expenses ---
    if len(order_no) >= 4:
        oe_exact = list(
            db.execute(
                select(OperatingExpense).where(
                    OperatingExpense.entity_id == eid,
                    OperatingExpense.description.contains(order_no, autoescape=True),
                )
            ).scalars().all()
        )
        oe_exact = [oe for oe in oe_exact if contains_order_reference(oe.description, order_no)]
        mode_oe = "exact" if len(oe_exact) == 1 else "candidate"
        status_oe = "active" if len(oe_exact) == 1 else "pending_confirm"
        for oe in oe_exact[:5]:
            _upsert_auto_link(
                db,
                source=source,
                link_kind="operating_expense",
                target_id=oe.id,
                linked_amount=oe.amount,
                match_mode=mode_oe,
                match_basis=(
                    f"一级强匹配：费用摘要含订单号 {order_no}"
                    if mode_oe == "exact"
                    else f"多笔费用摘要含订单号 {order_no}，需人工确认"
                ),
                status=status_oe,
                actor_id=actor_id,
            )

    # --- 3. Input Invoices (strictly direction='input', same entity) ---
    if len(order_no) >= 4:
        inv_exact = list(
            db.execute(
                select(Invoice).where(
                    Invoice.entity_id == eid,
                    Invoice.direction == "input",
                    Invoice.tax_status != "void",
                    Invoice.is_red.is_(False),
                    Invoice.remark.contains(order_no, autoescape=True),
                )
            ).scalars().all()
        )
        inv_exact = [inv for inv in inv_exact if contains_order_reference(inv.remark, order_no)]
        for inv in inv_exact[:5]:
            avail = _invoice_available_amount(db, inv, exclude_source_id=source.id)
            if avail <= Decimal("0"):
                continue
            amt_ok = reference_amount is not None and Decimal(inv.total_amount) == reference_amount
            if len(inv_exact) == 1 and amt_ok:
                _upsert_auto_link(
                    db,
                    source=source,
                    link_kind="invoice",
                    target_id=inv.id,
                    linked_amount=min(avail, Decimal(inv.total_amount)),
                    match_mode="exact",
                    match_basis=f"一级强匹配：进项发票备注含订单号 {order_no}",
                    status="active",
                    actor_id=actor_id,
                )
            else:
                _upsert_auto_link(
                    db,
                    source=source,
                    link_kind="invoice",
                    target_id=inv.id,
                    linked_amount=min(avail, Decimal(inv.total_amount)),
                    match_mode="candidate",
                    match_basis=f"进项发票含订单号 {order_no}（金额差异或多张候选），需人工确认",
                    status="pending_confirm",
                    actor_id=actor_id,
                )

    # --- 4. Bank Transactions (direction='out', same entity) ---
    bt_exact: list[BankTransaction] = []
    if len(order_no) >= 4:
        bt_exact = list(
            db.execute(
                select(BankTransaction).where(
                    BankTransaction.entity_id == eid,
                    BankTransaction.direction == "out",
                    BankTransaction.claim_status.notin_(("ignored", "claimed_transfer")),
                    BankTransaction.raw_summary.contains(order_no, autoescape=True),
                )
            ).scalars().all()
        )
    bt_exact = [bt for bt in bt_exact if contains_order_reference(bt.raw_summary, order_no)]
    if len(bt_exact) == 1:
        bt = bt_exact[0]
        _upsert_auto_link(
            db,
            source=source,
            link_kind="bank_tx",
            target_id=bt.id,
            linked_amount=bt.amount,
            match_mode="exact",
            match_basis=f"银行流水摘要含订单号 {order_no}，金额一致时自动关联",
            status="active" if reference_amount is not None and bt.amount == reference_amount else "pending_confirm",
            actor_id=actor_id,
        )
    elif len(bt_exact) > 1:
        for bt in bt_exact[:5]:
            _upsert_auto_link(
                db,
                source=source,
                link_kind="bank_tx",
                target_id=bt.id,
                linked_amount=bt.amount,
                match_mode="candidate",
                match_basis=f"多笔银行流水含订单号 {order_no}，需人工确认",
                status="pending_confirm",
                actor_id=actor_id,
            )
    elif reference_amount is not None and ref_date is not None:
        q_bt = select(BankTransaction).where(
            BankTransaction.entity_id == eid,
            BankTransaction.direction == "out",
            BankTransaction.claim_status.notin_(("ignored", "claimed_transfer")),
            BankTransaction.amount == reference_amount,
            BankTransaction.tx_date >= ref_date - timedelta(days=7),
            BankTransaction.tx_date <= ref_date + timedelta(days=14),
        )
        for bt in db.execute(q_bt.limit(5)).scalars().all():
            _upsert_auto_link(
                db,
                source=source,
                link_kind="bank_tx",
                target_id=bt.id,
                linked_amount=bt.amount,
                match_mode="candidate",
                match_basis="二级候选：同主体、采购金额与日期相近，需人工确认",
                status="pending_confirm",
                actor_id=actor_id,
            )
    db.flush()



def _coffee_tables_ready(db: Session, *, need_bank: bool = False) -> bool:
    """Guard against minimal SQLite unit-test schemas that omit coffee/bank tables."""
    bind = db.get_bind()
    if bind is None or bind.dialect.name != "sqlite":
        return True
    insp = sa_inspect(db.connection())
    required = ["purchase_sources", "goods_receipts", "goods_receipt_lines", "coffee_purchase_finance_links"]
    if need_bank:
        required.append("bank_transactions")
    return all(insp.has_table(tbl) for tbl in required)


def _purchase_reference_amounts_batch(db: Session, sources: list[PurchaseSource]) -> dict[int, Decimal | None]:
    if not sources:
        return {}
    sids = [s.id for s in sources]
    gr_sums = {
        int(sid): quantize_money(Decimal(amt))
        for sid, amt in db.execute(
            select(GoodsReceipt.purchase_source_id, func.sum(GoodsReceiptLine.line_cost_total))
            .join(GoodsReceiptLine, GoodsReceiptLine.receipt_id == GoodsReceipt.id)
            .where(
                GoodsReceipt.purchase_source_id.in_(sids),
                GoodsReceipt.status != "reversed",
                GoodsReceipt.po_id.is_(None),
            )
            .group_by(GoodsReceipt.purchase_source_id)
        ).all()
        if sid is not None and amt is not None and Decimal(amt) > 0
    }
    out: dict[int, Decimal | None] = {}
    for src in sources:
        if src.id in gr_sums:
            out[src.id] = gr_sums[src.id]
        elif src.paid_amount is not None and src.paid_amount > 0:
            out[src.id] = quantize_money(src.paid_amount)
        else:
            out[src.id] = None
    return out


def handle_finance_evidence(
    db: Session,
    entity_id: int,
    kind: str,
    records: list[dict[str, Any]],
    actor_id: int,
) -> None:
    """Re-run conservative matching when new bank/invoice/advance/expense evidence arrives."""
    if not records or not _coffee_tables_ready(db):
        return
    sources = db.scalars(select(PurchaseSource).where(PurchaseSource.entity_id == entity_id)).all()
    if not sources:
        return
    texts = [str(r.get("text") or "") for r in records if r.get("text")]
    need_amt_check = kind in ("bank_tx", "personal_advance", "invoice_allocation")
    ref_amounts = _purchase_reference_amounts_batch(db, sources) if need_amt_check else {}
    amt_records: list[tuple[Decimal, date | None]] = []
    if need_amt_check:
        for r in records:
            raw_amt = r.get("amount")
            if raw_amt is None:
                continue
            amt = quantize_money(Decimal(str(raw_amt)))
            if amt > Decimal("0"):
                dt = r.get("date")
                amt_records.append((amt, dt if isinstance(dt, date) else None))

    for source in sources:
        order_no = (source.platform_order_no or "").strip()
        matched = len(order_no) >= 4 and any(contains_order_reference(t, order_no) for t in texts)
        if not matched and need_amt_check and amt_records:
            ref_amt = ref_amounts.get(source.id)
            ref_date = source.order_date or source.paid_at
            if ref_amt is not None and ref_amt > Decimal("0"):
                for rec_amt, rec_date in amt_records:
                    if rec_amt != ref_amt:
                        continue
                    if kind == "invoice_allocation":
                        matched = True
                        break
                    if ref_date is not None and rec_date is not None:
                        if kind == "bank_tx" and (ref_date - timedelta(days=7) <= rec_date <= ref_date + timedelta(days=14)):
                            matched = True
                            break
                        if kind == "personal_advance" and (ref_date - timedelta(days=14) <= rec_date <= ref_date + timedelta(days=30)):
                            matched = True
                            break
        if matched:
            run_conservative_auto_match(db, source, actor_id)


def refresh_for_finance_evidence(db: Session, entity_id: int, text: str | list[str], actor_id: int) -> None:
    """新资金或发票证据含订单号时重新核对对应采购。"""
    if not text:
        return
    texts = [text] if isinstance(text, str) else text
    handle_finance_evidence(db, entity_id, "text", [{"text": t} for t in texts if t], actor_id)


def _load_payment_diagnosis_ctx(
    db: Session,
    sources: list[PurchaseSource],
    purchase_costs: dict[int, Decimal],
    links_by_source: dict[int, list[CoffeePurchaseFinanceLink]],
) -> tuple[set[tuple[int, str]], dict[int, str]]:
    """Preload outgoing bank months & combined-payment candidate hints in O(1) SQL queries."""
    if not sources or not _coffee_tables_ready(db, need_bank=True):
        return set(), {}
    entity_ids = sorted({s.entity_id for s in sources})
    bank_dates = db.execute(
        select(BankTransaction.entity_id, BankTransaction.tx_date)
        .where(
            BankTransaction.entity_id.in_(entity_ids),
            BankTransaction.direction == "out",
            BankTransaction.claim_status.notin_(("ignored", "claimed_transfer")),
        )
        .distinct()
    ).all()
    bank_months = {(int(eid), dt.strftime("%Y-%m")) for eid, dt in bank_dates if dt is not None}

    # Identify unpaid sources with known reference amount & date for combined-payment check.
    unpaid_sources: list[tuple[PurchaseSource, Decimal, date]] = []
    for src in sources:
        src_links = links_by_source.get(src.id, [])
        has_pay = any(
            lk.link_kind in ("bank_tx", "personal_advance") and lk.status in ("active", "pending_confirm") and not _reference_only(lk)
            for lk in src_links
        )
        if has_pay:
            continue
        ref_amt = purchase_costs.get(src.id, Decimal("0"))
        if ref_amt <= 0 and src.paid_amount is not None and src.paid_amount > 0:
            ref_amt = quantize_money(src.paid_amount)
        ref_date = src.order_date or src.paid_at
        if ref_amt > 0 and ref_date is not None and (src.entity_id, ref_date.strftime("%Y-%m")) in bank_months:
            unpaid_sources.append((src, ref_amt, ref_date))

    combined_hints: dict[int, str] = {}
    if len(unpaid_sources) < 2:
        return bank_months, combined_hints

    active_bank_ids = set(
        db.scalars(
            select(CoffeePurchaseFinanceLink.target_id).where(
                CoffeePurchaseFinanceLink.entity_id.in_(entity_ids),
                CoffeePurchaseFinanceLink.link_kind == "bank_tx",
                CoffeePurchaseFinanceLink.status == "active",
            )
        ).all()
    )
    out_txs = db.scalars(
        select(BankTransaction).where(
            BankTransaction.entity_id.in_(entity_ids),
            BankTransaction.direction == "out",
            BankTransaction.claim_status.notin_(("ignored", "claimed_transfer")),
        )
    ).all()
    unlinked_by_entity: dict[int, list[BankTransaction]] = {}
    for bt in out_txs:
        if bt.id not in active_bank_ids and bt.amount > 0:
            unlinked_by_entity.setdefault(bt.entity_id, []).append(bt)

    by_entity: dict[int, list[tuple[PurchaseSource, Decimal, date]]] = {}
    for item in unpaid_sources:
        by_entity.setdefault(item[0].entity_id, []).append(item)

    for eid, items in by_entity.items():
        txs = unlinked_by_entity.get(eid)
        if not txs or len(items) < 2:
            continue
        tx_by_amt: dict[Decimal, list[BankTransaction]] = {}
        for bt in txs:
            tx_by_amt.setdefault(quantize_money(bt.amount), []).append(bt)

        # 1) Same-supplier (or same-day) cluster total check
        clusters: dict[tuple[str, str], list[tuple[PurchaseSource, Decimal, date]]] = {}
        for src, amt, dt in items:
            sup = (src.supplier_name or "").strip().lower()
            if sup:
                clusters.setdefault(("sup", sup), []).append((src, amt, dt))
            clusters.setdefault(("day", dt.isoformat()), []).append((src, amt, dt))

        for cluster in clusters.values():
            if len(cluster) < 2:
                continue
            total_amt = quantize_money(sum((x[1] for x in cluster), Decimal("0")))
            min_dt = min(x[2] for x in cluster)
            max_dt = max(x[2] for x in cluster)
            for bt in tx_by_amt.get(total_amt, []):
                if min_dt - timedelta(days=3) <= bt.tx_date <= max_dt + timedelta(days=14):
                    hint = f"疑似合并付款：公户出账 {bt.tx_date.isoformat()} ¥{total_amt} 与 {len(cluster)} 笔采购合计吻合"
                    for src, _, _ in cluster:
                        combined_hints.setdefault(src.id, hint)
                    break

        # 2) Bounded pairwise check for nearby unpaid sources (within ±7 days)
        sorted_items = sorted(items, key=lambda x: (x[2], x[0].id))
        n = len(sorted_items)
        for i in range(n):
            s1, a1, d1 = sorted_items[i]
            if s1.id in combined_hints:
                continue
            for j in range(i + 1, min(n, i + 16)):
                s2, a2, d2 = sorted_items[j]
                if (d2 - d1).days > 7:
                    break
                pair_amt = quantize_money(a1 + a2)
                for bt in tx_by_amt.get(pair_amt, []):
                    if d1 - timedelta(days=3) <= bt.tx_date <= d2 + timedelta(days=14):
                        hint = f"疑似合并付款：公户出账 {bt.tx_date.isoformat()} ¥{pair_amt} 与 2 笔相近采购合计吻合"
                        combined_hints.setdefault(s1.id, hint)
                        combined_hints.setdefault(s2.id, hint)
                        break
    return bank_months, combined_hints


def _diagnose_payment(
    *,
    entity_id: int,
    ref_date: date | None,
    expected_amount: Decimal | None,
    pay_status: str,
    personal_pay_status: str,
    pay_pending: bool,
    pa_pending: bool,
    bank_months: set[tuple[int, str]],
    combined_hint: str | None,
) -> tuple[str, str]:
    if pay_status == "paid":
        if personal_pay_status == "paid":
            return "personal_reimbursed", "已匹配已结算个人垫付/个人报销打款"
        return "bank_paid", "已匹配并确认公司银行出账流水"
    if pay_status == "partial":
        return "unpaid_or_pending", "已匹配部分付款，仍有未付差额待核对"
    if pay_pending or pa_pending:
        return "pending_confirm", "已匹配到待确认的资金或个人垫付候选，请人工核对确认"
    if ref_date is None or expected_amount is None or expected_amount <= Decimal("0"):
        return "unpaid_or_pending", "缺少下单日期或采购金额，待人工核对付款"
    ref_ym = ref_date.strftime("%Y-%m")
    if (entity_id, ref_ym) not in bank_months:
        return "missing_bank_statement", f"{ref_ym} 尚未导入公司银行出账流水，请先导流水后再核对"
    if combined_hint:
        return "possible_combined_payment", combined_hint
    return (
        "suspected_personal_advance",
        f"{ref_ym} 已有公司银行流水但未匹配到公户出账，优先识别为疑似个人垫付（待确认垫付人/见票报销或核查是否未付款）",
    )

def personal_payment_status(*, is_personal: bool, payer_known: bool,
                            expected_amount: Decimal | None, settled_amount: Decimal) -> str:
    """Do not confuse generic supplier payments with personal reimbursement."""
    if not is_personal:
        return "not_required" if payer_known else "unknown"
    if settled_amount <= 0:
        return "unpaid"
    if expected_amount is None or expected_amount <= 0:
        return "unknown"
    return "paid" if settled_amount >= expected_amount else "partial"


def build_reconciliation_summaries_batch(
    db: Session,
    sources: list[PurchaseSource],
    links_by_source: dict[int, list[CoffeePurchaseFinanceLink]],
    purchase_costs: dict[int, Decimal],
    *,
    preloaded_payers: dict[int, Party] | None = None,
) -> dict[int, FinanceCheckSummaryOut]:
    """Batch-compute FinanceCheckSummaryOut for many PurchaseSources in O(1) SQL round-trips."""
    if not sources:
        return {}
    all_links = [lk for src in sources for lk in links_by_source.get(src.id, [])]
    payer_ids = {src.payer_party_id for src in sources if src.payer_party_id is not None}
    if preloaded_payers is not None:
        payers_map = preloaded_payers
    else:
        payers_map = (
            {p.id: p for p in db.scalars(select(Party).where(Party.id.in_(payer_ids))).all()}
            if payer_ids else {}
        )
    pa_ids = {lk.target_id for lk in all_links if lk.link_kind == "personal_advance"}
    oe_ids = {lk.target_id for lk in all_links if lk.link_kind == "operating_expense"}
    inv_ids = {lk.target_id for lk in all_links if lk.link_kind == "invoice"}
    bt_ids = {lk.target_id for lk in all_links if lk.link_kind == "bank_tx"}

    pa_map = {o.id: o for o in db.scalars(select(PersonalAdvance).where(PersonalAdvance.id.in_(pa_ids))).all()} if pa_ids else {}
    oe_map = {o.id: o for o in db.scalars(select(OperatingExpense).where(OperatingExpense.id.in_(oe_ids))).all()} if oe_ids else {}
    if inv_ids:
        inv_map, inv_caps, inv_total_active = load_invoices_with_caps(db, inv_ids)
    else:
        inv_map, inv_caps, inv_total_active = {}, {}, {}
    bt_map = {o.id: o for o in db.scalars(select(BankTransaction).where(BankTransaction.id.in_(bt_ids))).all()} if bt_ids else {}

    journal_ids = {bt.journal_entry_id for bt in bt_map.values() if bt.journal_entry_id is not None}
    posted_je_entities: dict[int, int] = (
        {
            int(jid): int(jeid)
            for jid, jeid in db.execute(
                select(JournalEntry.id, JournalEntry.entity_id).where(
                    JournalEntry.id.in_(journal_ids),
                    JournalEntry.status == "posted",
                )
            ).all()
        }
        if journal_ids else {}
    )

    inv_source_active: dict[tuple[int, int], Decimal] = {}
    for lk in all_links:
        if lk.link_kind == "invoice" and lk.status == "active":
            key = (int(lk.target_id), int(lk.purchase_source_id))
            inv_source_active[key] = inv_source_active.get(key, Decimal("0")) + (lk.linked_amount or Decimal("0"))

    bank_months, combined_hints = _load_payment_diagnosis_ctx(db, sources, purchase_costs, links_by_source)

    batch_ctx = {
        "payers_map": payers_map,
        "pa_map": pa_map,
        "oe_map": oe_map,
        "inv_map": inv_map,
        "bt_map": bt_map,
        "posted_je_entities": posted_je_entities,
        "inv_caps": inv_caps,
        "inv_total_active": inv_total_active,
        "inv_source_active": inv_source_active,
        "bank_months": bank_months,
        "combined_hints": combined_hints,
    }
    return {
        src.id: build_reconciliation_detail(
            db,
            src,
            actor=None,
            auto_refresh=False,
            preloaded_links=links_by_source.get(src.id, []),
            preloaded_purchase_cost=purchase_costs.get(src.id, Decimal("0")),
            include_links=False,
            _batch_ctx=batch_ctx,
        ).summary
        for src in sources
    }


def build_reconciliation_detail(
    db: Session,
    source: PurchaseSource,
    actor: CurrentUser | None = None,
    *,
    auto_refresh: bool = False,
    preloaded_links: list[CoffeePurchaseFinanceLink] | None = None,
    preloaded_purchase_cost: Decimal | None = None,
    include_links: bool = True,
    _batch_ctx: dict | None = None,
) -> FinanceReconciliationDetailOut:
    if auto_refresh and actor is not None:
        _require_finance_write(actor)
        run_conservative_auto_match(db, source, actor.id)
        preloaded_links = None

    links = preloaded_links
    if links is None:
        links = db.execute(
            select(CoffeePurchaseFinanceLink)
            .where(
                CoffeePurchaseFinanceLink.purchase_source_id == source.id,
                CoffeePurchaseFinanceLink.status != "released",
            )
            .order_by(CoffeePurchaseFinanceLink.id)
        ).scalars().all()

    can_read = include_links and _can_read_finance(actor)
    out_links: list[FinanceLinkRecordOut] = []

    pa_statuses: list[str] = []
    pa_pending = False
    exp_statuses: list[str] = []
    inv_active_total = Decimal("0")
    inv_pending = False
    red_offset_exceeded = False
    red_offset_over_total = Decimal("0")
    pay_active_total = Decimal("0")
    pay_pending = False
    personal_paid_total = Decimal("0")
    if _batch_ctx is not None:
        payer = _batch_ctx["payers_map"].get(source.payer_party_id) if source.payer_party_id else None
        pa_map = _batch_ctx["pa_map"]
        oe_map = _batch_ctx["oe_map"]
        inv_map = _batch_ctx["inv_map"]
        bt_map = _batch_ctx["bt_map"]
        pnames = {}
        posted = {
            jid
            for jid, jeid in _batch_ctx["posted_je_entities"].items()
            if jeid == source.entity_id
        }
    else:
        payer = db.get(Party, source.payer_party_id) if source.payer_party_id else None
        # Preload linked targets in 4 batched queries instead of per-link db.get() N+1
        party_ids: set[int] = set()
        pa_ids = {lk.target_id for lk in links if lk.link_kind == "personal_advance"}
        oe_ids = {lk.target_id for lk in links if lk.link_kind == "operating_expense"}
        inv_ids = {lk.target_id for lk in links if lk.link_kind == "invoice"}
        bt_ids = {lk.target_id for lk in links if lk.link_kind == "bank_tx"}

        pa_map = (
            {o.id: o for o in db.scalars(select(PersonalAdvance).where(PersonalAdvance.id.in_(pa_ids))).all()}
            if pa_ids else {}
        )
        oe_map = (
            {o.id: o for o in db.scalars(select(OperatingExpense).where(OperatingExpense.id.in_(oe_ids))).all()}
            if oe_ids else {}
        )
        if inv_ids:
            inv_map, inv_caps_map, inv_used_other = load_invoices_with_caps(
                db, inv_ids, exclude_source_id=source.id
            )
        else:
            inv_map, inv_caps_map, inv_used_other = {}, {}, {}
        bt_map = (
            {o.id: o for o in db.scalars(select(BankTransaction).where(BankTransaction.id.in_(bt_ids))).all()}
            if bt_ids else {}
        )

        if can_read:
            for obj in pa_map.values():
                party_ids.add(obj.employee_party_id)
            for obj in oe_map.values():
                if obj.party_id:
                    party_ids.add(obj.party_id)
            for obj in inv_map.values():
                if obj.party_id:
                    party_ids.add(obj.party_id)
            for obj in bt_map.values():
                if obj.party_id:
                    party_ids.add(obj.party_id)
        pnames = _party_name_map(db, party_ids) if can_read else {}
        journal_ids = {bt.journal_entry_id for bt in bt_map.values() if bt.journal_entry_id is not None}
        posted = set(db.scalars(select(JournalEntry.id).where(
            JournalEntry.id.in_(journal_ids),
            JournalEntry.status == "posted", JournalEntry.entity_id == source.entity_id))) if journal_ids else set()

    personal_payer_id = payer.id if payer and ("employee" in payer.party_roles or payer.employee_user_id is not None) else None
    settled_items = {pa_map[lk.target_id].employee_subledger_item_id for lk in links
                     if lk.link_kind == "personal_advance" and lk.status == "active"
                     and lk.target_id in pa_map and pa_map[lk.target_id].status == "settled"}
    settled_items.discard(None)
    active_personal_payers = {pa_map[lk.target_id].employee_party_id for lk in links
                              if lk.link_kind == "personal_advance" and lk.status == "active"
                              and lk.target_id in pa_map and pa_map[lk.target_id].status != "rejected"
                              and (source.payer_party_id is None or pa_map[lk.target_id].employee_party_id == source.payer_party_id)}
    if personal_payer_id is not None:
        active_personal_payers.add(personal_payer_id)
    active_blues = {lk.target_id for lk in links if lk.link_kind == "invoice" and lk.status == "active"
                    and lk.target_id in inv_map and not inv_map[lk.target_id].is_red}

    for lk in links:
        if lk.link_kind == "personal_advance":
            pa = pa_map.get(lk.target_id)
            if not pa:
                continue
            if lk.status == "pending_confirm":
                pa_pending = pa_pending or not _reference_only(lk)
            else:
                pa_statuses.append(pa.status)
                exp_statuses.append(pa.status)
                if pa.status != "rejected" and (source.payer_party_id is None or pa.employee_party_id == source.payer_party_id):
                    if pa.status == "settled":
                        personal_paid_total += min(lk.linked_amount if lk.linked_amount is not None else pa.total_amount, pa.total_amount)
                if pa.status == "settled":
                    pay_active_total += min(lk.linked_amount if lk.linked_amount is not None else pa.total_amount, pa.total_amount)
            if can_read:
                out_links.append(
                    FinanceLinkRecordOut(
                        id=lk.id,
                        link_kind=lk.link_kind,
                        target_id=lk.target_id,
                        doc_no=pa.advance_no,
                        doc_date=pa.claim_date.isoformat(),
                        party_name=pnames.get(pa.employee_party_id, f"往来 #{pa.employee_party_id}"),
                        amount=str(quantize_money(pa.total_amount)),
                        linked_amount=str(quantize_money(lk.linked_amount)) if lk.linked_amount is not None else None,
                        live_status=pa.status,
                        live_status_label=_adv_status_label(pa.status),
                        match_mode=lk.match_mode,
                        match_basis=lk.match_basis,
                        status=lk.status,
                        extra_info={"memo": pa.memo},
                        created_at=lk.created_at,
                    )
                )
        elif lk.link_kind == "operating_expense":
            oe = oe_map.get(lk.target_id)
            if not oe:
                continue
            if lk.status == "active":
                exp_statuses.append("posted" if oe.journal_entry_id else "pending_approval")
            if can_read:
                out_links.append(
                    FinanceLinkRecordOut(
                        id=lk.id,
                        link_kind=lk.link_kind,
                        target_id=lk.target_id,
                        doc_no=oe.expense_no,
                        doc_date=oe.expense_date.isoformat(),
                        party_name=pnames.get(oe.party_id, "") if oe.party_id else "",
                        amount=str(quantize_money(oe.amount)),
                        linked_amount=str(quantize_money(lk.linked_amount)) if lk.linked_amount is not None else None,
                        live_status=oe.allocation_status,
                        live_status_label="已过账费用" if oe.journal_entry_id else "草稿费用",
                        match_mode=lk.match_mode,
                        match_basis=lk.match_basis,
                        status=lk.status,
                        extra_info={"description": oe.description},
                        created_at=lk.created_at,
                    )
                )
        elif lk.link_kind == "invoice":
            inv = inv_map.get(lk.target_id)
            if not inv:
                continue
            if lk.status == "pending_confirm":
                inv_pending = inv_pending or not _reference_only(lk)
            elif inv.tax_status != "void":
                eff_amt = lk.linked_amount if lk.linked_amount is not None else Decimal(inv.total_amount)
                if inv.is_red:
                    if inv.original_invoice_id not in active_blues:
                        inv_active_total -= abs(eff_amt)
                else:
                    if _batch_ctx is not None:
                        cap_val = Decimal("0") if inv.currency_code != "CNY" else _batch_ctx["inv_caps"].get(inv.id, Decimal("0"))
                        other_used = _batch_ctx["inv_total_active"].get(inv.id, Decimal("0")) - _batch_ctx["inv_source_active"].get((inv.id, source.id), Decimal("0"))
                        eligible = Decimal("0") if inv.currency_code != "CNY" else max(Decimal("0"), cap_val - other_used)
                    else:
                        cap_val = Decimal("0") if inv.currency_code != "CNY" else inv_caps_map.get(inv.id, Decimal("0"))
                        eligible = Decimal("0") if inv.currency_code != "CNY" else max(Decimal("0"), cap_val - inv_used_other.get(inv.id, Decimal("0")))
                    if eligible <= 0 and cap_val <= 0 and inv.tax_status != "void":
                        inv_pending = True
                    # Detect when a linked blue invoice was later partially or fully red-offset so active links exceed its net cap.
                    if inv.currency_code == "CNY" and cap_val < Decimal(inv.total_amount) and eff_amt > eligible:
                        red_offset_exceeded = True
                        red_offset_over_total += eff_amt - eligible
                    inv_active_total += min(eff_amt, eligible)
            if can_read:
                out_links.append(
                    FinanceLinkRecordOut(
                        id=lk.id,
                        link_kind=lk.link_kind,
                        target_id=lk.target_id,
                        doc_no=inv.invoice_no,
                        doc_date=inv.issue_date.isoformat(),
                        party_name=inv.counterparty_name,
                        amount=str(quantize_money(inv.total_amount)),
                        linked_amount=str(quantize_money(lk.linked_amount)) if lk.linked_amount is not None else None,
                        live_status=inv.tax_status,
                        live_status_label=_inv_status_label(inv),
                        match_mode=lk.match_mode,
                        match_basis=lk.match_basis,
                        status=lk.status,
                        extra_info={"is_red": inv.is_red, "original_invoice_no": inv.original_invoice_no},
                        created_at=lk.created_at,
                    )
                )
        elif lk.link_kind == "bank_tx":
            bt = bt_map.get(lk.target_id)
            if not bt:
                continue
            if lk.status == "pending_confirm":
                pay_pending = pay_pending or not _reference_only(lk)
            elif (bt.claim_status in {"claimed_direct", "claimed_subledger"}
                  and bt.journal_entry_id in posted and bt.direction == "out"
                  and bt.claimed_subledger_item_id not in settled_items):
                actual_amount = min(lk.linked_amount if lk.linked_amount is not None else bt.amount, bt.amount)
                pay_active_total += actual_amount
                if bt.party_id in active_personal_payers:
                    personal_paid_total += actual_amount
            else:
                pay_pending = True
            if can_read:
                out_links.append(
                    FinanceLinkRecordOut(
                        id=lk.id,
                        link_kind=lk.link_kind,
                        target_id=lk.target_id,
                        doc_no=f"BTX-{bt.id}",
                        doc_date=bt.tx_date.isoformat(),
                        party_name=bt.counterparty_raw or (pnames.get(bt.party_id, "") if bt.party_id else ""),
                        amount=str(quantize_money(bt.amount)),
                        linked_amount=str(quantize_money(lk.linked_amount)) if lk.linked_amount is not None else None,
                        live_status=bt.claim_status,
                        live_status_label=_bank_status_label(bt.claim_status),
                        match_mode=lk.match_mode,
                        match_basis=lk.match_basis,
                        status=lk.status,
                        extra_info={"raw_summary": bt.raw_summary},
                        created_at=lk.created_at,
                    )
                )

    # Derive the 4 independent statuses
    if pa_statuses:
        pa_status = "linked"
    elif pa_pending:
        pa_status = "pending_confirm"
    else:
        pa_status = "unlinked"

    if exp_statuses and all(s == "settled" for s in exp_statuses):
        exp_status = "paid"
    elif any(s == "posted" for s in exp_statuses):
        exp_status = "approved"
    elif any(s == "pending_approval" for s in exp_statuses):
        exp_status = "in_review"
    elif any(s == "draft" for s in exp_statuses):
        exp_status = "unsubmitted"
    else:
        exp_status = "unlinked"

    paid_ref = Decimal(source.paid_amount) if source.paid_amount is not None else None
    purchase_cost = preloaded_purchase_cost
    if purchase_cost is None:
        purchase_cost = db.scalar(select(func.coalesce(func.sum(GoodsReceiptLine.line_cost_total), 0))
            .join(GoodsReceipt, GoodsReceipt.id == GoodsReceiptLine.receipt_id)
            .where(GoodsReceipt.purchase_source_id == source.id, GoodsReceipt.status != "reversed",
                   GoodsReceipt.entity_id == source.entity_id, GoodsReceipt.po_id.is_(None)))
    purchase_cost = quantize_money(purchase_cost or Decimal("0"))
    if purchase_cost > 0:
        paid_ref = purchase_cost
    invoice_ref = purchase_cost if purchase_cost > 0 else paid_ref
    if inv_active_total > Decimal("0"):
        if invoice_ref is not None and invoice_ref > Decimal("0") and inv_active_total < invoice_ref:
            inv_status = "partial"
        elif purchase_cost > 0 and inv_active_total > purchase_cost:
            inv_status = "amount_mismatch"
        else:
            inv_status = "linked"
    elif inv_pending:
        inv_status = "pending_confirm"
    else:
        inv_status = "unobtained"

    if pay_active_total > Decimal("0"):
        if paid_ref is not None and paid_ref > Decimal("0") and pay_active_total < paid_ref:
            pay_status = "partial"
        else:
            pay_status = "paid"
    elif pay_pending:
        pay_status = "unpaid"
    elif exp_statuses:
        pay_status = "unpaid"
    else:
        pay_status = "unlinked"

    personal_pay_status = personal_payment_status(
        is_personal=bool(active_personal_payers),
        payer_known=payer is not None,
        expected_amount=paid_ref,
        settled_amount=personal_paid_total,
    )

    ref_date = source.order_date or source.paid_at
    if _batch_ctx is not None:
        diag_bank_months = _batch_ctx.get("bank_months", set())
        diag_combined_hint = _batch_ctx.get("combined_hints", {}).get(source.id)
    else:
        single_sources = [source]
        single_costs = {source.id: purchase_cost}
        single_links = {source.id: links}
        # For single-source detail view, also check sibling unpaid sources of the same entity for combined payment hints.
        if pay_status not in ("paid", "partial") and not (pay_pending or pa_pending) and ref_date is not None and _coffee_tables_ready(db, need_bank=True):
            siblings = db.scalars(
                select(PurchaseSource).where(
                    PurchaseSource.entity_id == source.entity_id,
                    PurchaseSource.id != source.id,
                    PurchaseSource.order_date >= ref_date - timedelta(days=7),
                    PurchaseSource.order_date <= ref_date + timedelta(days=7),
                ).limit(30)
            ).all()
            if siblings:
                single_sources = [source, *siblings]
                sib_costs = _purchase_reference_amounts_batch(db, siblings)
                for s in siblings:
                    single_costs[s.id] = sib_costs.get(s.id) or Decimal("0")
                sib_links = db.scalars(
                    select(CoffeePurchaseFinanceLink).where(
                        CoffeePurchaseFinanceLink.purchase_source_id.in_([s.id for s in siblings]),
                        CoffeePurchaseFinanceLink.status != "released",
                    )
                ).all()
                for lk in sib_links:
                    single_links.setdefault(lk.purchase_source_id, []).append(lk)
        diag_bank_months, diag_hints = _load_payment_diagnosis_ctx(db, single_sources, single_costs, single_links)
        diag_combined_hint = diag_hints.get(source.id)

    payment_diagnosis, payment_diagnosis_note = _diagnose_payment(
        entity_id=source.entity_id,
        ref_date=ref_date,
        expected_amount=paid_ref,
        pay_status=pay_status,
        personal_pay_status=personal_pay_status,
        pay_pending=pay_pending,
        pa_pending=pa_pending,
        bank_months=diag_bank_months,
        combined_hint=diag_combined_hint,
    )

    pending_cnt = sum(1 for lk in links if lk.status == "pending_confirm" and not _reference_only(lk))
    active_cnt = sum(1 for lk in links if lk.status == "active")
    if pay_status == "paid" and inv_status == "linked" and pending_cnt == 0:
        overall = "completed"
    elif active_cnt > 0 or pending_cnt > 0:
        overall = "partial"
    else:
        overall = "incomplete"

    return FinanceReconciliationDetailOut(
        purchase_source_id=source.id,
        summary=FinanceCheckSummaryOut(
            personal_advance_status=pa_status,
            expense_status=exp_status,
            invoice_status=inv_status,
            purchase_cost_amount=str(purchase_cost) if purchase_cost > 0 else None,
            invoice_amount=str(quantize_money(inv_active_total)) if inv_active_total > 0 else None,
            payment_status=pay_status,
            personal_payment_status=personal_pay_status,
            overall_status=overall,
            pending_confirm_count=pending_cnt,
            matched_count=active_cnt,
            red_offset_exceeded=red_offset_exceeded,
            red_offset_over_amount=(
                str(quantize_money(red_offset_over_total)) if red_offset_over_total > Decimal("0") else None
            ),
            payment_diagnosis=payment_diagnosis,
            payment_diagnosis_note=payment_diagnosis_note,
        ),
        links=out_links,
    )


def search_finance_candidates(
    db: Session,
    source: PurchaseSource,
    kind: str,
    keyword: str,
    actor: CurrentUser,
) -> list[FinanceCandidateOut]:
    if not _can_read_finance(actor):
        raise AppError("FORBIDDEN", "当前账号无权查询公共财务记录", status_code=403)
    eid = source.entity_id
    kw = keyword.strip()
    out: list[FinanceCandidateOut] = []

    if kind == "personal_advance":
        q = select(PersonalAdvance).where(PersonalAdvance.entity_id == eid).order_by(PersonalAdvance.id.desc())
        if kw:
            q = q.where(
                PersonalAdvance.advance_no.contains(kw, autoescape=True)
                | PersonalAdvance.memo.contains(kw, autoescape=True)
            )
        rows = db.execute(q.limit(30)).scalars().all()
        pnames = _party_name_map(db, {r.employee_party_id for r in rows})
        for r in rows:
            out.append(
                FinanceCandidateOut(
                    link_kind="personal_advance",
                    target_id=r.id,
                    doc_no=r.advance_no,
                    doc_date=r.claim_date.isoformat(),
                    party_name=pnames.get(r.employee_party_id, ""),
                    amount=str(quantize_money(r.total_amount)),
                    live_status=r.status,
                    live_status_label=_adv_status_label(r.status),
                    memo=r.memo,
                )
            )
    elif kind == "operating_expense":
        q = select(OperatingExpense).where(OperatingExpense.entity_id == eid).order_by(OperatingExpense.id.desc())
        if kw:
            q = q.where(
                OperatingExpense.expense_no.contains(kw, autoescape=True)
                | OperatingExpense.description.contains(kw, autoescape=True)
            )
        rows = db.execute(q.limit(30)).scalars().all()
        pnames = _party_name_map(db, {r.party_id for r in rows if r.party_id})
        for r in rows:
            out.append(
                FinanceCandidateOut(
                    link_kind="operating_expense",
                    target_id=r.id,
                    doc_no=r.expense_no,
                    doc_date=r.expense_date.isoformat(),
                    party_name=pnames.get(r.party_id, "") if r.party_id else "",
                    amount=str(quantize_money(r.amount)),
                    live_status=r.allocation_status,
                    live_status_label="已过账费用" if r.journal_entry_id else "草稿费用",
                    memo=r.description,
                )
            )
    elif kind == "invoice":
        from app.modules.business_bridge.models import alloc
        from .invoice_pool import coffee_lines
        q = select(Invoice).where(
            Invoice.entity_id == eid,
            Invoice.direction == "input",

            select(alloc.c.id).where(alloc.c.invoice_id == Invoice.id, alloc.c.active.is_(True),
                alloc.c.business_line_id.in_(coffee_lines())).exists(),
        ).order_by(Invoice.id.desc())
        if kw:
            q = q.where(
                Invoice.invoice_no.contains(kw, autoescape=True)
                | Invoice.counterparty_name.contains(kw, autoescape=True)
                | Invoice.remark.contains(kw, autoescape=True)
            )
        rows = list(db.execute(q.limit(30)).scalars().all())
        avail_by_id, _ = _invoice_available_amounts_batch(db, rows, exclude_source_id=source.id)
        for r in rows:
            available = avail_by_id.get(r.id, Decimal("0"))
            if available <= 0 and not (r.is_red or r.tax_status == "void"):
                continue
            out.append(
                FinanceCandidateOut(
                    link_kind="invoice",
                    target_id=r.id,
                    doc_no=r.invoice_no,
                    doc_date=r.issue_date.isoformat(),
                    party_name=r.counterparty_name,
                    amount=str(quantize_money(r.total_amount if r.is_red or r.tax_status == "void" else available)),
                    live_status="red" if r.is_red else r.tax_status,
                    live_status_label=_inv_status_label(r),
                    memo=r.remark,
                )
            )
    elif kind == "bank_tx":
        q = select(BankTransaction).where(
            BankTransaction.entity_id == eid,
            BankTransaction.direction == "out",

        ).order_by(BankTransaction.id.desc())
        if kw:
            q = q.where(
                BankTransaction.counterparty_raw.contains(kw, autoescape=True)
                | BankTransaction.raw_summary.contains(kw, autoescape=True)
            )
        rows = db.execute(q.limit(30)).scalars().all()
        for r in rows:
            out.append(
                FinanceCandidateOut(
                    link_kind="bank_tx",
                    target_id=r.id,
                    doc_no=f"BTX-{r.id}",
                    doc_date=r.tx_date.isoformat(),
                    party_name=r.counterparty_raw,
                    amount=str(quantize_money(r.amount)),
                    live_status=r.claim_status,
                    live_status_label=_bank_status_label(r.claim_status),
                    memo=r.raw_summary,
                )
            )
    else:
        raise AppError("INVALID_LINK_KIND", f"不支持的财务类型: {kind}", status_code=400)
    return out


def _invoice_claim_context(
    db: Session, inv: Invoice, source: PurchaseSource
) -> tuple[Decimal, Decimal, CoffeePurchaseFinanceLink | None, Decimal, Decimal]:
    """Fetch invoice cap/availability, live link and source budgets in one SQL round-trip.

    Returns (coffee_cap, available_for_source, existing_link, source_purchase_total,
    source_active_invoice_links_excluding_this_invoice).
    """
    assigned_sq, red_total_sq, red_coffee_sq = _coffee_cap_subqueries()
    link = CoffeePurchaseFinanceLink
    used_other_link = aliased(CoffeePurchaseFinanceLink)
    source_used_link = aliased(CoffeePurchaseFinanceLink)
    used_other_sq = (
        select(func.coalesce(func.sum(used_other_link.linked_amount), 0))
        .where(
            used_other_link.link_kind == "invoice",
            used_other_link.target_id == Invoice.id,
            used_other_link.status == "active",
            used_other_link.purchase_source_id != source.id,
        )
        .correlate(Invoice)
        .scalar_subquery()
    )
    purchase_total_sq = (
        select(func.coalesce(func.sum(GoodsReceiptLine.line_cost_total), 0))
        .join(GoodsReceipt, GoodsReceipt.id == GoodsReceiptLine.receipt_id)
        .where(
            GoodsReceipt.purchase_source_id == source.id,
            GoodsReceipt.entity_id == Invoice.entity_id,
            GoodsReceipt.po_id.is_(None),
            GoodsReceipt.status.in_(("draft", "posted")),
        )
        .correlate(Invoice)
        .scalar_subquery()
    )
    source_used_sq = (
        select(func.coalesce(func.sum(source_used_link.linked_amount), 0))
        .where(
            source_used_link.purchase_source_id == source.id,
            source_used_link.link_kind == "invoice",
            source_used_link.status == "active",
            source_used_link.target_id != Invoice.id,
        )
        .correlate(Invoice)
        .scalar_subquery()
    )
    existing_on = and_(
        link.purchase_source_id == source.id,
        link.link_kind == "invoice",
        link.target_id == Invoice.id,
        link.status != "released",
    )
    row = db.execute(
        select(
            link,
            assigned_sq,
            red_total_sq,
            red_coffee_sq,
            used_other_sq,
            purchase_total_sq,
            source_used_sq,
        )
        .select_from(Invoice)
        .outerjoin(link, existing_on)
        .where(Invoice.id == inv.id)
    ).first()
    if row is None:
        return Decimal("0"), Decimal("0"), None, Decimal("0"), Decimal("0")
    existing, assigned, red_total, red_coffee, used_other, purchase_total, source_used = row
    cap = _coffee_cap_value(inv, assigned, red_total, red_coffee)
    available = max(Decimal("0"), cap - Decimal(used_other or 0))
    return (
        cap,
        available,
        existing,
        Decimal(purchase_total or 0),
        Decimal(source_used or 0),
    )


def create_manual_finance_link(
    db: Session,
    source: PurchaseSource,
    payload: FinanceLinkCreateRequest,
    actor: CurrentUser,
    *,
    project_claim: bool = False,
    commit: bool = True,
    scope_verified: bool = False,
    locked_invoice: Invoice | None = None,
    source_locked: bool = False,
    amount_mode: str = "set",
) -> FinanceLinkRecordOut:
    if project_claim:
        if payload.link_kind != "invoice":
            raise AppError("FORBIDDEN", "仅咖啡项目取得发票可通过收件箱领取", status_code=403)
        if not scope_verified and not (actor.roles & FINANCE_WRITE_ROLES):
            from app.modules.business_bridge.router import check_scope
            from .invoice_pool import coffee_lines
            line_id = db.scalar(coffee_lines())
            if line_id is None:
                raise AppError("FORBIDDEN", "仅咖啡项目取得发票可通过收件箱领取", status_code=403)
            check_scope(db, actor, source.entity_id, line_id, True)
    else:
        _require_finance_write(actor)
    eid = source.entity_id
    kind = payload.link_kind
    tid = payload.target_id
    linked_amt = payload.linked_amount
    precomputed_total: Decimal | None = None
    precomputed_available: Decimal | None = None
    existing: CoffeePurchaseFinanceLink | None = None
    purchase_total = Decimal("0")
    source_used = Decimal("0")
    reference = payload.reference_reason is not None
    if payload.restore_ignored and (kind != "bank_tx" or not reference):
        raise AppError("RESTORE_REASON", "取消忽略需填写原因", status_code=400)
    if reference and (project_claim or not payload.reference_reason.strip()):
        raise AppError("REFERENCE_REASON", "请通过财务核对填写留档原因", status_code=400)
    if payload.goods_receipt_id is not None:
        receipt = db.get(GoodsReceipt, payload.goods_receipt_id, with_for_update=True, populate_existing=True)
        if not receipt or (receipt.status == "reversed" and not reference) or receipt.purchase_source_id != source.id or receipt.entity_id != eid:
            raise AppError("RECEIPT_MISMATCH", "入库单已冲销或与本次采购来源不一致", status_code=409)

    if kind == "personal_advance":
        target = db.get(PersonalAdvance, tid, with_for_update=True, populate_existing=True)
        if not target or target.entity_id != eid:
            raise AppError("TARGET_NOT_FOUND", "个人垫付单不存在或不属于当前经营主体", status_code=404)
        if linked_amt is None:
            linked_amt = Decimal(target.total_amount)
    elif kind == "operating_expense":
        target = db.get(OperatingExpense, tid, with_for_update=True, populate_existing=True)
        if not target or target.entity_id != eid:
            raise AppError("TARGET_NOT_FOUND", "报销/费用单不存在或不属于当前经营主体", status_code=404)
        if linked_amt is None:
            linked_amt = Decimal(target.amount)
    elif kind == "invoice":
        if locked_invoice is not None and locked_invoice.id == tid:
            target = locked_invoice
        else:
            from app.modules.business_bridge.router import lock_invoice_families
            lock_invoice_families(db, [tid])
            target = db.get(Invoice, tid, with_for_update=True, populate_existing=True)
        if not target or target.entity_id != eid or target.direction != "input":
            raise AppError("TARGET_NOT_FOUND", "取得发票不存在或不属于当前经营主体", status_code=404)
        if not reference and _is_non_historical_posted_je(db, target.journal_entry_id):
            raise AppError("INVOICE_POSTED", "请先处理关联凭证，再修改采购领取", status_code=409)
        if not reference and target.tax_status == "void":
            raise AppError("VOID_INVOICE", "作废发票不可关联", status_code=409)
        if source.currency_code != "CNY" or target.currency_code != "CNY":
            raise AppError("CURRENCY_UNSUPPORTED", "咖啡采购发票核对仅支持人民币", status_code=409)
        if not reference and target.is_red:
            raise AppError("RED_INVOICE_LINK", "红票随原蓝票冲减，不单独领取到采购订单", status_code=409)
        if project_claim and not source_locked:
            # Keep the global lock order (invoice family first, then purchase
            # source) while serializing source-level claim budgets before we
            # read them.
            db.execute(select(PurchaseSource.id).where(PurchaseSource.id == source.id).with_for_update()).one()
            source_locked = True
        precomputed_total, precomputed_available, existing, purchase_total, source_used = (
            _invoice_claim_context(db, target, source)
        )
        if not reference and precomputed_total <= 0:
            raise AppError("COFFEE_INVOICE_NOT_ALLOCATED", "发票未分配到咖啡业务或已无可用金额，请先在会计发票池核对", status_code=409)
        if linked_amt is None:
            if existing is not None and existing.linked_amount is not None:
                linked_amt = existing.linked_amount
            else:
                linked_amt = precomputed_available
        elif amount_mode == "add" and not reference and existing is not None and existing.status == "active" and existing.linked_amount is not None:
            if linked_amt <= 0 or linked_amt != quantize_money(linked_amt):
                raise AppError("INVOICE_AMOUNT_EXCEEDED", f"关联金额须为正数且精确到分，可用余额为 {precomputed_available} 元", status_code=409)
            linked_amt = quantize_money(existing.linked_amount + linked_amt)
    elif kind == "bank_tx":
        target = db.get(BankTransaction, tid, with_for_update=True, populate_existing=True)
        if not target or target.entity_id != eid or target.direction != "out" or (not reference and target.claim_status in {"ignored", "claimed_transfer"}):
            raise AppError("TARGET_NOT_FOUND", "银行付款流水不存在或不属于当前经营主体", status_code=404)
        if linked_amt is None:
            linked_amt = Decimal(target.amount)
    else:
        raise AppError("INVALID_LINK_KIND", "不支持的财务关联类型", status_code=400)

    available = (
        precomputed_available
        if precomputed_available is not None
        else _available(db, kind, target, source.id, precomputed_total=precomputed_total)
    )
    if reference:
        linked_amt = Decimal("0")
    elif linked_amt <= 0 or linked_amt > available or linked_amt != quantize_money(linked_amt):
        code = "INVOICE_AMOUNT_EXCEEDED" if kind == "invoice" else "LINK_AMOUNT_EXCEEDED"
        raise AppError(code, f"关联金额须为正数且精确到分，可用余额为 {available} 元", status_code=409)

    if kind != "invoice":
        existing = db.execute(
            select(CoffeePurchaseFinanceLink).where(
                CoffeePurchaseFinanceLink.purchase_source_id == source.id,
                CoffeePurchaseFinanceLink.link_kind == kind,
                CoffeePurchaseFinanceLink.target_id == tid,
                CoffeePurchaseFinanceLink.status != "released",
            )
        ).scalar_one_or_none()
    if reference and existing and existing.status == "active":
        raise AppError("LINK_ALREADY_ACTIVE", "已有有效关联，请先解除后再留档", status_code=409)
    if payload.restore_ignored:
        if target.claim_status != "ignored" or target.journal_entry_id or target.subledger_settlement_id:
            raise AppError("BANK_STATUS_CHANGED", "流水状态已变化，请刷新核对", status_code=409)
        target.claim_status = "unclaimed"
        write_audit_log(db, actor_user_id=actor.id, actor_username=actor.username,
                        action="coffee.purchase_finance.restore_bank", resource_type="bank_transaction",
                        resource_id=target.id, before_snapshot={"claim_status": "ignored"},
                        after_snapshot={"claim_status": "unclaimed", "reason": payload.reference_reason.strip()},
                        ip_address=actor.ip_address)
    before = ({"status": existing.status, "amount": str(existing.linked_amount),
               "basis": existing.match_basis, "receipt": existing.goods_receipt_id} if existing else None)
    status = "pending_confirm" if reference else "active"
    basis = "人工留档（不核销）：" + payload.reference_reason.strip() if reference else payload.match_basis.strip()
    if existing:
        existing.status = status
        existing.match_mode = "manual"
        existing.match_basis = basis
        existing.linked_amount = linked_amt
        existing.goods_receipt_id = payload.goods_receipt_id or existing.goods_receipt_id
        lk = existing
    else:
        lk = CoffeePurchaseFinanceLink(
            entity_id=eid,
            purchase_source_id=source.id,
            goods_receipt_id=payload.goods_receipt_id,
            link_kind=kind,
            target_id=tid,
            linked_amount=linked_amt,
            match_mode="manual",
            match_basis=basis,
            status=status,
            created_by=actor.id,
        )
        db.add(lk)
    db.flush()
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="coffee.purchase_finance.link",
        before_snapshot=before,
        resource_type="coffee_purchase_finance_link",
        resource_id=lk.id,
        after_snapshot={
            "status": status, "receipt": lk.goods_receipt_id,
            "purchase_source_id": source.id,
            "link_kind": kind,
            "target_id": tid,
            "linked_amount": str(linked_amt),
            "match_basis": lk.match_basis,
        },
        ip_address=actor.ip_address,
    )
    if kind == "invoice":
        record = FinanceLinkRecordOut(
            id=lk.id,
            link_kind=lk.link_kind,
            target_id=lk.target_id,
            doc_no=target.invoice_no,
            doc_date=target.issue_date.isoformat(),
            party_name=target.counterparty_name,
            amount=str(quantize_money(target.total_amount)),
            linked_amount=str(quantize_money(lk.linked_amount)) if lk.linked_amount is not None else None,
            live_status=target.tax_status,
            live_status_label=_inv_status_label(target),
            match_mode=lk.match_mode,
            match_basis=lk.match_basis,
            status=lk.status,
            extra_info={"is_red": target.is_red, "original_invoice_no": target.original_invoice_no},
            created_at=lk.created_at,
        )
    elif kind == "personal_advance":
        pnames = _party_name_map(db, {target.employee_party_id})
        record = FinanceLinkRecordOut(
            id=lk.id,
            link_kind=lk.link_kind,
            target_id=lk.target_id,
            doc_no=target.advance_no,
            doc_date=target.claim_date.isoformat(),
            party_name=pnames.get(target.employee_party_id, f"往来 #{target.employee_party_id}"),
            amount=str(quantize_money(target.total_amount)),
            linked_amount=str(quantize_money(lk.linked_amount)) if lk.linked_amount is not None else None,
            live_status=target.status,
            live_status_label=_adv_status_label(target.status),
            match_mode=lk.match_mode,
            match_basis=lk.match_basis,
            status=lk.status,
            extra_info={"memo": target.memo},
            created_at=lk.created_at,
        )
    elif kind == "operating_expense":
        pnames = _party_name_map(db, {target.party_id} if target.party_id else set())
        record = FinanceLinkRecordOut(
            id=lk.id,
            link_kind=lk.link_kind,
            target_id=lk.target_id,
            doc_no=target.expense_no,
            doc_date=target.expense_date.isoformat(),
            party_name=pnames.get(target.party_id, "") if target.party_id else "",
            amount=str(quantize_money(target.amount)),
            linked_amount=str(quantize_money(lk.linked_amount)) if lk.linked_amount is not None else None,
            live_status=target.allocation_status,
            live_status_label="已过账费用" if target.journal_entry_id else "草稿费用",
            match_mode=lk.match_mode,
            match_basis=lk.match_basis,
            status=lk.status,
            extra_info={"description": target.description},
            created_at=lk.created_at,
        )
    else:
        pnames = _party_name_map(db, {target.party_id} if target.party_id and not target.counterparty_raw else set())
        record = FinanceLinkRecordOut(
            id=lk.id,
            link_kind=lk.link_kind,
            target_id=lk.target_id,
            doc_no=f"BTX-{target.id}",
            doc_date=target.tx_date.isoformat(),
            party_name=target.counterparty_raw or (pnames.get(target.party_id, "") if target.party_id else ""),
            amount=str(quantize_money(target.amount)),
            linked_amount=str(quantize_money(lk.linked_amount)) if lk.linked_amount is not None else None,
            live_status=target.claim_status,
            live_status_label=_bank_status_label(target.claim_status),
            match_mode=lk.match_mode,
            match_basis=lk.match_basis,
            status=lk.status,
            extra_info={"raw_summary": target.raw_summary},
            created_at=lk.created_at,
        )
    if commit:
        db.commit()
    else:
        db.flush()
    return record


def release_finance_link(
    db: Session,
    source: PurchaseSource,
    link_id: int,
    reason: str,
    actor: CurrentUser,
) -> None:
    _require_finance_write(actor)
    if not reason.strip():
        raise AppError("RELEASE_REASON_REQUIRED", "请填写解除关联原因", status_code=400)
    candidate = db.get(CoffeePurchaseFinanceLink, link_id)
    if candidate and candidate.purchase_source_id == source.id and candidate.link_kind == "invoice":
        from app.modules.business_bridge.router import lock_invoice_families
        lock_invoice_families(db, [candidate.target_id])
    lk = db.execute(
        select(CoffeePurchaseFinanceLink)
        .where(
            CoffeePurchaseFinanceLink.id == link_id,
            CoffeePurchaseFinanceLink.purchase_source_id == source.id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if not lk:
        raise AppError("LINK_NOT_FOUND", "财务关联记录不存在", status_code=404)
    if lk.status == "released":
        return
    if lk.link_kind == "invoice" and lk.status == "active":
        je_id = db.scalar(select(Invoice.journal_entry_id).where(Invoice.id == lk.target_id))
        if _is_non_historical_posted_je(db, je_id):
            raise AppError("INVOICE_POSTED", "已关联凭证，不能直接撤销采购领取", status_code=409)
    lk.status = "released"
    lk.released_by = actor.id
    lk.released_at = datetime.now(timezone.utc)
    lk.release_reason = reason.strip()
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="coffee.purchase_finance.release",
        resource_type="coffee_purchase_finance_link",
        resource_id=lk.id,
        after_snapshot={"release_reason": lk.release_reason, "target_id": lk.target_id, "link_kind": lk.link_kind},
        ip_address=actor.ip_address,
    )
    db.commit()


register_finance_evidence_listener(handle_finance_evidence)
