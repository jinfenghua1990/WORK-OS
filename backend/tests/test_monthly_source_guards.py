from decimal import Decimal
from unittest.mock import MagicMock
import pytest
from app.core.errors import AppError
from app.modules.ledger import monthly_bookkeeper as monthly
from app.modules.treasury.account_choices import validate_invoice_account


def test_split_preserves_project_and_tax():
    invoice = dict(id=7, amount_excl_tax=100, tax_amount=6, total_amount=106)
    pieces = [dict(business_line_id=i, project_id=i+10, net=n, tax=Decimal(n)*Decimal("0.06"))
              for i,n in enumerate([50,30,20],1)]
    result = monthly._invoice_parts(invoice,pieces)
    assert [p["project_id"] for p in result] == [11,12,13]
    assert sum(p["total_amount"] for p in result) == 106
    with pytest.raises(AppError):
        monthly._invoice_parts(invoice,pieces[:2])


@pytest.mark.parametrize("direction,code,category", [
    ("input","5001","revenue"), ("output","1405","asset"), ("input","1002001","asset")])
def test_reject_incompatible_accounts(direction,code,category):
    with pytest.raises(AppError):
        validate_invoice_account(direction,code,category)


def test_closed_period_prevents_preview(monkeypatch):
    preview = MagicMock()
    monkeypatch.setattr(monthly,"preview_monthly_bookkeep",preview)
    monkeypatch.setattr("app.modules.ledger.service.ensure_period_open",
        MagicMock(side_effect=AppError("CLOSED","closed",status_code=409)))
    with pytest.raises(AppError):
        monthly.apply_monthly_bookkeep(MagicMock(),1,"2026-07",1,"test")
    preview.assert_not_called()


@pytest.mark.parametrize("field",["source_invoice_ids","source_bank_ids","voucher_key"])
def test_duplicate_blocked_before_insert(monkeypatch,field):
    rows = [dict(voucher_key=str(i),source_invoice_ids=[i],source_bank_ids=[i]) for i in [1,2]]
    rows[1][field] = rows[0][field]
    monkeypatch.setattr(monthly,"preview_monthly_bookkeep",MagicMock(return_value={"vouchers":rows}))
    monkeypatch.setattr("app.modules.ledger.service.ensure_period_open",MagicMock())
    db = MagicMock()
    with pytest.raises(AppError) as exc:
        monthly.apply_monthly_bookkeep(db,1,"2026-07",1,"test")
    assert exc.value.status_code == 409
    db.commit.assert_not_called()
