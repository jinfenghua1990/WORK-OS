from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock
from app.modules.coffee.sales_page import sales_page


def test_cross_month_sale_and_margin_follow_order_date():
    db = MagicMock()
    db.execute.return_value = [SimpleNamespace(
        id=1, order_date=date(2026,11,30), sold="2026-12-01", pay_date=date(2026,12,1),
        ship_date=date(2026,12,2), status="dispatched", shop_name="TM-test",
        platform="TM", matched=True, nlines=1, qty=1, outbound=1,
        amount=Decimal(50), price=Decimal(50), difference=0, cost=30, profit=20)]
    def month(m):
        return sales_page(db,1,None,"",date(2026,m,1),date(2026,m,30),None,None,"date_desc",0,0,False)
    nov = month(11)
    assert nov["total"] == 1 and nov["summary"]["profit"] == "20.00"
    assert month(12)["total"] == 0
