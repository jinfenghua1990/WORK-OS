from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

from app.modules.treasury.invoice_review import fingerprint, reviews_for_page


def test_review_is_scoped_and_not_a_voucher():
    inv = SimpleNamespace(id=1, entity_id=1, direction="input", invoice_no="00001",
                          issue_date="2025-01-01", total_amount=Decimal("123.00"),
                          tax_amount=Decimal("3"), original_invoice_no=None,
                          counterparty_name="A", journal_entry_id=None, tax_status="pending")
    db = Mock()
    db.execute.return_value = [("1", {"invoice": fingerprint(inv), "label": "汇总待核"})]
    assert reviews_for_page(db, [inv])[1]["label"] == "汇总待核"
    inv.entity_id = 2
    assert not reviews_for_page(db, [inv])
    inv.entity_id = 1
    inv.total_amount = Decimal("124")
    assert not reviews_for_page(db, [inv])
    inv.total_amount = Decimal("123")
    inv.journal_entry_id = 10
    assert not reviews_for_page(db, [inv])
    inv.journal_entry_id = None
    inv.tax_status = "void"
    assert not reviews_for_page(db, [inv])
