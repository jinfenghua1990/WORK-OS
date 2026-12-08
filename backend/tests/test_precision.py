from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.precision import (
    assert_balanced,
    parse_decimal,
    quantize_money,
    quantize_price,
    quantize_qty,
    quantize_rate,
    quantize_tax_rate,
)


def test_parse_decimal_rejects_float_and_bool() -> None:
    with pytest.raises(ValueError):
        parse_decimal(12.34, "amount")
    with pytest.raises(ValueError):
        parse_decimal(True, "amount")
    with pytest.raises(ValueError):
        parse_decimal("NaN", "amount")
    assert parse_decimal("12.3400", "amount") == Decimal("12.3400")


def test_money_precision_by_currency_minor_unit() -> None:
    assert quantize_money("100.235", minor_unit=2) == Decimal("100.24")
    assert quantize_money("100.5", minor_unit=0) == Decimal("101")
    assert quantize_money("10.12345", minor_unit=3) == Decimal("10.123")


def test_price_rate_qty_tax_precision() -> None:
    assert quantize_price("1.2345678") == Decimal("1.234568")
    assert quantize_rate("7.245678912") == Decimal("7.24567891")
    with pytest.raises(ValueError):
        quantize_rate("0")
    assert quantize_qty("10.4", decimal_places=0) == Decimal("10")
    assert quantize_qty("1.25555", decimal_places=4) == Decimal("1.2556")
    assert quantize_tax_rate("0.13") == Decimal("0.130000")
    with pytest.raises(ValueError):
        quantize_tax_rate("1.5")


def test_assert_balanced() -> None:
    debit, credit = assert_balanced(["100.10", "20.25"], ["120.35"], minor_unit=2)
    assert debit == Decimal("120.35")
    assert credit == Decimal("120.35")
    with pytest.raises(ValueError):
        assert_balanced(["100.00"], ["99.99"], minor_unit=2)
