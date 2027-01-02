"""Invoice-backed expense drafts. No posting or external API calls here."""
from decimal import Decimal

from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.errors import AppError
from app.modules.foundation.models import Entity, Party
from app.modules.ledger.account_codes import PAYABLE_SUPPLIER, VAT_INPUT, is_forbidden
from app.modules.ledger.models import Account, JournalEntry
from app.modules.ledger.schemas import JournalEntryCreateRequest, JournalLineIn
from app.modules.projects.models import ExhibitionInvoiceLink
from app.modules.treasury.models import Invoice, InvoiceSubledgerLink, InvoiceTaxEvent, OperatingExpense

SOURCE = "input_expense"


class DraftOptions(BaseModel):
    version: int
    account_id: int | None = None
    party_id: int | None = None
    prepare_purchase: bool = False
    confirm: bool = False
    preview: dict | None = None
    summary: str | None = Field(default=None, max_length=255)


def check(ok, reason):
    if not ok:
        raise AppError("INVOICE_DRAFT_BLOCKED", reason, status_code=409)


def amounts(inv):
    check(inv.direction == "input" and not inv.is_red and inv.currency_code == "CNY", "仅支持人民币进项蓝票")
    check(inv.tax_status != "void", "作废票不能制单")
    net, tax = inv.amount_excl_tax, inv.tax_amount
    check(net > 0 and tax >= 0 and net + tax == inv.total_amount, "请核对发票价税合计")
    check(all(v == v.quantize(Decimal("0.01")) for v in (net, tax)), "金额存在分以下尾差，请人工复核")
    check(not tax or inv.tax_status in ("verified_deductible", "non_deductible"), "请先确认发票抵扣状态")
    return (net, tax) if inv.tax_status == "verified_deductible" else (net + tax, Decimal(0))


