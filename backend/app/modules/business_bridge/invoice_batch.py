"""One immutable source breakdown per combined input journal, reviewed before posting."""
from decimal import Decimal
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.errors import AppError
from app.modules.foundation.models import AuditLog, Party
from app.modules.foundation.service import write_audit_log
from app.modules.ledger.account_codes import BANK, CASH, OTHER_PAYABLE, is_forbidden
from app.modules.ledger.models import Account, JournalEntry
from app.modules.ledger.service import create_journal_entry
from app.modules.treasury.models import BankAccount, BankTransaction, InvoiceLine, OperatingExpense
from .invoice_drafts import DraftOptions, build, check, create_payable


class Share(BaseModel):
    project: int
    net: str = Field(pattern=r"^[0-9]{1,16}([.][0-9]{1,2})?$")
    tax: str = Field(pattern=r"^[0-9]{1,16}([.][0-9]{1,2})?$")


class Choice(BaseModel):
    shares: list[Share] = Field(default_factory=list, max_length=30)
    id: int
    version: int
    party_id: int | None = None
    account_id: int | None = None
    detail: dict[int, int] = Field(default_factory=dict)
    mode: Literal["supplier", "employee", "cash", "bank", "other"] = "supplier"
    creditor: int | None = None
    tx_id: int | None = None


class Batch(BaseModel):
    rows: list[Choice] = Field(min_length=1, max_length=50)
    preview: dict | None = None


def trace(db, entry):
    record = db.scalar(select(AuditLog.after_snapshot).where(AuditLog.action == "journal.input_batch",
        AuditLog.resource_type == "journal_entry", AuditLog.resource_id == str(entry.id)).order_by(AuditLog.id.desc()))
    check(record and record["key"] == entry.source_id, "原票明细缺失，请核查")
    return record


def details(db, inv):
    return [{"line": x.line_no, "name": x.item_name, "spec": x.spec, "quantity": str(x.quantity or ""),
             "net": format(x.amount_excl_tax, ".4f"), "tax": format(x.tax_amount, ".4f"),
             "total": format(x.total_amount, ".4f")} for x in db.scalars(
                 select(InvoiceLine).where(InvoiceLine.invoice_id == inv.id).order_by(InvoiceLine.line_no))]


def project_options(db, inv, user, selected=None):
    from app.modules.projects.models import ExhibitionProject
    from app.modules.projects.router import ensure_edit
    from .router import allocations, active_line
    part = next((a for a in allocations(db,inv.id)
                 if active_line(db,a["business_line_id"]).code == "exhibition"), None)
    if not part:
        return []
    query = select(ExhibitionProject).where(ExhibitionProject.entity_id == inv.entity_id,
        ExhibitionProject.business_line_id == part["business_line_id"],
        ExhibitionProject.status.notin_(["archived","settled","cancelled"])).order_by(ExhibitionProject.id)
    if selected:
        query = query.where(ExhibitionProject.id.in_(selected)).with_for_update()
    options = []
    for project in db.scalars(query):
        try:
            if user:
                ensure_edit(db,user,project,"invoice")
        except AppError as error:
            if error.status_code != 403:
                raise
            continue
        options.append({"value":project.id,"label":f"{project.project_no} {project.name}"})
    return options


