"""Sales invoice planning and append-only order links."""
from collections import defaultdict
from decimal import Decimal
import re

from sqlalchemy import func, or_, select

from app.core.errors import AppError
from app.modules.foundation.models import AuditLog
from app.modules.foundation.service import write_audit_log
from .models import SalesOrderLedger as Order, SalesOrderLedgerLine
from .order_reference import contains_order_reference
from app.modules.treasury.models import Invoice
from .service import _infer_platform


def reject(message):
    raise AppError("SALES_INVOICE_INVALID", message, status_code=422)


def number(row):
    return str(row.raw_31_json.get("网店订单号") or "").strip() or row.order_no


def _check_order_eligibility(row):
    if (row.currency_code != "CNY" or row.total_sales_amount <= 0
            or row.dispatch_status == "skipped_cancelled"
            or any(s in row.order_status for s in ("取消", "关闭", "退款成功", "已退货"))):
        return None, None, f"{row.order_no} 状态或金额不适合全额开票，请单独核对"
    amount = row.total_sales_amount
    if amount != amount.quantize(Decimal("0.01")):
        return None, None, f"{row.order_no} 金额含不足一分的小数，请核对"
    channel = str(row.raw_31_json.get("销售渠道") or "").strip()
    platforms = {v for v in (row.platform.strip(), _infer_platform("", channel),
                              _infer_platform("", row.shop_name)) if v}
    if len(platforms) != 1 or platforms.intersection({"未知", "其他", "-"}):
        return None, None, f"{row.order_no} 平台不明或不一致，请核对销售渠道"
    return platforms.pop(), channel or row.shop_name, None


def plan(rows, extra="", separate=False, duplicates=()):
    grouped = defaultdict(list)
    for row in rows:
        platform, channel, err = _check_order_eligibility(row)
        if err:
            reject(err)
        grouped[(platform, channel)].append(row)
    result = []
    for (platform, channel), orders in grouped.items():
        current = None
        for row in orders:
            no = number(row)
            label = no if no not in duplicates or no == row.order_no else f"{no}({row.order_no})"
            prefix = (extra.strip() + chr(10) if extra.strip() else "") + platform + "："
            if separate or not current or len((current["remark"] + "," + label).encode()) > 200:
                if len((prefix + label).encode()) > 200:
                    reject(f"补充备注过长，无法完整放入订单 {row.order_no}")
                current = dict(platform=platform, channel=channel, remark=prefix + label, ids=[], amount="0.00", orders=[])
                result.append(current)
            else:
                current["remark"] += "," + label
            amount = row.total_sales_amount
            if amount != amount.quantize(Decimal("0.01")):
                reject(f"{row.order_no} 金额含不足一分的小数，请核对")
            current["ids"].append(row.id)
            current["orders"].append(dict(id=row.id, erp=row.order_no, no=no, amount=f"{amount:.2f}"))
            current["amount"] = f"{Decimal(current['amount']) + amount:.2f}"
            current["used"] = len(current["remark"].encode())
    return result


_ORDER_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{4,}")
_PURE_ORDER_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{4,}$")


def _index_invoice_remarks(notes):
    """Map exact order-reference tokens to their earliest (index, invoice_no) in notes."""
    token_index: dict[str, tuple[int, str]] = {}
    for idx, (code, note) in enumerate(notes):
        if not note:
            continue
        for token in _ORDER_TOKEN_RE.findall(note):
            if token not in token_index:
                token_index[token] = (idx, code)
    return token_index


def _find_remark_hit(refs, notes, token_index):
    if not refs or not notes:
        return None
    if all(_PURE_ORDER_TOKEN_RE.match(ref) for ref in refs):
        best = None
        for ref_idx, ref in enumerate(refs):
            hit = token_index.get(ref)
            if hit is not None:
                cand = (hit[0], ref_idx, hit[1], ref)
                if best is None or cand < best:
                    best = cand
        return (best[2], best[3]) if best is not None else None
    for code, note in notes:
        for ref in refs:
            if ref in note and contains_order_reference(note, ref):
                return (code, ref)
    return None