def build(db, inv, options, receipts=None, *, batch=False):
    from .router import allocations, classifications, active_line, guard_reimbursement
    expense, vat = amounts(inv)
    entity = db.get(Entity, inv.entity_id)
    check(entity and entity.base_currency == "CNY", "仅支持人民币本位币")
    guard_reimbursement(db, inv)
    for query, message in [
        (select(Invoice.id).where(Invoice.original_invoice_id == inv.id, Invoice.is_red, Invoice.tax_status != "void"), "存在红冲，请先核对原票"),
        (select(OperatingExpense.id).where(OperatingExpense.invoice_id == inv.id), "已登记经营费用"),
        (select(InvoiceSubledgerLink.id).where(InvoiceSubledgerLink.invoice_id == inv.id), "已关联往来子账，请核对原凭证"),
        (select(InvoiceTaxEvent.id).where(InvoiceTaxEvent.invoice_id == inv.id, InvoiceTaxEvent.journal_entry_id.is_not(None)), "已有税务调整凭证，请人工核对"),
    ]:
        check(not db.scalar(query.limit(1)), message)
    parts = allocations(db, inv.id)
    def complete(rows, net, tax):
        return (rows and sum(r["net"] for r in rows) == net and sum(r["tax"] for r in rows) == tax
                and all(r["net"] > 0 and r["tax"] >= 0 and all(
                    Decimal(r[k]) == Decimal(r[k]).quantize(Decimal(".01")) for k in ("net","tax")) for r in rows))

    check(complete(parts, inv.amount_excl_tax, inv.tax_amount), "请核对归属金额和税额，需完整分配至分")
    check(batch or len(parts) == 1, "跨业务发票请使用按品目 / 合并制单")
    party = db.get(Party, inv.party_id or options.party_id) if inv.party_id or options.party_id else None
    check(party and party.is_active and "supplier" in party.party_roles and party.entity_id in (None, inv.entity_id), "请确认本主体的供应商")
    accounts = db.scalars(select(Account).where(Account.is_active)).all()
    parents = {a.parent_code for a in accounts}
    leaves = [a for a in accounts if a.code not in parents and not is_forbidden(a.code)]
    credit = [a for a in leaves if a.code == PAYABLE_SUPPLIER]
    check(len(credit) == 1, "无法唯一确定应付账款明细科目")
    taxes = [a for a in leaves if a.code == VAT_INPUT]
    check(not vat or len(taxes) == 1, "无法唯一确定进项税额科目")

    summary = (options.summary or "").strip()
    for_account = next((a for a in leaves if a.id == options.account_id), None)
    if for_account and for_account.category == "expense" and any(
            active_line(db, p["business_line_id"]).code == "coffee" for p in parts):
        from app.modules.coffee.invoice_pool import coffee_pool_view
        check(not coffee_pool_view(db, inv).get("coffee_purchase_links"),
              "发票已关联咖啡采购，请先核对原关联，避免重复记账")
    def item(acc, business, project, debit=0, payable=0):
        check(project or not acc.requires_project, "科目要求指定项目")
        return JournalLineIn(account_id=acc.id, business_line_id=business, project_id=project,
                             party_id=party.id, memo=summary or inv.invoice_no, orig_debit=debit, orig_credit=payable)

    lines, names, refs = [], [], []
    for part in parts:
        line = active_line(db, part["business_line_id"])
        names.append(line.name)
        check(line.code in ("shared","exhibition","coffee"), "请在对应业务单据核算，避免重复制单")
        claims = classifications(db, part["id"]) if line.code == "exhibition" else [part]
        check(complete(claims,part["net"],part["tax"]), "请先完成会务领取并核对分项金额及税额")
        check(batch or len(claims)==1, "多项目请使用按品目 / 合并制单")
        for claim in claims:
            project, account_id = None, options.account_id
            if line.code == "exhibition":
                link = db.scalar(select(ExhibitionInvoiceLink).where(
                    ExhibitionInvoiceLink.claim_id == claim["id"]).with_for_update())
                check(link and link.project_id and link.account_id, "请完善会务项目和领取科目")
                check(link.payer_type == "company", "请走垫付报销或项目资金流程")
                project, account_id = link.project_id, link.account_id
            cost = claim["net"] if vat else claim["net"] + claim["tax"]
            if line.code == "coffee" and not (for_account and for_account.category == "expense"):
                docs, costs = purchase_receipt(db, inv, cost, claim["net"] + claim["tax"])
                stock = {a.code:a for a in leaves if a.category == "asset"}
                check(all(code in stock for code in costs), "请核对成品和耗材库存明细科目")
                lines.extend(item(stock[code], line.id, project, value) for code,value in sorted(costs.items()))
                refs.extend(r.receipt_no for r in docs)
                if receipts is not None:
                    receipts.extend(docs)
            else:
                debit = next((a for a in leaves if a.id == account_id), None)
                check(debit and debit.category in (("expense","cost") if project else ("expense",)),
                      "请选择有效的末级费用科目")
                lines.append(item(debit, line.id, project, cost))
            if vat and claim["tax"]:
                lines.append(item(taxes[0], line.id, project, claim["tax"]))
    businesses, projects = {l.business_line_id for l in lines}, {l.project_id for l in lines}
    lines.append(item(credit[0], next(iter(businesses)) if len(businesses)==1 else None,
                      next(iter(projects)) if len(projects)==1 else None, payable=inv.total_amount))
    ref = " 入库单 " + "、".join(refs) if refs else ""
    label = "/".join(names)
    return JournalEntryCreateRequest(entity_id=inv.entity_id, entry_date=inv.issue_date,
        description=summary or f"{label} {inv.invoice_no}{ref} {party.name}"[:500], evidence_file_id=inv.evidence_file_id,
        source_type=SOURCE, source_id=str(inv.id), idempotency_key=f"{SOURCE}:{inv.id}", lines=lines)