def split_projects(db, inv, doc, shares, actor):
    from app.modules.ledger.account_codes import VAT_INPUT
    from .router import allocations, active_line, classifications
    ids = {s.project for s in shares}
    check(2 <= len(ids) == len(shares), "请选择至少两个不同的会务项目")
    check(len(project_options(db,inv,actor,ids)) == len(ids), "项目已关闭、无权限或主体不符")
    part = next(a for a in allocations(db,inv.id) if active_line(db,a["business_line_id"]).code=="exhibition")
    check(len(classifications(db,part["id"])) == 1, "请保留唯一的原票领取记录")
    check(sum(Decimal(s.net) for s in shares)==part["net"] and sum(Decimal(s.tax) for s in shares)==part["tax"]
          and all(Decimal(s.net)>0 for s in shares), "项目未税金额和税额须分别与会务归属一致")
    result = []
    for line in doc.lines[:-1]:
        if line.business_line_id != part["business_line_id"]:
            result.append(line)
            continue
        check(line.project_id in ids, "拆分须包含原领取项目")
        acc = db.get(Account, line.account_id) if line.account_id else None
        is_tax = bool(acc and acc.code == VAT_INPUT)
        for share in shares:
            value = Decimal(share.tax) if is_tax else Decimal(share.net)
            if not is_tax and inv.tax_status != "verified_deductible":
                value += Decimal(share.tax)
            if value:
                result.append(line.model_copy(update={"project_id":share.project,"orig_debit":value}))
    credit = doc.lines[-1]
    credit.project_id = None
    doc.lines = result + [credit]