def match_numbers(db, entity, numbers):
    cleaned = [str(n).strip() for n in (numbers or [])]
    cleaned = [n for n in cleaned if n]
    input_count = len(cleaned)
    unique_nos = list(dict.fromkeys(cleaned))
    duplicate_input_count = input_count - len(unique_nos)
    if not unique_nos or len(unique_nos) > 1000:
        reject("请粘贴 1 至 1000 个订单号")
    rows = list(db.scalars(select(Order).where(
        Order.entity_id == entity,
        or_(Order.order_no.in_(unique_nos),
            Order.raw_31_json["网店订单号"].astext.in_(unique_nos))).order_by(Order.id)))
    rows_by_no: dict[str, list[Order]] = defaultdict(list)
    for r in rows:
        rows_by_no[r.order_no].append(r)
        web_no = number(r)
        if web_no != r.order_no:
            rows_by_no[web_no].append(r)
    found_ids = [r.id for r in rows]
    link_map = links(db, entity, found_ids)
    notes = []
    if found_ids:
        notes = list(db.execute(select(Invoice.invoice_no, Invoice.remark).where(
            Invoice.entity_id == entity, Invoice.direction == "output", Invoice.is_red.is_(False),
            Invoice.tax_status != "void", Invoice.remark != "")))
    token_index = _index_invoice_remarks(notes)
    matched = []
    skipped = []
    matched_row_ids = set()
    total_amount = Decimal("0")
    for no in unique_nos:
        matches = rows_by_no.get(no, [])
        if not matches:
            skipped.append({"input_no": no, "code": "not_found",
                            "reason": f"未找到订单 {no}，请核对完整单号"})
            continue
        if len(matches) > 1:
            skipped.append({"input_no": no, "code": "ambiguous",
                            "reason": f"{no} 对应多张销售单（{', '.join(r.order_no for r in matches[:5])}），请改用 ERP 单号粘贴"})
            continue
        row = matches[0]
        if row.id in matched_row_ids:
            duplicate_input_count += 1
            continue
        link = link_map.get(row.id)
        if link and link["state"] != "failed":
            skipped.append({"input_no": no, "code": "already_billed", "order_id": row.id,
                            "erp_no": row.order_no,
                            "reason": f"{row.order_no} 已开票或正在开票，请勿重复提交"})
            continue
        refs = list(dict.fromkeys(v for v in (row.order_no.strip(), number(row).strip()) if len(v) >= 4))
        remark_hit = _find_remark_hit(refs, notes, token_index)
        if remark_hit:
            code, ref = remark_hit
            skipped.append({"input_no": no, "code": "remark_exists", "order_id": row.id,
                            "erp_no": row.order_no,
                            "reason": f"销项发票 {code} 已备注订单 {ref}，请核对，避免重复开票"})
            continue
        platform, channel, err = _check_order_eligibility(row)
        if err:
            skipped.append({"input_no": no, "code": "ineligible", "order_id": row.id,
                            "erp_no": row.order_no, "reason": err})
            continue
        matched_row_ids.add(row.id)
        total_amount += row.total_sales_amount
        matched.append({
            "input_no": no,
            "id": row.id,
            "erp_no": row.order_no,
            "web_no": number(row),
            "platform": platform,
            "channel": channel,
            "amount": f"{row.total_sales_amount:.2f}",
            "order_date": row.order_date.isoformat() if row.order_date else "",
        })
    return {
        "matched": matched,
        "skipped": skipped,
        "matched_ids": [m["id"] for m in matched],
        "matched_count": len(matched),
        "matched_amount": f"{total_amount:.2f}",
        "input_count": input_count,
        "unique_count": len(unique_nos),
        "duplicate_input_count": duplicate_input_count,
    }


def links(db, entity, ids):
    if not ids:
        return {}
    keys = [f"{entity}:{i}" for i in ids]
    logs = db.scalars(select(AuditLog).where(
        AuditLog.action == "sales_invoice_link", AuditLog.resource_id.in_(keys)
    ).order_by(AuditLog.id))
    return {log.after_snapshot["order_id"]: log.after_snapshot for log in logs}


