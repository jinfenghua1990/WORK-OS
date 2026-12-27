from decimal import Decimal as D
from app.modules.ledger.monthly_bookkeeper import _pnl_totals, _closing_lines


def test_dispatch_cost_and_new_expense_close_once_by_dimension():
    rows = [("5401", 1, None, D("4308.78"), D("4308.78"))]
    drafts = [{"lines": [
        {"code":"5401", "business_line_id":2, "project_id":5, "debit":"20", "credit":"0"},
        {"code":"1405", "debit":"0", "credit":"20"},
    ]}]
    revenue, expense = _pnl_totals(rows, drafts)
    assert not revenue
    assert expense == {("5401",1,None):D("4308.78"), ("5401",2,5):D("20")}
    lines = _closing_lines("2026-11", expense, revenue=False)
    assert sum(x["credit"] for x in lines) == sum(x["debit"] for x in lines) == D("4328.78")
    assert not any(x["code"] == "1405" for x in lines)


def test_already_closed_cost_and_revenue_refund():
    rows = [("5401",1,None,D(0),D("4308.78")), ("5001",1,None,D("-50"),D(0))]
    revenue, expense = _pnl_totals(rows, [{"lines":[
        {"code":"5001","business_line_id":1,"debit":"10","credit":"0"}]}])
    assert not _closing_lines("2026-11", expense, revenue=False)
    assert revenue == {("5001",1,None):D("40")}