def before_post(db, entry, lines, actor):
    if entry.source_id.startswith("batch-"):
        from .invoice_batch import post
        return post(db, entry, lines, actor)
    from .router import invoice, version
    inv = invoice(db, int(entry.source_id), lock=True)
    check(inv.journal_entry_id == entry.id, "发票关联已变化")
    first = min(lines, key=lambda x: x.line_no)
    receipts = []
    expected = build(db, inv, DraftOptions(version=version(db, inv.id), account_id=first.account_id,
                                         party_id=first.party_id), receipts)
    def signature(x):
        return x.account_id, x.business_line_id, x.project_id, x.party_id, x.orig_debit, x.orig_credit
    check(entry.entity_id == inv.entity_id and entry.entry_date == inv.issue_date and
          list(map(signature, sorted(lines, key=lambda x: x.line_no))) == list(map(signature, expected.lines)),
          "发票归属或税额已变化，请重新制单")
    payable = create_payable(db, inv, entry, expected.lines[-1], actor)
    if receipts:
        for receipt in receipts:
            receipt.subledger_item_id = payable.id
    elif first.project_id is None:
        db.add(OperatingExpense(expense_no=f"EXP-JE-{entry.id}", entity_id=inv.entity_id,
            expense_date=entry.entry_date, period_ym=entry.period_ym, account_id=first.account_id,
            business_line_id=first.business_line_id, party_id=first.party_id, invoice_id=inv.id,
            currency_code="CNY", amount=first.orig_debit, allocated_amount=0, allocation_status="unallocated",
            description=entry.description, journal_entry_id=entry.id, created_by=entry.created_by))


def coffee_entries(db, inv):
    from app.modules.coffee.invoice_pool import coffee_pool_view
    from app.modules.coffee.models import GoodsReceipt
    sources = coffee_pool_view(db, inv)["coffee_purchase_links"]
    entries = []
    for receipt in db.scalars(select(GoodsReceipt).where(GoodsReceipt.entity_id == inv.entity_id,
            GoodsReceipt.purchase_source_id.in_([s["source_id"] for s in sources]))):
        for key in (receipt.journal_entry_id, receipt.packaging_journal_entry_id):
            journal = db.get(JournalEntry, key) if key else None
            if journal and journal.entity_id == inv.entity_id:
                entries.append(f"{journal.entry_no} · {journal.status}")
    return list(dict.fromkeys(entries))


