"""Dedicated tax invoice import using V2's immutable evidence + batch + invoice tables."""
from __future__ import annotations
from collections import Counter, defaultdict
from datetime import datetime,timezone
from decimal import Decimal
from hashlib import sha256
from uuid import uuid4
from sqlalchemy import select, func
from app.core.errors import AppError
from app.modules.foundation.models import Entity
from app.modules.foundation.service import write_audit_log
from app.modules.evidence import service as evidence
from app.modules.evidence.raw_payloads import RawPayloadReader, prepare_payloads
from app.modules.evidence.original_view import summarize_raw
from app.modules.evidence.invoice_projection import DISPLAY_KEY, project_invoice_rows
from app.modules.evidence.models import EvidenceFile, EvidenceLink, ImportBatch, ImportRawRow, ImportStagedRow
from app.modules.treasury import service
from app.modules.treasury.models import Invoice, InvoiceLine
from app.modules.treasury.schemas import InvoiceCreateRequest
from app.modules.treasury.invoice_workbook import parse_workbook,MAX_BYTES

def fail(message,code="INVOICE_IMPORT_BLOCKED"):
    raise AppError(code,message,status_code=409)

def entity_for(db, entity_id, lock=False):
    stmt=select(Entity).where(Entity.id==entity_id)
    if lock: stmt=stmt.with_for_update()
    entity=db.execute(stmt).scalar_one_or_none()
    if not entity or not entity.is_active: fail("经营主体不存在或停用")
    if entity.base_currency!="CNY": fail("当前双表发票导入仅支持人民币本位币主体")
    return entity

def parse(data,direction,entity):
    try: return parse_workbook(data,direction,entity.name,entity.tax_id)
    except Exception as exc: return {"invoices":[],"errors":[f"文件解析失败：{exc}"],"raw_rows":[]}

def classify(db,entity_id,direction,parsed):
    # Existing number/code/amount/date/details all have to agree for an automatic duplicate.
    errors=list(parsed["errors"])
    records = []
    numbers = {item["invoice_no"] for item in parsed["invoices"]}
    existing = {inv.invoice_no: inv for inv in db.scalars(select(Invoice).where(
        Invoice.entity_id == entity_id, Invoice.direction == direction, Invoice.invoice_no.in_(numbers)
    ))} if numbers else {}
    lines_by_invoice = defaultdict(list)
    if existing:
        for line in db.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id.in_([inv.id for inv in existing.values()]))):
            lines_by_invoice[line.invoice_id].append(line)
    for item in parsed["invoices"]:
        old = existing.get(item["invoice_no"])
        state = "new"
        if old:
            old_lines = lines_by_invoice[old.id]
            # Match the complete set of lines, keeping multiplicity even when exports reorder them.
            comparable = Counter(
                (l.item_name, l.tax_rate, l.amount_excl_tax, l.tax_amount, l.spec, l.unit, l.quantity, l.unit_price)
                for l in old_lines
            )
            incoming = Counter(
                (l["item_name"], Decimal(l["tax_rate"]), Decimal(l["amount_excl_tax"]), Decimal(l["tax_amount"]),
                 l.get("spec"), l.get("unit"), Decimal(l["quantity"]) if l.get("quantity") is not None else None,
                 Decimal(l["unit_price"]) if l.get("unit_price") is not None else None)
                for l in item["lines"]
            )
            if (old.invoice_code==item["invoice_code"] and old.issue_date.isoformat()==item["issue_date"]
                and old.counterparty_name==item["counterparty_name"] and old.amount_excl_tax==Decimal(item["net"])
                and old.tax_amount==Decimal(item["tax"]) and old.total_amount==Decimal(item["gross"])
                and old.is_red==item["is_red"] and old.original_invoice_no==item["original_invoice_no"]
                and comparable==incoming):
                incoming_void = bool(item.get("is_void"))
                local_void = old.tax_status == "void"
                if incoming_void and not local_void:
                    state = "conflict"
                    errors.append(f"发票 {item['invoice_no']} 在最新导出中已作废，与现有台账状态({old.tax_status})不一致，禁止静默覆盖，请人工核验后处理")
                elif not incoming_void and local_void:
                    state = "conflict"
                    errors.append(f"发票 {item['invoice_no']} 本地已标记作废，与导出正常状态不一致，禁止自动恢复")
                else:
                    state="duplicate"
            else:
                state="conflict"; errors.append(f"发票 {item['invoice_no']} 与现有台账不同，禁止覆盖")
        records.append({**item,"status":state})
    return records,errors

