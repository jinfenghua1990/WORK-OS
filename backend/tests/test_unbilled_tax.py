from decimal import Decimal as D
from app.modules.treasury.service import unbilled_tax_amount

def test_unbilled_tax():
    assert unbilled_tax_amount(D("10000"), D(".13")) == D("1300")
    assert unbilled_tax_amount(D("-10000"), D(".13")) == D("-1300")
    assert unbilled_tax_amount(D("0"), D(".13")) == D("0")
    assert unbilled_tax_amount(D("100"), D(".06")) == D("6")