def purchase_receipt(db, inv, cost, gross):
    from app.modules.coffee.models import CoffeePurchaseFinanceLink as Link, GoodsReceipt, GoodsReceiptLine, PurchaseSource
    from app.modules.ledger.account_codes import INVENTORY_FINISHED, INVENTORY_MATERIAL
    links = db.scalars(select(Link).where(
        Link.entity_id == inv.entity_id, Link.link_kind == "invoice",
        Link.target_id == inv.id, Link.status == "active").with_for_update()).all()
    check(links and all(l.linked_amount and l.linked_amount > 0 for l in links)
          and sum(l.linked_amount for l in links) == gross, "采购领取金额与咖啡归属不符")
    check(not db.scalar(select(JournalEntry.id).where(JournalEntry.entity_id == inv.entity_id,
          JournalEntry.source_type == "smart_purchase", JournalEntry.period_ym == inv.period_ym,
          JournalEntry.status != "reversed").limit(1)), "本月已有采购汇总凭证，请先核对，避免重复入账")
    receipts, items = [], []
    for link in sorted(links,key=lambda l:l.purchase_source_id):
        source = db.get(PurchaseSource, link.purchase_source_id, with_for_update=True)
        check(source and source.entity_id == inv.entity_id and source.currency_code == "CNY", "采购来源主体或币种不符")
        check(not source.payer_party_id, "存在指定付款人，请先核对垫付")
        check(not db.scalar(select(Link.id).where(Link.purchase_source_id == source.id,
              Link.id != link.id, Link.status != "released", Link.link_kind != "bank_tx").limit(1)),
              "采购单另有关联发票、费用或垫付，请人工核对")
        query = select(GoodsReceipt).where(GoodsReceipt.entity_id == inv.entity_id,
            GoodsReceipt.purchase_source_id == source.id, GoodsReceipt.status != "reversed")
        if link.goods_receipt_id:
            query = query.where(GoodsReceipt.id == link.goods_receipt_id)
        docs = db.scalars(query.order_by(GoodsReceipt.id).with_for_update()).all()
        check(docs and all(r.status == "posted" for r in docs), "请确认所有对应入库单均已入库")
        check(all(r.journal_entry_id == inv.journal_entry_id and not r.subledger_item_id for r in docs),
              "入库单已有凭证、应付或关联发生变化")
        check(all(r.period_ym == inv.period_ym for r in docs), "入库与开票跨期，请人工核对暂估")
        ids = {r.id for r in docs}
        rows = db.scalars(select(GoodsReceiptLine).where(GoodsReceiptLine.receipt_id.in_(ids)).with_for_update()).all()
        check({r.receipt_id for r in rows} == ids, "存在空入库单")
        subtotal = sum(r.line_cost_total for r in rows)
        check(0 < subtotal <= link.linked_amount and (gross != cost or subtotal == link.linked_amount),
              "采购单成本与发票领取金额不匹配")
        receipts.extend(docs)
        items.extend(rows)
    types = {x.inventory_type_snapshot for x in items}
    check(types and types <= {"finished","consumable"} and all(x.line_cost_total >= 0 for x in items),
          "成本异常，请核对成本明细")
    check(sum(x.line_cost_total for x in items) == cost, "入库成本与发票计入库存的金额不符，请核对税额及成本")
    costs = {INVENTORY_FINISHED if t == "finished" else INVENTORY_MATERIAL:
             sum(x.line_cost_total for x in items if x.inventory_type_snapshot == t) for t in types}
    check(all(c > 0 and c == c.quantize(Decimal(".01")) for c in costs.values()), "请核对零成本或分以下尾差")
    return receipts, costs


def create_payable(db, inv, entry, credit, actor, kind="ap", reviewed_creditor=False):
    from app.modules.ledger.models import SubledgerItem
    from app.modules.ledger.service import create_subledger_item
    from app.modules.ledger.schemas import SubledgerItemCreateRequest
    from app.modules.treasury.service import link_invoice_to_subledger
    from app.modules.treasury.schemas import InvoiceSubledgerLinkRequest
    key = f"invoice-ap:{inv.id}"
    check(not db.scalar(select(SubledgerItem.id).where(SubledgerItem.idempotency_key == key)), "此发票已有应付款，请核对")
    item = create_subledger_item(db, SubledgerItemCreateRequest(
        item_type=kind, entity_id=inv.entity_id, business_line_id=credit.business_line_id,
        party_id=credit.party_id, account_id=credit.account_id, doc_date=entry.entry_date,
        orig_amount=credit.orig_credit, memo=entry.description, source_type=SOURCE, source_id=str(inv.id),
        idempotency_key=key, auto_post_journal=False,
    ), actor, commit=False, existing_journal_id=entry.id)
    link_invoice_to_subledger(db, inv.id, InvoiceSubledgerLinkRequest(
        subledger_item_id=item.id, linked_amount=credit.orig_credit, memo=entry.entry_no,
    ), actor, commit=False, reviewed_creditor=reviewed_creditor)
    return item


