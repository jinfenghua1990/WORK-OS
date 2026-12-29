"""Red-ink, cross-period, and abnormal invoice reconciliation helpers (zero migration)."""
import re
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.modules.foundation.service import write_audit_log
from .models import Invoice

_RE_CODE_NO = re.compile(r"对应正数发票代码\s*[:：]\s*(\d+)\s*[,，;；]?\s*(?:发票)?号码\s*[:：]\s*(\d+)")
_RE_DIGITAL_NO = re.compile(r"(?:(?:被红冲|对应|原)蓝字(?:数电)?发?票号码|原蓝票号码)\s*[:：]\s*(\d+)")


def extract_original_ref(remark: str | None) -> tuple[str | None, str | None]:
    """Extract (original_invoice_code, original_invoice_no) from a red-ink invoice remark."""
    text = remark or ""
    m = _RE_CODE_NO.search(text)
    if m:
        return m.group(1), m.group(2)
    m2 = _RE_DIGITAL_NO.search(text)
    if m2:
        return None, m2.group(1)
    return None, None


def _money(val: Decimal | None) -> str:
    return f"{(val or Decimal('0')).quantize(Decimal('0.01'))}"


def get_invoice_anomalies(
    db: Session,
    entity_id: int | None = None,
    period_ym: str | None = None,
) -> dict:
    stmt = select(Invoice)
    if entity_id is not None:
        stmt = stmt.where(Invoice.entity_id == entity_id)
    all_invoices = list(db.scalars(stmt.order_by(Invoice.issue_date.desc(), Invoice.id.desc())))

    period = (period_ym or "").strip() or None
    if period and (len(period) != 7 or period[4] != "-"):
        raise AppError("PERIOD_INVALID", "会计期间格式应为 YYYY-MM", status_code=422)

    by_id = {inv.id: inv for inv in all_invoices}
    positive_index: dict[tuple[int, str, str], list[Invoice]] = {}
    for inv in all_invoices:
        if not inv.is_red and inv.tax_status != "void":
            key = (inv.entity_id, inv.direction, inv.counterparty_name.strip())
            positive_index.setdefault(key, []).append(inv)

    red_rows: list[dict] = []
    cross_period_rows: list[dict] = []
    abnormal_rows: list[dict] = []
    red_total = Decimal("0")
    red_unlinked = 0
    void_count = 0
    non_deductible_count = 0

    for inv in all_invoices:
        in_period = (period is None) or (inv.period_ym == period)

        if inv.is_red and in_period:
            red_total += inv.total_amount
            linked_orig = by_id.get(inv.original_invoice_id) if inv.original_invoice_id else None
            if not linked_orig:
                red_unlinked += 1
            candidates = []
            if not linked_orig:
                parsed_code, parsed_no = extract_original_ref(inv.remark)
                target_amt = abs(inv.total_amount)
                if parsed_no:
                    for cand in all_invoices:
                        if (
                            not cand.is_red
                            and cand.entity_id == inv.entity_id
                            and cand.direction == inv.direction
                            and cand.invoice_no == parsed_no
                            and (not parsed_code or cand.invoice_code == parsed_code)
                        ):
                            candidates.append(
                                {
                                    "id": cand.id,
                                    "invoice_no": cand.invoice_no,
                                    "issue_date": cand.issue_date.isoformat(),
                                    "period_ym": cand.period_ym,
                                    "total_amount": _money(cand.total_amount),
                                    "exact_match": True,
                                    "match_type": "remark_exact",
                                }
                            )
                if not candidates:
                    key = (inv.entity_id, inv.direction, inv.counterparty_name.strip())
                    for cand in positive_index.get(key, []):
                        if cand.issue_date <= inv.issue_date and cand.total_amount >= target_amt:
                            exact = cand.total_amount == target_amt
                            candidates.append(
                                {
                                    "id": cand.id,
                                    "invoice_no": cand.invoice_no,
                                    "issue_date": cand.issue_date.isoformat(),
                                    "period_ym": cand.period_ym,
                                    "total_amount": _money(cand.total_amount),
                                    "exact_match": exact,
                                    "match_type": "amount_candidate",
                                }
                            )
                    candidates.sort(key=lambda c: (not c["exact_match"], c["issue_date"]), reverse=False)
                candidates = candidates[:5]

            red_rows.append(
                {
                    "id": inv.id,
                    "entity_id": inv.entity_id,
                    "direction": inv.direction,
                    "invoice_no": inv.invoice_no,
                    "issue_date": inv.issue_date.isoformat(),
                    "period_ym": inv.period_ym,
                    "counterparty_name": inv.counterparty_name,
                    "amount_excl_tax": _money(inv.amount_excl_tax),
                    "tax_amount": _money(inv.tax_amount),
                    "total_amount": _money(inv.total_amount),
                    "tax_status": inv.tax_status,
                    "original_invoice_id": inv.original_invoice_id,
                    "original_invoice_no": linked_orig.invoice_no if linked_orig else inv.original_invoice_no,
                    "original_period_ym": linked_orig.period_ym if linked_orig else None,
                    "is_cross_period": bool(linked_orig and linked_orig.period_ym != inv.period_ym),
                    "candidates": candidates,
                }
            )

        if inv.direction == "input" and inv.tax_cert_period_ym and inv.tax_cert_period_ym != inv.period_ym:
            if period is None or inv.period_ym == period or inv.tax_cert_period_ym == period:
                cross_period_rows.append(
                    {
                        "id": inv.id,
                        "entity_id": inv.entity_id,
                        "invoice_no": inv.invoice_no,
                        "counterparty_name": inv.counterparty_name,
                        "issue_date": inv.issue_date.isoformat(),
                        "period_ym": inv.period_ym,
                        "tax_cert_period_ym": inv.tax_cert_period_ym,
                        "tax_amount": _money(inv.tax_amount),
                        "total_amount": _money(inv.total_amount),
                        "tax_status": inv.tax_status,
                    }
                )

        if inv.tax_status in ("void", "non_deductible") and in_period:
            if inv.tax_status == "void":
                void_count += 1
            else:
                non_deductible_count += 1
            abnormal_rows.append(
                {
                    "id": inv.id,
                    "entity_id": inv.entity_id,
                    "direction": inv.direction,
                    "invoice_no": inv.invoice_no,
                    "counterparty_name": inv.counterparty_name,
                    "issue_date": inv.issue_date.isoformat(),
                    "period_ym": inv.period_ym,
                    "total_amount": _money(inv.total_amount),
                    "tax_amount": _money(inv.tax_amount),
                    "tax_status": inv.tax_status,
                    "remark": inv.remark,
                }
            )

    return {
        "entity_id": entity_id,
        "period_ym": period,
        "summary": {
            "red_count": len(red_rows),
            "red_unlinked_count": red_unlinked,
            "red_total": _money(red_total),
            "cross_period_count": len(cross_period_rows),
            "void_count": void_count,
            "non_deductible_count": non_deductible_count,
        },
        "red_invoices": red_rows,
        "cross_period_inputs": cross_period_rows,
        "abnormal_invoices": abnormal_rows,
    }