def prepare(db, rows, entry=None, actor=None):
    from .router import invoice, guard, version, active_line
    check(len({x.id for x in rows}) == len(rows), "同一发票不能重复选择")
    from .router import lock_invoice_families
    lock_invoice_families(db, sorted(r.id for r in rows))
    accounts = db.scalars(select(Account).where(Account.is_active)).all()
    parents = {a.parent_code for a in accounts}
    leaves = {a.id:a for a in accounts if a.code not in parents and not is_forbidden(a.code)}
    grouped, sources, bindings, receipts = {}, [], [], []
    payload = None
    for row in sorted(rows, key=lambda r:r.id):
        inv = invoice(db, row.id, lock=True)
        if entry:
            check(inv.journal_entry_id == entry.id and version(db, inv.id) == row.version, "关联发票已变化")
        else:
            guard(db, inv, row.version)
        if payload:
            check(inv.entity_id == payload.entity_id and inv.issue_date.strftime("%Y-%m") ==
                  payload.entry_date.strftime("%Y-%m"), "仅可合并同主体同月发票")
        docs = []
        doc = build(db, inv, DraftOptions(version=row.version, account_id=row.account_id or
                    next(iter(row.detail.values()), None), party_id=row.party_id), docs, batch=True)
        if row.shares:
            split_projects(db, inv, doc, row.shares, actor)
        payload = payload or doc.model_copy(deep=True)
        payload.entry_date = max(payload.entry_date, inv.issue_date)
        debit, credit = doc.lines[0], doc.lines[-1]
        shared_ids = {l.business_line_id for l in doc.lines[:-1]
                      if active_line(db, l.business_line_id).code == "shared"}
        shared = shared_ids and all(l.business_line_id in shared_ids for l in doc.lines[:-1])
        payment_project, payment_business = credit.project_id, credit.business_line_id
        items = details(db, inv)
        expenses = [l for l in doc.lines[:-1] if l.business_line_id in shared_ids
                    and l.account_id == row.account_id]
        if items:
            check(sum(Decimal(i["total"]) for i in items) == inv.total_amount and
                  sum(Decimal(i["tax"]) for i in items) == inv.tax_amount and
                  all(Decimal(i["net"])+Decimal(i["tax"]) == Decimal(i["total"]) for i in items),
                  "品目明细与票面不符，请核对")
        if row.detail:
            check(shared and {i["line"] for i in items} == set(row.detail), "公共费用须逐行确认全部品目")
            check(sum(Decimal(i["net"]) for i in items) == inv.amount_excl_tax and
                  sum(Decimal(i["tax"]) for i in items) == inv.tax_amount, "明细金额与票面不符")
            expenses = []
            for i in items:
                acc = leaves.get(row.detail[i["line"]])
                check(acc and acc.category == "expense" and not acc.requires_project, "请选择末级费用科目")
                value = Decimal(i["net"] if inv.tax_status == "verified_deductible" else i["total"])
                check(Decimal(i["net"])+Decimal(i["tax"]) == Decimal(i["total"]) and value > 0
                      and value == value.quantize(Decimal(".01")), "请人工核对折扣行或尾差")
                expenses.append(debit.model_copy(update={"account_id":acc.id,"orig_debit":value}))
            doc.lines = expenses + doc.lines[1:]
        tx = None
        payable = credit
        if row.mode == "cash":
            cash = [a for a in leaves.values() if a.code == CASH and a.category == "asset"]
            check(len(cash) == 1, "请核对库存现金科目")
            credit.account_id, payable = cash[0].id, None
        elif row.mode in ("employee","other"):
            party = db.get(Party, row.creditor) if row.creditor else None
            check(party and party.is_active and party.entity_id in (None, inv.entity_id) and
                  (("employee" in party.party_roles) == (row.mode == "employee")), "请核对垫付人或往来单位")
            matches = [a for a in leaves.values() if a.code.startswith(OTHER_PAYABLE) and
                       a.category == "liability" and a.code != OTHER_PAYABLE and
                       a.name.split("-")[-1].strip() == party.name.strip()]
            check(len(matches) == 1, "请先建立与垫付方同名的其他应付款明细科目")
            credit.account_id, credit.party_id = matches[0].id, party.id
        elif row.mode == "bank":
            tx = db.get(BankTransaction, row.tx_id, with_for_update=True) if row.tx_id else None
            credit_party = db.get(Party, credit.party_id) if credit.party_id else None
            check(tx and tx.entity_id == inv.entity_id and tx.period_ym == inv.period_ym and
                  tx.direction == "out" and tx.currency_code == "CNY" and tx.tx_date >= inv.issue_date and
                  tx.project_id in (None, payment_project) and tx.business_line_id in (None, payment_business)
                  and not tx.claimed_subledger_item_id and not tx.subledger_settlement_id and
                  tx.claim_status == ("pending_approval" if entry else "unclaimed") and
                  tx.journal_entry_id == (entry.id if entry else None) and 0 < tx.amount <= inv.total_amount and
                  (tx.party_id == credit.party_id or (not tx.party_id and credit_party is not None and
                   tx.counterparty_raw == credit_party.name)), "付款流水与原票不匹配")
            check(tx.id not in [t.id for t in receipts], "同一笔流水不能重复使用")
            receipts.append(tx)
            check(not db.scalar(select(JournalEntry.id).where(JournalEntry.entity_id == inv.entity_id,
                  JournalEntry.period_ym == inv.period_ym, JournalEntry.source_type == "smart_bank",
                  JournalEntry.status != "reversed").limit(1)), "当月已有银行汇总凭证")
            bank = db.get(BankAccount, tx.bank_account_id)
            check(bank and bank.is_active and bank.entity_id == inv.entity_id and bank.currency_code == "CNY" and
                  bank.gl_account_id in leaves and leaves[bank.gl_account_id].code.startswith(BANK), "银行科目不匹配")
            payload.entry_date = max(payload.entry_date, tx.tx_date)
            credit.orig_credit -= tx.amount
            if not credit.orig_credit:
                doc.lines.pop()
                payable = None
            doc.lines.append(credit.model_copy(update={"account_id":bank.gl_account_id,"orig_credit":tx.amount}))
        check(sum(l.orig_debit for l in doc.lines) == inv.total_amount ==
              sum(l.orig_credit for l in doc.lines), "分录与原票金额不一致")
        for l in doc.lines:
            check(l.business_line_id or not leaves[l.account_id].requires_business_line, "该科目要求指定业务线")
            check(l.project_id or not leaves[l.account_id].requires_project, "该科目要求指定项目")
            k = (l.account_id,l.business_line_id,l.project_id,l.party_id,bool(l.orig_credit))
            if k in grouped:
                grouped[k].orig_debit += l.orig_debit
                grouped[k].orig_credit += l.orig_credit
                grouped[k].memo = "合并进项 · 详见原票明细"
            else:
                grouped[k] = l.model_copy()
        sources.append(dict(id=inv.id, number=inv.invoice_no, project=payment_project, items=items,
            date=str(inv.issue_date), tax=inv.tax_status, description=doc.description, mode=row.mode,
            evidence=inv.evidence_file_id, bank=tx.source_key if tx else None, bank_file=tx.evidence_file_id if tx else None,
            receipts=[r.id for r in docs], lines=[l.model_dump(mode="json") for l in doc.lines]))
        bindings.append((inv, docs, tx, payable, expenses, row.mode))
    payload.lines = sorted(grouped.values(), key=lambda x:bool(x.orig_credit))
    payload.description = f"进项制单 {len(rows)} 张 · " + "、".join(s["number"] for s in sources)[:430]
    payload.source_id = payload.idempotency_key = None
    preview = dict(journal=payload.model_dump(mode="json"), sources=sources,
                   rows=[r.model_dump(mode="json") for r in rows])
    return payload, preview, bindings


