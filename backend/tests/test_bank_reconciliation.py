from datetime import date
from decimal import Decimal

from app.modules.tax_integration.bank_reconciliation import signature, parse_amount


def test_signature():
    assert signature({"cd_date": "2026-12-15", "income": "12.30", "expenditure": "0"}) == (
        date(2026, 12, 15), "in", Decimal("12.30"))
    assert signature({"cd_date": "2026-12-15", "income": "", "expenditure": "10"}) == (
        date(2026, 12, 15), "out", Decimal("10"))
    assert signature({"cd_date": "2026-12-15", "income": "10", "expenditure": "10"}) is None
    assert signature({"cd_date": "bad", "income": "10"}) is None
    assert signature({"cd_date": "2026-12-15", "income": "NaN"}) is None


def test_invalid_amount():
    assert parse_amount("-1") is None
    assert parse_amount("Infinity") is None
    assert parse_amount("1,234.50") == Decimal("1234.50")