def link_red_invoice(
    db: Session,
    red_invoice_id: int,
    original_invoice_id: int | None,
    actor,
    *, original_no: str = "", reason: str = "",
) -> dict:
    red = db.scalar(select(Invoice).where(Invoice.id == red_invoice_id).with_for_update())
    if not red:
        raise AppError("INVOICE_NOT_FOUND", "未找到红字发票", status_code=404)
    if not red.is_red:
        raise AppError("NOT_RED_INVOICE", "仅红字发票可关联原蓝字发票", status_code=422)

    if original_no:
        ids = db.scalars(select(Invoice.id).where(
            Invoice.entity_id == red.entity_id, Invoice.direction == red.direction,
            Invoice.is_red.is_(False), Invoice.invoice_no == original_no,
        ).limit(2)).all()
        if len(ids) != 1:
            raise AppError("ORIGINAL_AMBIGUOUS", "请核对同一主体及方向下的唯一蓝票号码", status_code=409)
        original_invoice_id = ids[0]
    orig = db.scalar(select(Invoice).where(Invoice.id == original_invoice_id).with_for_update())
    if not orig:
        raise AppError("ORIGINAL_NOT_FOUND", "未找到对应的蓝字原发票", status_code=404)
    if orig.is_red:
        raise AppError("ORIGINAL_IS_RED", "被关联的原发票不能是红字发票", status_code=422)
    if red.entity_id != orig.entity_id or red.direction != orig.direction:
        raise AppError("INVOICE_SCOPE_MISMATCH", "红字与原发票的主体或进销项方向不一致", status_code=422)
    if red.tax_status == "void" or orig.tax_status == "void":
        raise AppError("VOID_INVOICE", "作废发票可在采购核对中留档，不参与冲减", status_code=409)
    if red.original_invoice_id and red.original_invoice_id != orig.id and not reason:
        raise AppError("REASON_REQUIRED", "请填写改关联原因", status_code=409)
    used = db.scalar(select(func.sum(func.abs(Invoice.total_amount))).where(
        Invoice.original_invoice_id == orig.id, Invoice.id != red.id,
        Invoice.is_red.is_(True), Invoice.tax_status != "void",
    )) or Decimal("0")
    if abs(red.total_amount) + used > orig.total_amount:
        raise AppError("RED_AMOUNT_EXCEEDS_ORIGINAL", "累计冲减超过蓝票金额，请核对其他红票或改选蓝票", status_code=422)

    before = {
        "original_invoice_id": red.original_invoice_id,
        "original_invoice_no": red.original_invoice_no,
    }
    red.original_invoice_id = orig.id
    red.original_invoice_no = orig.invoice_no
    db.flush()
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="invoice.link_original",
        resource_type="invoice",
        resource_id=red.id,
        before_snapshot=before,
        after_snapshot={
            "reason": reason,
            "original_invoice_id": orig.id,
            "original_invoice_no": orig.invoice_no,
        },
        ip_address=actor.ip_address,
    )
    db.commit()
    return {
        "id": red.id,
        "invoice_no": red.invoice_no,
        "original_invoice_id": orig.id,
        "original_invoice_no": orig.invoice_no,
        "is_cross_period": orig.period_ym != red.period_ym,
    }
