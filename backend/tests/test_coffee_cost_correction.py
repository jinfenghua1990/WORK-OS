from decimal import Decimal
from types import SimpleNamespace

import pytest
from app.core.errors import AppError
from app.modules.coffee.cost_correction import allocate_line_costs


def line(qty, amount):
    return SimpleNamespace(qty_received=Decimal(qty), line_cost_total=Decimal(amount))


def test_1000_to_980():
    result = allocate_line_costs([line("100", "1000")], Decimal("980.00"))
    assert result[0][1:] == (Decimal("9.800000"), Decimal("980.00"))
    assert Decimal("60") * result[0][1] == Decimal("588")
    assert Decimal("40") * result[0][1] == Decimal("392")


def test_proportional_split_and_zero_gift():
    result = allocate_line_costs([line("10", "600"), line("5", "400"), line("1", "0")], Decimal("980"))
    assert [row[2] for row in result] == [Decimal("588"), Decimal("392"), Decimal("0")]
    assert sum(row[2] for row in result) == Decimal("980")


def test_no_positive_cost_is_rejected():
    with pytest.raises(AppError):
        allocate_line_costs([line("1", "0")], Decimal("980"))
