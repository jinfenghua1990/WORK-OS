"""Read-only title and amount checks on explicitly scoped original finance facts."""
from decimal import Decimal
import unicodedata

ZERO = Decimal("0")


def title(value):
    return unicodedata.normalize("NFKC", str(value or "")).strip()


def verify(invoice_rows, bank_rows, currency, counterparty=None, expected=None, *, inactive=False):
    """Never infer an association across matters or allocate a bank payment to multiple invoices."""
    invoices = list(invoice_rows)
    banks = list(bank_rows)
    invoice_total = sum((Decimal(r["amount"]) for r in invoices), ZERO)
    bank_total = sum((Decimal(r["amount"]) for r in banks if r.get("state") == "verified"), ZERO)
    result = {"invoice_total": str(invoice_total), "bank_total": str(bank_total),
              "difference": str(invoice_total - bank_total), "invoice_count": len(invoices),
              "bank_count": len(banks)}
    def state(key, reason):
        return {**result, "state": key, "reason": reason}
    if inactive:
        return state("inactive", "合同未生效或已终止")
    if not invoices and not banks:
        return state("pending", "等待发票及银行流水")
    if any(r.get("invalid") for r in invoices):
        return state("review", "存在作废或方向/币种不符的发票")
    ids = [r.get("bank_tx_id") for r in banks]
    invoice_ids = [r.get("invoice_id") for r in invoices]
    if (any(not i for i in ids + invoice_ids) or len(set(ids)) != len(ids)
            or len(set(invoice_ids)) != len(invoice_ids)):
        return state("review", "原始凭证重复或缺少唯一标识")
    if any(r.get("currency") != currency or Decimal(r["amount"]) <= ZERO
           for r in invoices + banks):
        return state("review", "币种不一致或存在红冲/非正数金额")
    if any(r.get("state") != "verified" for r in banks):
        return state("review", "存在未有效核对的银行流水")
    names = {title(r.get("counterparty")) for r in invoices + banks}
    if counterparty is not None:
        names.add(title(counterparty))
    if len(names) > 1 or "" in names:
        return state("review", "发票、银行流水或合同往来单位抬头不一致/缺失")
    if expected is not None and (invoice_total > expected or bank_total > expected):
        return state("review", "累计票款超过合同或支出金额")
    if not invoices:
        return state("pending", "等待发票")
    if not banks:
        return state("pending", "等待银行流水核对")
    if {r.get("matter") for r in invoices} != {r.get("matter") for r in banks}:
        return state("review", "发票和银行流水属于不同支出事项，不自动跨事项校验")
    if bank_total > invoice_total:
        return state("review", "累计收付款超过已关联发票金额")
    if bank_total < invoice_total:
        return state("partial", "累计收付款尚未达到已关联发票金额")
    if len(invoices) != 1:
        return state("review", "合同票款合计一致，多张发票的逐票分配仍需人工核对")
    return state("matched", "同一事项、抬头、币种及单张发票与多笔流水累计金额一致")