def response(batch,ef,records,errors):
    return {"batch_id":batch.id,"filename":ef.original_filename,"direction":(batch.summary_json or {}).get("direction"),
            "entity_id":batch.entity_id,"status":batch.status,"invoices":records,"errors":errors,
            "new_count":sum(r["status"]=="new" for r in records),
            "duplicate_count":sum(r["status"]=="duplicate" for r in records)}

def preview_upload(db,storage,data,filename,content_type,entity_id,direction,actor):
    if not filename.lower().endswith(".xlsx") or not data or len(data)>MAX_BYTES: fail("仅支持不超过30MB的双表Excel")
    entity=entity_for(db,entity_id)
    category="import_invoice_"+direction
    prior=db.execute(select(EvidenceFile).where(EvidenceFile.sha256==sha256(data).hexdigest())).scalar_one_or_none()
    if prior and (prior.entity_id not in (None,entity_id) or evidence.infer_batch_type(prior.file_category,"")!=f"invoice_{direction}"):
        fail("相同原件已归档至不同或未确认主体/方向，请人工核对原件")
    if prior:
        existing = db.scalar(select(ImportBatch).where(
            ImportBatch.evidence_file_id == prior.id,
            ImportBatch.entity_id == entity_id,
            ImportBatch.batch_type == f"invoice_register_{direction}",
            ImportBatch.status != "rejected",
        ).order_by(ImportBatch.id.desc()).limit(1))
        if existing:
            # Reuse the recorded batch without rewriting R2 or parsing the workbook.
            result=read_preview(db, existing.id)
            if existing.status in ("posted","dedup_archived"):
                records,errors=classify(db,entity_id,direction,{"invoices":result["invoices"],"errors":result["errors"]})
                result.update(response(existing,prior,records,errors))
                if not errors and all(r["status"]=="duplicate" for r in records):
                    result["status"]="dedup_archived"
            return result
    # Existing originals may predate period metadata. Preserve their immutable
    # archive location; new originals use the actual invoice dates for indexing.
    from app.modules.evidence.periods import inspect_upload
    metadata = None if prior else inspect_upload(data, filename, category)
    ef,_=evidence.archive_evidence_file(db,storage,data=data,filename=filename,content_type=content_type,
                    file_category=category,entity_id=entity_id,actor=actor,period_metadata=metadata)
    if ef.entity_id not in (None,entity_id) or evidence.infer_batch_type(ef.file_category,"")!=f"invoice_{direction}":
        fail("归档主体或方向冲突")
    return _preview_file(db, storage, ef, data, entity, direction, actor)


def preview_archived(db, storage, file_id, actor):
    # Process the existing immutable object without invoking the upload or archive writer.
    from app.modules.evidence.periods import detect_category
    ef = db.get(EvidenceFile, file_id)
    if not ef or ef.file_category.removeprefix("import_") not in ("invoice_input", "invoice_output"):
        fail("请选择已归档的取得或开具发票")
    if not ef.original_filename.lower().endswith(".xlsx") or ef.byte_size > MAX_BYTES:
        fail("仅支持不超过30MB的税务双表 Excel")
    direction = ef.file_category.split("_")[-1]
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"invoice-preview:{file_id}", 0))))
    existing = db.scalar(select(ImportBatch).where(
        ImportBatch.evidence_file_id == file_id,
        ImportBatch.batch_type == f"invoice_register_{direction}",
        ImportBatch.status != "rejected",
    ).order_by(ImportBatch.id.desc()).limit(1))
    if existing:
        return read_preview(db, existing.id)
    _, data = evidence.download_evidence_bytes(db, storage, file_id)
    entity_id = ef.entity_id
    if entity_id is None:
        entities = db.scalars(select(Entity).where(Entity.is_active.is_(True))).all()
        category, entity_id = detect_category(data, ef.original_filename, entities)
        if category != f"invoice_{direction}" or entity_id is None:
            fail("原件主体或发票方向无法核实")
    return _preview_file(db, storage, ef, data, entity_for(db, entity_id), direction, actor)


