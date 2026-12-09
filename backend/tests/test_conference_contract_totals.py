"""Contract totals preserve independent payment/invoice shortfalls."""
from decimal import Decimal
from types import SimpleNamespace

from app.modules.projects.operating_report import contract_row, contract_totals


def test_independent_contract_gaps_exclude_drafts_and_terminated():
    def row(i, direction, gross, paid, billed, status="signed"):
        c = SimpleNamespace(id=i, contract_no=str(i), name=str(i), direction=direction,
                            contract_role="expense" if direction == "expense" else "income_main",
                            status=status, gross_amount=Decimal(gross))
        return contract_row(c, Decimal(paid), Decimal(billed))

    result = contract_totals([
        row(1, "expense", "100", "130", "110"),
        row(2, "expense", "200", "50", "30"),
        row(3, "expense", "500", "0", "0", "draft"),
        row(4, "expense", "900", "0", "0", "terminated"),
        row(5, "income", "1000", "200", "-50"),
    ])
    expense = result["expense"]
    assert expense["count"] == 2
    assert Decimal(expense["contract_amount"]) == 300
    assert Decimal(expense["verified_payment"]) == 180
    assert Decimal(expense["payment_remaining"]) == 150
    assert Decimal(expense["payment_excess"]) == 30
    assert Decimal(expense["invoice_remaining"]) == 170
    assert Decimal(expense["invoice_excess"]) == 10
    assert Decimal(result["income"]["invoice_remaining"]) == 1050


def test_empty_totals():
    result = contract_totals([])
    assert all(row["count"] == 0 and Decimal(row["payment_remaining"]) == 0 for row in result.values())