def payable_view(db, inv, journal):
    from sqlalchemy import or_
    from app.modules.ledger.models import SubledgerItem
    from app.modules.treasury.models import BankTransaction as Tx
    item = db.scalar(select(SubledgerItem).join(InvoiceSubledgerLink,
        InvoiceSubledgerLink.subledger_item_id == SubledgerItem.id).where(
        InvoiceSubledgerLink.invoice_id == inv.id, SubledgerItem.entity_id == inv.entity_id,
        SubledgerItem.journal_entry_id == journal.id, SubledgerItem.item_type.in_(("ap","employee_ap"))))
    if not item:
        return None
    party = db.get(Party, item.party_id)
    remaining = item.orig_amount - item.settled_orig_amount
    pending = db.scalars(select(Tx).where(Tx.entity_id == inv.entity_id,
        Tx.claimed_subledger_item_id == item.id, Tx.claim_status == "pending_approval")).all()
    available = remaining - sum(t.amount for t in pending)
    candidates = []
    if available > 0 and item.status in ("open","partial") and party and party.name.strip():
        query = select(Tx).where(
            Tx.entity_id == inv.entity_id, Tx.currency_code == "CNY", Tx.direction == "out",
            Tx.claim_status == "unclaimed", Tx.journal_entry_id.is_(None), Tx.subledger_settlement_id.is_(None),
            Tx.tx_date >= item.doc_date, Tx.amount <= available,
            or_(Tx.business_line_id.is_(None), Tx.business_line_id == item.business_line_id),
            or_(Tx.party_id == item.party_id, (Tx.party_id.is_(None) & (Tx.counterparty_raw == party.name))),
        ).order_by((Tx.amount == available).desc(), Tx.tx_date.desc(), Tx.id.desc()).limit(30)
        candidates = [{"id": t.id, "date": t.tx_date, "name": t.counterparty_raw,
                       "amount": str(t.amount), "ref": t.source_key} for t in db.scalars(query)]
    return {"id": item.id, "number": item.item_no, "business": item.business_line_id,
            "remaining": str(remaining), "pending": len(pending), "status": item.status, "candidates": candidates}


def validate_payment(db, item, tx):
    """Check the original AP at both submission and approval, including the generic bank route."""
    from app.modules.ledger.models import JournalLine
    inv = db.scalar(select(Invoice).join(InvoiceSubledgerLink, InvoiceSubledgerLink.invoice_id == Invoice.id)
        .where(InvoiceSubledgerLink.subledger_item_id == item.id,
               Invoice.entity_id == item.entity_id, Invoice.journal_entry_id == item.journal_entry_id))
    check(inv and inv.tax_status != "void" and not inv.is_red and str(inv.id) == item.source_id,
          "原发票已失效或应付关联发生变化")
    check(not db.scalar(select(Invoice.id).where(Invoice.original_invoice_id == inv.id,
          Invoice.is_red, Invoice.tax_status != "void").limit(1)), "原发票有红冲，请先复核应付")
    journal = db.get(JournalEntry, item.journal_entry_id)
    check(journal and journal.status == "posted" and journal.entity_id == tx.entity_id,
          "原凭证未过账或主体不符")
    check(tx.direction == "out" and tx.tx_date >= item.doc_date and not tx.journal_entry_id
          and not tx.subledger_settlement_id, "请确认付款日期和流水记账状态")
    check(not db.scalar(select(JournalEntry.id).where(JournalEntry.entity_id == tx.entity_id,
          JournalEntry.source_type == "smart_bank", JournalEntry.period_ym == tx.period_ym,
          JournalEntry.status == "posted").limit(1)), "当月已有银行汇总凭证，请先核对，避免重复付款记账")
    if journal.source_id.startswith("batch-"):
        from .invoice_batch import trace
        project = next(x["project"] for x in trace(db, journal)["sources"] if x["id"] == inv.id)
    else:
        project = db.scalar(select(JournalLine.project_id).where(JournalLine.entry_id == journal.id,
                        JournalLine.account_id == item.account_id, JournalLine.orig_credit > 0))
    check(tx.project_id in (None, project) and tx.business_line_id in (None, item.business_line_id),
          "银行流水与原发票项目不一致")
    tx.project_id = project
    tx.business_line_id = item.business_line_id