def draft(db, request, actor):
    payload, preview, bindings = prepare(db, request.rows, actor=actor)
    if request.preview is None:
        return {"preview":preview}
    check(preview == request.preview, "制单信息有变化，请重新预览")
    payload.source_id = "batch-" + uuid4().hex
    payload.idempotency_key = "input_expense:" + payload.source_id
    entry = create_journal_entry(db, payload, actor, auto_post=False, commit=False)
    from app.modules.evidence.models import EvidenceLink
    attachments = {entry.evidence_file_id, None}
    for inv, docs, tx, *_ in bindings:
        for file_id in (inv.evidence_file_id, tx.evidence_file_id if tx else None):
            if file_id not in attachments:
                db.add(EvidenceLink(evidence_file_id=file_id, target_type="journal_entry",
                    target_id=str(entry.id), relation_role="supporting_evidence", created_by=actor.id))
                attachments.add(file_id)
        inv.journal_entry_id = entry.id
        for receipt in docs:
            receipt.journal_entry_id = entry.id
        if tx:
            tx.journal_entry_id, tx.claim_status = entry.id, "pending_approval"
    write_audit_log(db, actor_user_id=actor.id, actor_username=actor.username, action="journal.input_batch",
        resource_type="journal_entry", resource_id=entry.id, after_snapshot=dict(preview,key=payload.source_id))
    result = {"entry":entry.entry_no}
    db.commit()
    return result


def post(db, entry, lines, actor):
    record = trace(db, entry)
    payload, preview, bindings = prepare(db, Batch(rows=record["rows"]).rows, entry)
    def signature(l):
        return l.account_id,l.business_line_id,l.project_id,l.party_id,l.orig_debit,l.orig_credit,l.currency_code,Decimal(l.exchange_rate)
    check(dict(preview,key=entry.source_id) == record and payload.entity_id == entry.entity_id and
          payload.entry_date == entry.entry_date and list(map(signature,payload.lines)) ==
          list(map(signature,sorted(lines,key=lambda l:l.line_no))), "原票、付款或分录已变化，请重新制单")
    for inv, docs, tx, payable, expenses, mode in bindings:
        if payable:
            item = create_payable(db, inv, entry, payable, actor, "employee_ap" if mode=="employee" else "ap", reviewed_creditor=mode=="other")
            for receipt in docs:
                receipt.subledger_item_id = item.id
        if tx:
            tx.claim_status, tx.accounting_mode = "claimed_direct", "direct"
            bank_line = next(s["lines"][-1] for s in preview["sources"] if s["id"] == inv.id)
            tx.business_line_id, tx.project_id = bank_line["business_line_id"], bank_line["project_id"]
        for n, l in enumerate(expenses):
            db.add(OperatingExpense(expense_no=f"JE-{entry.id}-{inv.id}-{n}", entity_id=inv.entity_id,
                expense_date=entry.entry_date, period_ym=entry.period_ym, account_id=l.account_id,
                business_line_id=l.business_line_id, party_id=l.party_id, invoice_id=inv.id,
                currency_code="CNY", amount=l.orig_debit, allocated_amount=0, allocation_status="unallocated",
                description=inv.invoice_no, journal_entry_id=entry.id, created_by=entry.created_by))