def _preview_file(db, storage, ef, data, entity, direction, actor):
    entity_id = entity.id
    parsed=parse(data,direction,entity)
    if ef.entity_id is None and parsed["errors"]:
        fail("历史无主体原件必须全部通过本方名称与金额核验后才能建立专用批次")
    records,errors=classify(db,entity_id,direction,parsed)
    if not records:
        fail("文件中未解析到可登记的发票，请先修正错误后重新上传")
    duplicates = sum(r["status"] == "duplicate" for r in records)
    status = "uploaded" if errors else "dedup_archived" if duplicates == len(records) else "validated"
    batch=ImportBatch(batch_code=f"INV-{uuid4().hex[:24]}",entity_id=entity_id,batch_type=f"invoice_register_{direction}",
        evidence_file_id=ef.id,status=status,total_rows=len(records),
        valid_rows=sum(r["status"]!="conflict" for r in records),error_rows=len(errors),
        summary_json={"direction":direction,"invoice_register_v1":True,
                      "duplicates":duplicates,"errors":errors,"original_summary":summarize_raw(parsed["raw_rows"],f"invoice_register_{direction}")},created_by=actor.id)
    db.add(batch);db.flush()
    db.add(EvidenceLink(evidence_file_id=ef.id,target_type="import_batch",target_id=str(batch.id),relation_role="source_file",created_by=actor.id))
    raw_index={}
    prepared=prepare_payloads(batch.id,parsed["raw_rows"],storage,batch_code=batch.batch_code,file_sha256=ef.sha256)
    raw_objects=[]
    for idx,(raw,(inline,ref)) in enumerate(zip(parsed["raw_rows"],prepared),1):
        row=ImportRawRow(batch_id=batch.id,row_number=idx,raw_data=inline,raw_archive_ref=ref)
        raw_objects.append(row)
    db.add_all(raw_objects)
    db.flush()
    for idx,(raw,row) in enumerate(zip(parsed["raw_rows"],raw_objects),1):
        if raw["sheet"]=="发票基础信息": raw_index[raw["source_row"]]=(row.id,idx)
    displays=project_invoice_rows(parsed["raw_rows"])
    for r in records:
        if r["row"] not in raw_index:
            fail(f"发票 {r['invoice_no']} 缺少对应的原始行，无法建立预览批次")
        raw_id,idx=raw_index[r["row"]]
        # JSONB must preserve exact quantities and unit prices for later comparisons.
        lines = [{k: str(v) if isinstance(v, Decimal) else v for k,v in line.items()} for line in r["lines"]]
        db.add(ImportStagedRow(batch_id=batch.id,raw_row_id=raw_id,row_number=idx,source_system="invoice_register",
             source_key=r["invoice_no"],normalized_data={**r,"lines":lines,DISPLAY_KEY:displays.get(r["invoice_no"],{})},validation_status="error" if r["status"]=="conflict" else "valid",validation_messages=[]))
    write_audit_log(db,actor_user_id=actor.id,actor_username=actor.username,action="invoice.import_preview",
        resource_type="import_batch",resource_id=batch.id,after_snapshot={"direction":direction,"total":len(records),"errors":len(errors)},ip_address=actor.ip_address)
    db.commit()
    return response(batch,ef,records,errors)

def load_batch(db,batch_id,lock=False):
    stmt=select(ImportBatch).where(ImportBatch.id==batch_id)
    if lock: stmt=stmt.with_for_update()
    batch=db.execute(stmt).scalar_one_or_none()
    if not batch or batch.batch_type not in ("invoice_register_input","invoice_register_output"): fail("非发票专用批次")
    return batch

