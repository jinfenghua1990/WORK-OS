"""Derived invoice list projection, not an authoritative original record."""
from sqlalchemy import select, tuple_
from app.modules.evidence.models import ImportRawRow, ImportStagedRow
from app.modules.evidence.raw_payloads import RawPayloadReader

DISPLAY_KEY = "invoice_display_v1"


def project_invoice_rows(payloads):
    grouped={}
    for payload in payloads:
        fields=payload.get("fields",payload)
        if not isinstance(fields,dict):
            continue
        number=str(fields.get("数电发票号码") or "").strip()
        if number in {"","-","--","—","——","/"}:
            number=str(fields.get("发票号码") or "").strip()
        if not number:
            continue
        parts=grouped.setdefault(number,{"base":{},"detail":{}})
        kind="base" if payload.get("sheet")=="发票基础信息" else "detail"
        for name,value in fields.items():
            text="" if value is None else str(value).strip()
            if not text:
                continue
            if kind=="base":
                parts["base"][name]=text
            else:
                values=parts["detail"].setdefault(name,[])
                if text not in values:
                    values.append(text)
    result={}
    for number,parts in grouped.items():
        merged=dict(parts["base"])
        for name,values in parts["detail"].items():
            merged[f"明细{name}" if name in {"金额","税额","价税合计"} else name]=" / ".join(values)
        result[number]=merged
    return result


def invoice_display_fields(db, invoices, storage=None):
    keys={(inv.import_batch_id,inv.invoice_no) for inv in invoices if inv.import_batch_id is not None}
    if not keys:
        return {}
    result={}
    for batch_id,number,display in db.execute(select(
        ImportStagedRow.batch_id,ImportStagedRow.source_key,ImportStagedRow.normalized_data[DISPLAY_KEY]
    ).where(tuple_(ImportStagedRow.batch_id,ImportStagedRow.source_key).in_(keys))):
        if isinstance(display,dict):
            result[(batch_id,number)]=display
    missing=keys-result.keys()
    if not missing:
        return result
    # Compatibility for existing single-DB records not yet backfilled.
    batch_ids={key[0] for key in missing}
    reader=RawPayloadReader(storage)
    by_batch={}
    for raw in db.scalars(select(ImportRawRow).where(ImportRawRow.batch_id.in_(batch_ids))
                          .order_by(ImportRawRow.batch_id,ImportRawRow.row_number)):
        by_batch.setdefault(raw.batch_id,[]).append(reader.read(raw))
    for batch_id,payloads in by_batch.items():
        for number,display in project_invoice_rows(payloads).items():
            if (batch_id,number) in missing:
                result[(batch_id,number)]=display
    return result
