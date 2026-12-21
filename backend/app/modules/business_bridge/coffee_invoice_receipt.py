"""Invoice-led coffee receipt matching and draft creation."""
from decimal import Decimal
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select, or_
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import AppError
from app.modules.foundation.deps import CurrentUser, get_current_user
from app.modules.treasury.models import Invoice, InvoiceLine
from app.modules.coffee.models import GoodsReceipt, GoodsReceiptLine, PurchaseSource, Item, Warehouse
from app.modules.coffee.schemas import DirectGoodsReceiptCreateRequest, FinanceLinkCreateRequest
from app.modules.coffee import receipt_service, finance_recon_service
from app.modules.coffee.invoice_pool import coffee_invoice_cap
from .models import alloc
import re

router = APIRouter()


def product_text(value):
    # Tax exports prefix names with a classification such as *软饮料*.
    text = re.sub(r"^\*[^*]+\*", "", value or "")
    return re.sub(r"[\W_]+", "", text).casefold()


def checked_invoice(db, u, entity_id, line_id, allocation_id, lock=False):
    from .router import check_scope, active_line, invoice
    check_scope(db, u, entity_id, line_id, True)
    if active_line(db, line_id).code != "coffee":
        raise AppError("SCOPE_MISMATCH", "仅咖啡业务支持此操作", status_code=403)
    a = db.execute(select(alloc).where(alloc.c.id == allocation_id, alloc.c.active.is_(True))).mappings().first()
    if not a or a["business_line_id"] != line_id:
        raise AppError("SCOPE_MISMATCH", "发票归属已变化", status_code=409)
    inv = invoice(db, a["invoice_id"], lock)
    if inv.entity_id != entity_id or inv.direction != "input" or inv.is_red or inv.tax_status == "void" or inv.journal_entry_id:
        raise AppError("INVOICE_INVALID", "仅可处理当前主体未制证的有效蓝字取得发票", status_code=409)
    return inv


@router.get("/project/coffee-invoice-receipt-options")
def options(entity_id: int, business_line_id: int, allocation_id: int,
            search: str = Query("", max_length=120), db: Session = Depends(get_db),
            u: CurrentUser = Depends(get_current_user)):
    inv = checked_invoice(db, u, entity_id, business_line_id, allocation_id)
    lines = db.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id == inv.id).order_by(InvoiceLine.line_no)).all()
    items = db.scalars(select(Item).where(Item.entity_id == entity_id, Item.is_active.is_(True)).order_by(Item.sku_code)).all()
    suggestions = {}
    for ln in lines:
        name = product_text(ln.item_name)
        matches = [i.id for i in items if name and product_text(i.name) == name]
        suggestions[ln.line_no] = matches[0] if len(matches) == 1 else None
    suggested_ids = {i for i in suggestions.values() if i is not None}
    q = select(GoodsReceipt, PurchaseSource).join(PurchaseSource, PurchaseSource.id == GoodsReceipt.purchase_source_id).where(
        GoodsReceipt.entity_id == entity_id, GoodsReceipt.po_id.is_(None), GoodsReceipt.status.in_(("draft", "posted")))
    if search.strip():
        term = search.strip()
        q = q.where(or_(GoodsReceipt.receipt_no.contains(term, autoescape=True),
            PurchaseSource.platform_order_no.contains(term, autoescape=True), PurchaseSource.supplier_name.contains(term, autoescape=True)))
    else:
        item_match = select(GoodsReceiptLine.receipt_id).where(GoodsReceiptLine.item_id.in_(suggested_ids))
        q = q.where(or_(PurchaseSource.supplier_name == inv.counterparty_name, GoodsReceipt.id.in_(item_match)))
    pairs = db.execute(q.order_by(GoodsReceipt.id.desc()).limit(100)).all()
    ids = [r.id for r, _ in pairs]
    receipt_lines = db.scalars(select(GoodsReceiptLine).where(GoodsReceiptLine.receipt_id.in_(ids))).all() if ids else []
    grouped = {}
    for ln in receipt_lines:
        grouped.setdefault(ln.receipt_id, []).append(ln)
    warehouses = db.scalars(select(Warehouse).where(Warehouse.entity_id == entity_id, Warehouse.is_active.is_(True)).order_by(Warehouse.code)).all()
    return {
        "invoice": {"number": inv.invoice_no, "supplier": inv.counterparty_name, "total": str(inv.total_amount),
            "lines": [{"line_no": l.line_no, "name": l.item_name, "spec": l.spec, "unit": l.unit,
                "quantity": str(l.quantity) if l.quantity is not None else None,
                "net": str(l.amount_excl_tax), "tax_rate": str(l.tax_rate),
                "suggested_item_id": suggestions.get(l.line_no)} for l in lines]},
        "receipts": [{"id": r.id, "source_id": src.id, "number": r.receipt_no, "order_no": src.platform_order_no,
            "platform": src.platform_code, "supplier": src.supplier_name, "status": r.status,
            "amount": str(sum((l.line_cost_total for l in grouped.get(r.id, [])), Decimal(0))),
            "items": [l.product_name_snapshot for l in grouped.get(r.id, [])]} for r, src in pairs],
        "items": [{"id": i.id, "sku": i.sku_code, "name": i.name, "unit": i.uom_code} for i in items],
        "warehouses": [{"id": w.id, "name": w.name} for w in warehouses],
    }


class DraftRequest(BaseModel):
    entity_id: int
    business_line_id: int
    allocation_id: int
    amount: str = Field(min_length=1, max_length=40)
    receipt: DirectGoodsReceiptCreateRequest


@router.post("/project/coffee-invoice-receipt-draft")
def create_draft(p: DraftRequest, db: Session = Depends(get_db), u: CurrentUser = Depends(get_current_user)):
    try:
        inv = checked_invoice(db, u, p.entity_id, p.business_line_id, p.allocation_id, True)
        if p.receipt.entity_id != p.entity_id:
            raise AppError("SCOPE_MISMATCH", "入库主体不一致", status_code=409)
        src = p.receipt.source
        # Serialize source creation with the same lock used by the receipt service.
        from sqlalchemy import func
        db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(
            f"psrc:{p.entity_id}:{src.platform_code.strip().lower()}:{src.platform_order_no.strip()}", 0))))
        existing = db.scalar(select(GoodsReceipt.id).join(PurchaseSource, GoodsReceipt.purchase_source_id == PurchaseSource.id).where(
            PurchaseSource.entity_id == p.entity_id, PurchaseSource.platform_code == src.platform_code.strip().lower(),
            PurchaseSource.platform_order_no == src.platform_order_no.strip(), GoodsReceipt.status.in_(("draft", "posted"))))
        if existing:
            raise AppError("RECEIPT_EXISTS", "该平台订单已有入库单，请先匹配已有单据", status_code=409)
        receipt = receipt_service.create_direct_goods_receipt(db, p.receipt, u, commit=False, auto_match=False)
        source = db.get(PurchaseSource, receipt.purchase_source_id)
        link = finance_recon_service.create_manual_finance_link(db, source,
            FinanceLinkCreateRequest(link_kind="invoice", target_id=inv.id, goods_receipt_id=receipt.id,
                linked_amount=p.amount, match_basis="从取得发票核对创建采购入库草稿"),
            u, project_claim=True, commit=False)
        db.commit()
        return {"receipt_id": receipt.id, "receipt_no": receipt.receipt_no, "link_id": link.id}
    except Exception:
        db.rollback()
        raise