def confirm(db,storage,batch_id,actor,*,commit=True):
    batch=load_batch(db,batch_id,True)
    if batch.status in ("posted", "dedup_archived"): return {"batch_id":batch.id,"created":0,"duplicates":batch.total_rows,"already_confirmed":True}
    if batch.status!="validated": fail("原件存在异常，不能确认导入")
    entity=entity_for(db,batch.entity_id,True)
    direction=(batch.summary_json or {}).get("direction")
    if direction not in ("input","output"): fail("批次方向信息缺失，无法确认")
    ef,data=evidence.download_evidence_bytes(db,storage,batch.evidence_file_id)
    if ef.entity_id not in (None,entity.id) or evidence.infer_batch_type(ef.file_category,"")!=f"invoice_{direction}": fail("原件主体或方向已冲突")
    parsed=parse(data,direction,entity)
    reader=RawPayloadReader(storage)
    raw_rows=list(db.scalars(select(ImportRawRow).where(ImportRawRow.batch_id==batch.id).order_by(ImportRawRow.row_number)))
    if list(reader.iter_rows(raw_rows))!=parsed["raw_rows"]: fail("原始行与完整原件不一致，禁止确认")
    records,errors=classify(db,entity.id,direction,parsed)
    if errors: fail("；".join(errors[:10]))
    currencies=service._get_currency_map(db)
    import_context=(entity,currencies.get(entity.base_currency,2),currencies)
    new_inputs = []
    created=0; duplicates=0
    # Blue first; a red invoice with explicit reference must resolve without over-reversal.
    for r in sorted(records,key=lambda r:r["is_red"]):
        if r["status"]=="duplicate":
            duplicates+=1;continue
        original_id=None
        if r["is_red"] and r["original_invoice_no"]:
            blue=db.execute(select(Invoice).where(Invoice.entity_id==entity.id,Invoice.direction==direction,
                Invoice.invoice_no==r["original_invoice_no"],Invoice.is_red.is_(False)).with_for_update()).scalar_one_or_none()
            if blue is None: fail(f"红票 {r['invoice_no']} 对应蓝票尚未登记，请先导入蓝票")
            original_id=blue.id
        payload=InvoiceCreateRequest(entity_id=entity.id,invoice_no=r["invoice_no"],invoice_code=r["invoice_code"],
            invoice_type=r["invoice_type"],is_red=r["is_red"],original_invoice_id=original_id,issue_date=r["issue_date"],
            counterparty_name=r["counterparty_name"],currency_code="CNY",exchange_rate="1",remark=r["remark"],
            evidence_file_id=ef.id,lines=r["lines"])
        inv=service.create_invoice(db,direction=direction,payload=payload,actor=actor,commit=False,import_context=import_context)
        if r.get("is_void"):
            inv.tax_status="void"
        inv.import_batch_id=batch.id;inv.source_system="invoice_register"
        if direction == "input":
            new_inputs.append(inv)
        created+=1
    if new_inputs:
        from app.modules.business_bridge.router import apply_supplier_rules
        apply_supplier_rules(db, new_inputs, actor)
    # Confirmation can encounter invoices posted after this batch was previewed.
    outcomes = {r["invoice_no"]: r["status"] for r in records}
    for staged in db.scalars(select(ImportStagedRow).where(ImportStagedRow.batch_id == batch.id)):
        if staged.source_key in outcomes:
            staged.normalized_data = {**staged.normalized_data, "status": outcomes[staged.source_key]}
    timestamp=datetime.now(timezone.utc)
    batch.status = "posted" if created else "dedup_archived"
    batch.confirmed_by = actor.id
    batch.confirmed_at = timestamp
    if created:
        batch.posted_by = actor.id
        batch.posted_at = timestamp
    batch.summary_json={**batch.summary_json,"created":created,"duplicates":duplicates,"outcome_note":"发票台账登记，不产生会计凭证"}
    write_audit_log(db,actor_user_id=actor.id,actor_username=actor.username,action="invoice.import_confirm",
        resource_type="import_batch",resource_id=batch.id,after_snapshot={"created":created,"duplicates":duplicates},ip_address=actor.ip_address)
    if commit:
        db.commit()
    else:
        db.flush()
    return {"batch_id":batch.id,"created":created,"duplicates":duplicates,"already_confirmed":False}

def list_batches(db,direction):
    rows=db.execute(select(ImportBatch,EvidenceFile).join(EvidenceFile,EvidenceFile.id==ImportBatch.evidence_file_id)
        .where(ImportBatch.batch_type==f"invoice_register_{direction}").order_by(ImportBatch.id.desc()).limit(100)).all()
    return [{"batch_id":b.id,"filename":ef.original_filename,"entity_id":b.entity_id,"status":b.status,
             "total":b.total_rows,"error_count":b.error_rows} for b,ef in rows]

def read_preview(db,batch_id):
    b=load_batch(db,batch_id)
    ef=db.get(EvidenceFile,b.evidence_file_id)
    records=db.execute(select(ImportStagedRow).where(ImportStagedRow.batch_id==b.id).order_by(ImportStagedRow.row_number)).scalars().all()
    items = [r.normalized_data for r in records]
    errors = b.summary_json.get("errors", [])
    if b.status == "validated":
        items, errors = classify(db, b.entity_id, b.summary_json["direction"], {"invoices": items, "errors": errors})
    return response(b, ef, items, errors)