def links_with_invoices(db, entity, ids):
    """Return invoice link status per order ID, combining batch links, synced output invoices, and live quick-issue logs."""
    result = links(db, entity, ids)
    if not ids:
        return result
    missing_ids = [
        oid for oid in dict.fromkeys(ids)
        if result.get(oid, {}).get("state") not in ("issued", "pending")
    ]
    if not missing_ids:
        return result

    rows = list(db.scalars(select(Order).where(Order.entity_id == entity, Order.id.in_(missing_ids))))
    if not rows:
        return result

    inv_rows = list(db.execute(
        select(
            Invoice.id,
            Invoice.invoice_no,
            Invoice.counterparty_name,
            Invoice.remark,
            Invoice.source_order_refs,
        ).where(
            Invoice.entity_id == entity,
            Invoice.direction == "output",
            Invoice.is_red.is_(False),
            Invoice.tax_status != "void",
        ).order_by(Invoice.id.desc())
    ))

    ref_to_inv: dict[str, tuple[int, str, str]] = {}
    notes: list[tuple[str, str]] = []
    inv_by_no: dict[str, tuple[int, str, str]] = {}
    for inv_id, inv_no, buyer, remark, source_refs in inv_rows:
        code = str(inv_no or "").strip()
        buyer_name = str(buyer or "").strip()
        if code and code not in inv_by_no:
            inv_by_no[code] = (int(inv_id), code, buyer_name)
        if isinstance(source_refs, list):
            for sref in source_refs:
                clean_ref = str(sref or "").strip()
                if len(clean_ref) >= 4 and clean_ref not in ref_to_inv:
                    ref_to_inv[clean_ref] = (int(inv_id), code, buyer_name)
        if remark and code:
            notes.append((code, str(remark)))

    token_index = _index_invoice_remarks(notes)
    still_missing: list[Order] = []
    for row in rows:
        refs = list(dict.fromkeys(v for v in (row.order_no.strip(), number(row).strip()) if len(v) >= 4))
        matched_inv = None
        for ref in refs:
            if ref in ref_to_inv:
                matched_inv = ref_to_inv[ref]
                break
        if matched_inv is None:
            hit = _find_remark_hit(refs, notes, token_index)
            if hit is not None:
                matched_inv = inv_by_no.get(hit[0])
        if matched_inv is not None:
            inv_id, inv_no, buyer_name = matched_inv
            result[row.id] = {
                "entity": entity,
                "order_id": row.id,
                "erp": row.order_no,
                "no": number(row),
                "buyer": buyer_name,
                "state": "issued",
                "code": inv_no,
                "invoice_id": str(inv_id),
                "source": "invoice_remark",
            }
        else:
            still_missing.append(row)

    if still_missing:
        issue_logs = list(db.scalars(
            select(AuditLog).where(
                AuditLog.action == "lemon_invoice_issue",
                AuditLog.resource_type == "lemon_invoice",
            ).order_by(AuditLog.id.desc()).limit(200)
        ))
        live_notes: list[tuple[str, str]] = []
        live_by_id: dict[str, dict] = {}
        for log in issue_logs:
            snap = log.after_snapshot or {}
            if int(snap.get("entity_id") or 0) != int(entity):
                continue
            if snap.get("outcome") != "submitted":
                continue
            rem = str(snap.get("remark") or "").strip()
            inv_id = str(snap.get("invoice_id") or log.resource_id or "").strip()
            if rem and inv_id and inv_id not in live_by_id:
                live_by_id[inv_id] = snap
                live_notes.append((inv_id, rem))
        if live_notes:
            live_index = _index_invoice_remarks(live_notes)
            for row in still_missing:
                refs = list(dict.fromkeys(v for v in (row.order_no.strip(), number(row).strip()) if len(v) >= 4))
                hit = _find_remark_hit(refs, live_notes, live_index)
                if hit is not None:
                    snap = live_by_id[hit[0]]
                    result[row.id] = {
                        "entity": entity,
                        "order_id": row.id,
                        "erp": row.order_no,
                        "no": number(row),
                        "buyer": str(snap.get("buyer") or ""),
                        "state": "pending",
                        "code": "",
                        "invoice_id": hit[0],
                        "source": "lemon_issue_log",
                    }
    return result


def resolve(db, entity, ids, numbers=(), lock=False, retry=""):
    stmt = select(Order).where(Order.entity_id == entity, or_(
        Order.id.in_(ids), Order.order_no.in_(numbers),
        Order.raw_31_json["网店订单号"].astext.in_(numbers))).order_by(Order.id)
    rows = list(db.scalars(stmt.with_for_update() if lock else stmt))
    found = {r.id: r for r in rows}
    if set(ids) - found.keys():
        reject("销售单已变更或主体不匹配，请刷新")
    chosen = dict.fromkeys(ids)
    for no in dict.fromkeys(numbers):
        matches = [r for r in rows if r.order_no == no or number(r) == no]
        if not matches:
            reject(f"未找到订单 {no}，请核对完整单号")
        if len(matches) > 1:
            reject(f"{no} 对应多张销售单，请用 ERP 单号或手动勾选")
        chosen[matches[0].id] = None
    if not chosen or len(chosen) > 1000:
        reject("请选取 1 至 1000 张销售单")
    for i, link in links(db, entity, chosen).items():
        if link["state"] != "failed" and not (retry and link["attempt"] == retry and link["state"] == "pending"):
            reject(f"{found[i].order_no} 已开票或正在开票，请勿重复提交")
    selected = [found[i] for i in chosen]
    refs = {v for row in selected for v in (row.order_no, number(row)) if len(v) >= 4}
    notes = db.execute(select(Invoice.invoice_no, Invoice.remark).where(
        Invoice.entity_id == entity, Invoice.direction == "output", Invoice.is_red.is_(False),
        Invoice.tax_status != "void", Invoice.remark != ""))
    for code, note in notes:
        for ref in refs:
            if ref in note and contains_order_reference(note, ref):
                reject(f"销项发票 {code} 已备注订单 {ref}，请核对，避免重复开票")
    return selected


