from decimal import Decimal
from app.modules.projects.conference_verification import verify

def test_single_invoice_split_payments():
    invoice = {"invoice_id": 1, "amount": "100.00", "counterparty": "示例酒店", "currency": "CNY"}
    bank = {"bank_tx_id": 1, "amount": "40", "counterparty": "示例酒店", "currency": "CNY", "state": "verified"}
    remainder = {**bank, "bank_tx_id": 2, "amount": "60"}
    def check(banks, invoices=None, **kw):
        return verify([invoice] if invoices is None else invoices, banks, "CNY", "示例酒店", Decimal("100"), **kw)["state"]
    assert check([bank]) == "partial"
    assert check([bank, remainder]) == "matched"
    assert check([bank, {**remainder, "counterparty": "其他酒店"}]) == "review"
    assert check([bank, {**remainder, "currency": "EUR"}]) == "review"
    assert check([bank, {**remainder, "bank_tx_id": 1}]) == "review"
    assert check([bank, {**remainder, "amount": "61"}]) == "review"
    assert check([bank, {**remainder, "state": "invalid"}]) == "review"
    assert check([bank, remainder], [{**invoice, "amount": "40"}, {**invoice, "invoice_id": 2, "amount": "60"}]) == "review"
    assert check([bank, {**remainder, "matter": 99}]) == "review"
    assert check([bank, remainder], inactive=True) == "inactive"
    assert check([]) == "pending"
    assert check([bank], []) == "pending"
