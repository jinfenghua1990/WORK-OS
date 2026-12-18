"""Read-only comparison. Matches are suggestions for human review only."""
from datetime import date
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from app.modules.treasury.models import BankTransaction


def parse_amount(value):
    try:
        amount = Decimal(str(value).replace(",", "").strip())
        return amount if amount.is_finite() and amount >= 0 else None
    except (InvalidOperation, ValueError):
        return None


def signature(row):
    try:
        day = date.fromisoformat(str(row.get("cd_date", ""))[:10])
    except ValueError:
        return None
    income = parse_amount(row.get("income") or "0")
    expense = parse_amount(row.get("expenditure") or "0")
    if income is None or expense is None or (income > 0) == (expense > 0):
        return None
    return day, "in" if income > 0 else "out", income if income > 0 else expense


def compare(db, entity_id, bank_account, rows):
    currency_names = {"人民币": "CNY", "CNY": "CNY", "RMB": "CNY", "美元": "USD", "USD": "USD",
                      "港币": "HKD", "HKD": "HKD", "欧元": "EUR", "EUR": "EUR"}
    keys = [signature(row) if currency_names.get(str(row.get("fc_name", "")).upper()) ==
            bank_account.currency_code else None for row in rows]
    days = {key[0] for key in keys if key}
    local = {}
    if days:
        transactions = db.scalars(select(BankTransaction).where(
            BankTransaction.entity_id == entity_id,
            BankTransaction.bank_account_id == bank_account.id,
            BankTransaction.currency_code == bank_account.currency_code,
            BankTransaction.tx_date.in_(days)))
        for tx in transactions:
            key = (tx.tx_date, tx.direction, tx.amount)
            local.setdefault(key, []).append(tx.id)
    result = []
    for row, key in zip(rows, keys):
        candidates = local.get(key, []) if key else []
        status = ("字段待核对" if not key else "本地无候选" if not candidates else
                  "单笔候选，待人工核对" if len(candidates) == 1 else "多笔候选，待人工核对")
        result.append({**row, "本地核对": status, "候选数": str(len(candidates))})
    return result
