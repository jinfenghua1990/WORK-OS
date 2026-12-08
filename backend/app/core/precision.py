from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def parse_decimal(value: object, field_name: str = "value") -> Decimal:
    """Parse strict Decimal from string/int/Decimal; binary float and bool are forbidden."""
    if isinstance(value, bool):
        raise ValueError(f"{field_name} cannot be a boolean")
    if isinstance(value, float):
        raise ValueError(f"{field_name} cannot be a binary float; pass string or Decimal")
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, (int, str)):
        raw = value.strip() if isinstance(value, str) else str(value)
        if not raw:
            raise ValueError(f"{field_name} cannot be empty")
        try:
            result = Decimal(raw)
        except InvalidOperation as exc:
            raise ValueError(f"{field_name} must be a valid decimal") from exc
    else:
        raise ValueError(f"{field_name} must be a string, int, or Decimal")

    if not result.is_finite():
        raise ValueError(f"{field_name} must be finite")
    return result


def _quantize_places(value: object, places: int, field_name: str) -> Decimal:
    if places < 0 or places > 8:
        raise ValueError(f"Unsupported decimal places {places} for {field_name}")
    dec = parse_decimal(value, field_name=field_name)
    quantum = Decimal("1") if places == 0 else Decimal(f"1e-{places}")
    return dec.quantize(quantum, rounding=ROUND_HALF_UP)


def quantize_money(value: object, minor_unit: int = 2, field_name: str = "amount") -> Decimal:
    """Round currency amount according to currency.minor_unit (e.g. CNY=2, JPY=0)."""
    if minor_unit < 0 or minor_unit > 4:
        raise ValueError("minor_unit must be between 0 and 4")
    return _quantize_places(value, minor_unit, field_name)


def quantize_price(value: object, field_name: str = "unit_price") -> Decimal:
    """Round item/consumable unit price to 6 decimal places."""
    return _quantize_places(value, 6, field_name)


def quantize_rate(value: object, field_name: str = "exchange_rate") -> Decimal:
    """Round FX exchange rate to 8 decimal places and enforce strictly positive value."""
    rate = _quantize_places(value, 8, field_name)
    if rate <= Decimal("0"):
        raise ValueError(f"{field_name} must be strictly positive")
    return rate


def quantize_qty(value: object, decimal_places: int = 0, field_name: str = "quantity") -> Decimal:
    """Round quantity according to UOM decimal_places (0..4)."""
    if decimal_places < 0 or decimal_places > 4:
        raise ValueError("uom decimal_places must be between 0 and 4")
    return _quantize_places(value, decimal_places, field_name)


def quantize_tax_rate(value: object, field_name: str = "tax_rate") -> Decimal:
    """Round tax/allocation rate (decimal fraction like 0.13) to 6 decimal places."""
    rate = _quantize_places(value, 6, field_name)
    if rate < Decimal("0") or rate > Decimal("1"):
        raise ValueError(f"{field_name} must be between 0 and 1")
    return rate


def assert_balanced(
    debits: Iterable[object],
    credits: Iterable[object],
    minor_unit: int = 2,
) -> tuple[Decimal, Decimal]:
    """Verify journal entry debits equal credits at the currency minor_unit precision."""
    zero = quantize_money("0", minor_unit=minor_unit, field_name="zero")
    total_debit = sum(
        (quantize_money(d, minor_unit=minor_unit, field_name="debit") for d in debits),
        start=zero,
    )
    total_credit = sum(
        (quantize_money(c, minor_unit=minor_unit, field_name="credit") for c in credits),
        start=zero,
    )
    if total_debit != total_credit:
        raise ValueError(f"Unbalanced journal entry: debit={total_debit} != credit={total_credit}")
    return total_debit, total_credit