def preview(db, entity, rows, extra="", separate=False):
    web = Order.raw_31_json["网店订单号"].astext
    duplicates = set(db.scalars(select(web).where(Order.entity_id == entity,
                         web.in_([number(r) for r in rows])).group_by(web).having(func.count() > 1)))
    parts = plan(rows, extra, separate, duplicates)
    by_order = defaultdict(list)
    for line in db.scalars(select(SalesOrderLedgerLine).where(
            SalesOrderLedgerLine.sales_order_id.in_([r.id for r in rows])).order_by(SalesOrderLedgerLine.id)):
        by_order[line.sales_order_id].append(line)
    for part in parts:
        items = defaultdict(Decimal)
        for i in part["ids"]:
            for line in by_order[i]:
                items[(line.sku_code, line.goods_name)] += line.line_amount
        part["items"] = [dict(sku=sku, name=name, amount=str(value)) for (sku, name), value in items.items()]
    return parts


def reserve(db, entity, user, req, invoice, attempt):
    ids = req.get("sales_order_ids") or []
    if not ids:
        return
    rows = resolve(db, entity, ids, lock=True, retry=attempt)
    parts = preview(db, entity, rows, req.get("sales_note", ""))
    if (len(parts) != 1 or parts[0]["channel"] != req.get("sales_channel") or parts[0]["remark"] != req["remark"]
            or Decimal(parts[0]["amount"]) != Decimal(str(invoice["totalAmountWithTax"]))):
        reject("订单金额或备注与拆票预览不一致，请重新生成")
    for row in rows:
        record(db, user, dict(entity=entity, order_id=row.id, erp=row.order_no, no=number(row),
                              amount=str(row.total_sales_amount), buyer=invoice["buyer"]["name"],
                              state="pending", attempt=attempt))


def record(db, user, data):
    write_audit_log(db, actor_user_id=user.id, actor_username=user.username,
                    action="sales_invoice_link", resource_type="sales_order_invoice",
                    resource_id=f"{data['entity']}:{data['order_id']}", after_snapshot=data,
                    ip_address=user.ip_address, flush=False)


def record_quick(db, user, entity, order_id, invoice, attempt, state, invoice_id=""):
    """Link a single sales order opened via 快速开票 without imposing batch remark formatting."""
    if not order_id:
        return
    row = db.scalar(select(Order).where(Order.entity_id == entity, Order.id == int(order_id)))
    if not row:
        return
    record(db, user, dict(
        entity=entity,
        order_id=row.id,
        erp=row.order_no,
        no=number(row),
        amount=str(row.total_sales_amount),
        buyer=(invoice.get("buyer") or {}).get("name", ""),
        state=state,
        attempt=attempt,
        invoice_id=invoice_id,
        code="",
    ))


def update(db, user, entity, ids, attempt, state, invoice_id="", code=""):
    if not ids:
        return
    list(db.scalars(select(Order.id).where(Order.entity_id == entity, Order.id.in_(ids))
         .order_by(Order.id).with_for_update()))
    for data in links(db, entity, ids).values():
        if data["attempt"] == attempt and data["state"] == "pending":
            record(db, user, dict(data, state=state, invoice_id=invoice_id, code=code))


def finish(db, user, entity, result):
    if not result["ok"] or result["shouldContinuePolling"] or result["invoiceState"] not in (20, 30):
        return
    log = db.scalar(select(AuditLog).where(
        AuditLog.action == "lemon_invoice_issue", AuditLog.resource_id == result["invoiceId"]
    ).order_by(AuditLog.id.desc()))
    snap = log.after_snapshot if log else {}
    target_ids = list(snap.get("sales_order_ids") or [])
    if not target_ids and snap.get("quick_sales_order_id"):
        target_ids = [int(snap["quick_sales_order_id"])]
    if snap and snap.get("entity_id") == entity and target_ids:
        update(db, user, entity, target_ids, snap["sales_attempt"],
               "issued" if result["invoiceState"] == 30 else "failed",
               result["invoiceId"], result.get("digitalInvoiceCode", ""))
        db.commit()
