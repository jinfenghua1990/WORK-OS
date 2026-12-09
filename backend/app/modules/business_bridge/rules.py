"""Pure signed invoice allocation rules; no floating point or ledger side effects."""
from decimal import Decimal, InvalidOperation

ZERO = Decimal("0")
SCALE = Decimal("0.0001")

def amount(value):
    try:
        d = Decimal(str(value))
        if not d.is_finite() or abs(d) >= Decimal("10000000000000000") or d != d.quantize(SCALE):
            raise ValueError("金额必须为有效十进制数（最多4位小数）")
        return d
    except (InvalidOperation, TypeError, ValueError) as e:
        raise ValueError("金额必须为有效十进制数（最多4位小数）") from e

def validate_splits(net, tax, rows):
    """Component-wise signed cap. No net/tax cancellation or zero rows."""
    net, tax = amount(net), amount(tax)
    totals = [ZERO, ZERO]
    for row in rows:
        values = [amount(row["net"]), amount(row["tax"])]
        if values == [ZERO, ZERO]:
            raise ValueError("不得分配零金额")
        for i, (v, cap) in enumerate(zip(values, [net, tax])):
            if (cap == ZERO and v != ZERO) or (v * cap < ZERO):
                raise ValueError("分配金额与原金额方向不一致")
            totals[i] += v
            if abs(totals[i]) > abs(cap):
                raise ValueError("分配未税金额或税额超出可用余额")
    return net-totals[0], tax-totals[1]

def state(net, tax, rows):
    remaining = validate_splits(net, tax, rows)
    if not rows:
        return "unassigned"
    return "assigned" if remaining == (ZERO, ZERO) else "partial"
