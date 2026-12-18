"""Explicitly confirmed local import of a single cloud finance invoice."""
import hashlib
import json
import re
from datetime import date
from decimal import Decimal, InvalidOperation

from sqlalchemy import select

from app.core.errors import AppError
from app.modules.evidence import service as evidence
from app.modules.evidence.models import EvidenceLink
from app.modules.treasury import service as treasury
from app.modules.treasury.models import Invoice
from app.modules.treasury.schemas import InvoiceCreateRequest
from .lemon_read import read_invoice_snapshot


def invalid(message):
    raise AppError("CLOUD_INVOICE_REVIEW", message, status_code=409)


def money(value):
    try:
        n = Decimal(str(value).replace(",", "").strip())
        if not n.is_finite() or n != n.quantize(Decimal("0.01")):
            raise ValueError()
        return n
    except (InvalidOperation, ValueError):
        invalid("云端金额格式异常，请人工核对")


def normalize(entity_id, direction, period_id, number, header, entries):
    if header.get("发票状态") != "正常":
        invalid("仅支持状态正常的蓝字发票，红冲或作废需人工处理")
    try:
        issued = date.fromisoformat(str(header["开票日期"])[:10]).isoformat()
    except (KeyError, ValueError):
        invalid("开票日期缺失或格式异常")
    partner = header.get("供应商名称" if direction == "input" else "客户名称")
    if not partner or not header.get("发票种类") or not entries:
        invalid("发票抬头、票种或商品明细缺失")
    lines = []
    for row in entries:
        if str(row.get("发票号码")) != number or str(row.get("开票日期"))[:10] != issued:
            invalid("发票明细与主表不一致")
        name = str(row.get("ename") or "").strip()
        rate = str(row.get("taxRateText") or "").strip()
        if not name or not re.fullmatch(r"\d+(?:\.\d+)?%", rate):
            invalid("明细名称或税率不明确，需人工处理")
        tax_rate = Decimal(rate[:-1]) / 100
        net, tax = money(row.get("金额")), money(row.get("税额"))
        if net <= 0 or tax < 0 or not 0 <= tax_rate <= 1:
            invalid("红字或异常金额需人工处理")
        lines.append({"item_name": name, "tax_rate": str(tax_rate),
                      "amount_excl_tax": str(net), "tax_amount": str(tax)})
    net = sum((Decimal(x["amount_excl_tax"]) for x in lines), Decimal(0))
    tax = sum((Decimal(x["tax_amount"]) for x in lines), Decimal(0))
    if net != money(header.get("合计金额")) or tax != money(header.get("合计税额")) or net + tax != money(header.get("价税合计")):
        invalid("明细合计与云端发票主表不一致")
    return {"source": "ningmengyun_acc_snapshot", "entity_id": entity_id, "direction": direction,
            "period_id": period_id, "invoice_no": number, "invoice_code": str(header.get("发票代码") or ""),
            "invoice_type": str(header["发票种类"]), "issue_date": issued,
            "counterparty_name": str(partner), "lines": lines, "total": str(net + tax)}


def encoded(snapshot):
    return json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def preview(db, entity, direction, period_id, number):
    header, entries = read_invoice_snapshot(entity, direction, period_id, number)
    snapshot = normalize(entity.id, direction, period_id, number, header, entries)
    digest = hashlib.sha256(encoded(snapshot)).hexdigest()
    existing = db.scalar(select(Invoice.id).where(Invoice.entity_id == entity.id,
                         Invoice.direction == direction, Invoice.invoice_no == number))
    return snapshot, digest, existing


def confirm(db, storage, entity, direction, period_id, number, digest, actor):
    # Re-read the provider before taking the local write lock.
    snapshot, actual, _ = preview(db, entity, direction, period_id, number)
    if actual != digest:
        invalid("云端数据已变化，请重新预览")
    from app.modules.foundation.models import Entity
    db.execute(select(Entity.id).where(Entity.id == entity.id).with_for_update()).one()
    existing = db.scalar(select(Invoice.id).where(Invoice.entity_id == entity.id,
                         Invoice.direction == direction, Invoice.invoice_no == number))
    if existing:
        invalid("本地已存在该发票，请在发票台账核对")
    content = encoded(snapshot)
    ef, _ = evidence.archive_evidence_file(
        db, storage, data=content, filename=f"cloud-finance-{direction}-{number}.json",
        content_type="application/json", file_category="cloud_invoice_snapshot",
        entity_id=entity.id, actor=actor, commit=False)
    payload = InvoiceCreateRequest(entity_id=entity.id, invoice_no=number,
        invoice_code=snapshot["invoice_code"], invoice_type=snapshot["invoice_type"],
        issue_date=snapshot["issue_date"], counterparty_name=snapshot["counterparty_name"],
        currency_code="CNY", exchange_rate="1", lines=snapshot["lines"],
        remark="柠檬云财务数据导入，原始发票文件待补充")
    invoice = treasury.create_invoice(db, direction=direction, payload=payload, actor=actor, commit=False)
    invoice.source_system = "ningmengyun_acc"
    db.add(EvidenceLink(evidence_file_id=ef.id, target_type="invoice", target_id=str(invoice.id),
                        relation_role="cloud_snapshot", created_by=actor.id))
    db.commit()
    return {"invoice_id": invoice.id, "snapshot_id": ef.id, "original_pending": True}
