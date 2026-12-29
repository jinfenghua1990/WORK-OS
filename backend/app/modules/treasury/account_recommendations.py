"""Explainable invoice account suggestions from confirmed choices."""
from collections import Counter, defaultdict
from sqlalchemy import select
from app.core.errors import AppError
from app.modules.foundation.models import AuditLog
from app.modules.ledger.models import Account
from .models import Invoice, InvoiceLine


def recommendations(db, invoices, names_by_id):
    if not invoices:
        return {}
    entities = {i.entity_id for i in invoices}
    # Only explicit, latest decisions on each source are eligible.
    logs = db.execute(select(AuditLog.resource_id, AuditLog.after_snapshot)
        .where(AuditLog.action == "treasury.account_choice", AuditLog.resource_type == "invoice",
               AuditLog.after_snapshot["entity_id"].astext.in_([str(e) for e in entities]))
        .distinct(AuditLog.resource_id).order_by(AuditLog.resource_id, AuditLog.id.desc())).all()
    choices = {int(key): data.get("account_id") for key, data in logs if data and key.isdigit()}
    if not choices:
        choices = {}
    history = defaultdict(Counter)
    accounts = {a.id: a for a in db.scalars(select(Account).where(Account.is_active.is_(True)))}
    parents = {a.parent_code for a in accounts.values()}
    from app.modules.ledger.models import JournalEntry, JournalLine
    posted = defaultdict(set)
    for iid, aid in db.execute(select(Invoice.id, JournalLine.account_id)
        .join(JournalEntry, Invoice.journal_entry_id == JournalEntry.id)
        .join(JournalLine, JournalLine.entry_id == JournalEntry.id)
        .where(Invoice.entity_id.in_(entities), Invoice.tax_status != "void", Invoice.is_red.is_(False),
               JournalEntry.status == "posted", JournalEntry.entity_id == Invoice.entity_id)):
        acc = accounts.get(aid)
        if acc and acc.code not in parents and not acc.code.startswith(("1001","1002","1122","2202","2203","2221","2241")):
            posted[iid].add(aid)
    for iid, aids in posted.items():
        if len(aids) == 1 and iid not in choices:
            choices[iid] = next(iter(aids))
    if choices:
        rows = db.execute(select(Invoice.id, Invoice.entity_id, Invoice.direction, Invoice.counterparty_name,
                                 InvoiceLine.item_name)
            .join(InvoiceLine, InvoiceLine.invoice_id == Invoice.id)
            .where(Invoice.id.in_(choices), Invoice.tax_status != "void", Invoice.is_red.is_(False))).all()
        for iid, entity, direction, party, name in set(rows):
            aid = choices.get(iid)
            acc = accounts.get(aid)
            if acc and acc.code not in parents and name and party:
                history[(entity, direction, party.strip(), name.strip())][aid] += 1
    result = {}
    for inv in invoices:
        names = sorted(set(n.strip() for n in names_by_id.get(inv.id, []) if n and n.strip()))
        if inv.is_red or inv.tax_status == "void" or not names:
            continue
        if inv.entity_id == 1 and inv.direction == "input" and all(
                any(word in name for word in ("包装盒", "包装袋", "纸盒")) for name in names):
            acc = next((a for a in accounts.values() if a.code == "1411" and a.code not in parents), None)
            if acc:
                result[inv.id] = dict(code=acc.code, name=acc.name, reason="已确认的包装采购规则", samples=0)
                continue
        votes = [history.get((inv.entity_id, inv.direction, inv.counterparty_name.strip(), n), Counter()) for n in names]
        # Require agreement across all lines and a unique winning account.
        if not all(votes):
            continue
        winners = [v.most_common() for v in votes]
        if any(len(w) > 1 and w[0][1] == w[1][1] for w in winners):
            continue
        aids = {w[0][0] for w in winners}
        if len(aids) == 1:
            acc = accounts[aids.pop()]
            from .account_choices import validate_invoice_account
            try:
                validate_invoice_account(inv.direction, acc.code, acc.category)
            except AppError:
                continue
            result[inv.id] = dict(code=acc.code, name=acc.name, reason="同供应商同品名已确认科目",
                                  samples=min(w[0][1] for w in winners))
    return result
