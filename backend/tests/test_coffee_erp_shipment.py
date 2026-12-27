from datetime import date
import pytest
from app.modules.coffee.service import _erp_shipping
from app.core.errors import AppError

def test_erp_shipment():
    row = ({}, {"货品级发货时间":"2026-11-01 15:32:16"})
    def shipment(rows,status="待核对"):
        return _erp_shipping(rows,"TEST",date(2026,10,31),status)
    assert shipment([row,row]) == (date(2026,11,1),"已发货")
    assert shipment([row],"已取消")[1]=="已取消"
    assert shipment([row,({}, {})])[1]=="待核对"
    assert shipment([({}, {})])==(None,"待核对")
    for val in ["bad","2026-10-30","2026-11-02"]:
        with pytest.raises(AppError):
            shipment([row,({},{"货品级发货时间":val})])
