"""Read-only reconstruction of the printed invoice face from the archived original workbook.

Never writes to the ledger: the preview only reads the invoice row, its lines and the
archived Excel original, then renders a simulated face for human review.
"""
from __future__ import annotations

import warnings
from decimal import Decimal, InvalidOperation
from io import BytesIO

from openpyxl import load_workbook
from sqlalchemy.orm import Session

from app.core.storage import StorageBackend
from app.modules.evidence import service as evidence_service
from app.modules.foundation.models import Entity, Party
from app.modules.treasury.invoice_workbook import pick, txt
from app.modules.treasury.models import Invoice, InvoiceLine

BASE_SHEET = "发票基础信息"
DETAIL_SHEET = "信息汇总表"


def _money(value: object) -> str:
    if value is None or value == "":
        return ""
    try:
        return str(Decimal(str(value)).quantize(Decimal("0.01")))
    except (InvalidOperation, ValueError):
        return txt(value)


def _plain(value: object) -> str:
    if value is None or value == "":
        return ""
    try:
        return format(Decimal(str(value)).normalize(), "f")
    except (InvalidOperation, ValueError):
        return txt(value)


def _rate_text(value: object) -> str:
    raw = txt(value)
    if not raw:
        return ""
    try:
        rate = Decimal(raw)
    except InvalidOperation:
        return raw
    if rate <= 1:
        percent = (rate * 100).normalize()
        return f"{percent}%"
    return raw if raw.endswith("%") else f"{raw}%"


def _sheet_rows(workbook, title: str) -> list[dict[str, object]]:
    if title not in workbook.sheetnames:
        return []
    iterator = workbook[title].iter_rows(values_only=True)
    headers = [txt(v) or f"列{i + 1}" for i, v in enumerate(next(iterator, ()))]
    rows: list[dict[str, object]] = []
    for values in iterator:
        if not any(txt(v) for v in values):
            continue
        rows.append(dict(zip(headers, values)))
    return rows


def _matches(row: dict[str, object], invoice: Invoice) -> bool:
    number = txt(row.get("数电发票号码")) or txt(row.get("发票号码"))
    if number != invoice.invoice_no:
        return False
    code = txt(row.get("发票代码"))
    return not invoice.invoice_code or not code or code == invoice.invoice_code


def _from_workbook(content: bytes, invoice: Invoice) -> dict[str, object] | None:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
    try:
        base_rows = _sheet_rows(workbook, BASE_SHEET)
        detail_rows = _sheet_rows(workbook, DETAIL_SHEET)
        base = next((row for row in base_rows if _matches(row, invoice)), None)
        lines = [
            {
                "name": pick(row, "货物或应税劳务名称", "货物或应税劳务、服务名称", "项目名称", "商品名称"),
                "spec": pick(row, "规格型号"),
                "unit": pick(row, "单位"),
                "quantity": pick(row, "数量"),
                "price": pick(row, "单价"),
                "amount": _money(row.get("金额")),
                "rate": txt(row.get("税率")),
                "tax": _money(row.get("税额")),
            }
            for row in detail_rows
            if _matches(row, invoice)
        ]
        if not base and not lines:
            return None
        return {"base": base or {}, "lines": lines}
    finally:
        workbook.close()


def build(db: Session, storage: StorageBackend, invoice: Invoice, entity: Entity | None) -> dict[str, object]:
    source = ""
    restored: dict[str, object] | None = None
    if invoice.evidence_file_id:
        try:
            evidence, content = evidence_service.download_evidence_bytes(db, storage, invoice.evidence_file_id)
            source = evidence.original_filename
            restored = _from_workbook(content, invoice)
        except Exception:
            restored = None

    base = (restored or {}).get("base", {})
    lines = (restored or {}).get("lines", []) or []
    is_input = invoice.direction == "input"
    entity_name = entity.name if entity else ""
    entity_tax_id = (entity.tax_id or "").strip() if entity else ""
    party = db.get(Party, invoice.party_id) if invoice.party_id is not None else None
    party_tax_id = (party.tax_id or "").strip() if party else ""

    buyer = pick(base, "购买方名称") or pick(base, "购方名称")
    seller = pick(base, "销方名称") or pick(base, "销售方名称")
    if not buyer:
        buyer = entity_name if is_input else invoice.counterparty_name
    if not seller:
        seller = invoice.counterparty_name if is_input else entity_name

    if not lines:
        fallback = db.query(InvoiceLine).filter(InvoiceLine.invoice_id == invoice.id).order_by(InvoiceLine.line_no).all()
        lines = [
            {
                "name": line.item_name,
                "spec": line.spec or "",
                "unit": line.unit or "",
                "quantity": _plain(line.quantity),
                "price": _plain(line.unit_price),
                "amount": _money(line.amount_excl_tax),
                "rate": _rate_text(line.tax_rate),
                "tax": _money(line.tax_amount),
            }
            for line in fallback
        ]

    net = _money(base.get("金额")) or _money(invoice.amount_excl_tax)
    tax = _money(base.get("税额")) or _money(invoice.tax_amount)
    total = _money(base.get("价税合计")) or _money(invoice.total_amount)
    issue_date = txt(base.get("开票日期")) or invoice.issue_date.isoformat()
    status = pick(base, "发票状态") or ("红字发票" if invoice.is_red else "正常")

    return {
        "record": {
            "number": invoice.invoice_no,
            "code": invoice.invoice_code,
            "date": issue_date,
            "seller": seller,
            "buyer": buyer,
            "net": net,
            "tax": tax,
            "total": total,
            "type": invoice.invoice_type or "数电发票",
            "invoice_status": status,
            "is_red": invoice.is_red,
        },
        "lines": lines,
        "source": source,
        "restored": restored is not None,
        "extra": {
            "buyer_tax_id": (
                pick(base, "购方识别号")
                or pick(base, "购买方识别号")
                or (entity_tax_id if is_input else party_tax_id)
            ),
            "seller_tax_id": (
                pick(base, "销方识别号")
                or pick(base, "销售方识别号")
                or (party_tax_id if is_input else entity_tax_id)
            ),
            "issuer": pick(base, "开票人"),
            "remark": pick(base, "备注") or invoice.remark,
        },
    }
