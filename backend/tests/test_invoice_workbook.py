from io import BytesIO
from decimal import Decimal
from openpyxl import Workbook
import pytest
from app.modules.treasury.invoice_workbook import parse_workbook

def workbook(direction="input", tax="19.00", number="00123456789012345678", detail_number=None, flag="是", gross="219.00", entity_name="本公司", entity_tax_id="A"):
    wb=Workbook(); b=wb.active;b.title="发票基础信息"
    b.append(["数电发票号码","发票代码","开票日期","销方名称","购买方名称","销方识别号","购方识别号","金额","税额","价税合计","是否正数发票","发票状态","备注"])
    seller,buyer=("供应商",entity_name) if direction=="input" else (entity_name,"客户")
    b.append([number,"","2026-12-08",seller,buyer,entity_tax_id if direction=="output" else "S",entity_tax_id if direction=="input" else "B","200",tax,gross,flag,"正常",""])
    d=wb.create_sheet("信息汇总表")
    d.append(["数电发票号码","发票代码","货物或应税劳务名称","金额","税率","税额"])
    d.append([detail_number or number,"","咖啡","100","13%","13"])
    d.append([detail_number or number,"","服务","100","6%","6"])
    buf=BytesIO();wb.save(buf);return buf.getvalue()

@pytest.mark.parametrize("direction,counterparty",[("input","供应商"),("output","客户")])
def test_multirate_direction_and_original_rows(direction,counterparty):
    result=parse_workbook(workbook(direction),direction,"本公司","A")
    assert result["errors"]==[]
    inv=result["invoices"][0]
    assert inv["invoice_no"]=="00123456789012345678"
    assert inv["counterparty_name"]==counterparty
    assert Decimal(inv["gross"])==219
    assert [Decimal(l["tax_rate"]) for l in inv["lines"]]==[Decimal(".13"),Decimal(".06")]
    assert len(result["raw_rows"])==3

@pytest.mark.parametrize("kwargs,direction,entity,taxid",[
    ({},"output","本公司","A"), ({},"input","其他公司","A"),
    ({},"input","本公司","WRONG"), ({"tax":"18","gross":"218"},"input","本公司","A"),
    ({"gross":"220"},"input","本公司","A"),
    ({"detail_number":"0001"},"input","本公司","A"),
    ({"number":12345678901234567890},"input","本公司","A"),
    ({"flag":"否"},"input","本公司","A"),
])
def test_errors_block_bad_data(kwargs,direction,entity,taxid):
    r=parse_workbook(workbook(**kwargs),direction,entity,taxid)
    assert r["errors"]
    assert not r["invoices"]

def test_red_and_exempt_tax():
    wb=Workbook();b=wb.active;b.title="发票基础信息"
    b.append(["数电发票号码","开票日期","销方名称","购买方名称","金额","税额","价税合计","是否正数发票","备注"])
    b.append(["999","2026-12-08","本公司","客户","-100","0","-100","否","被红冲蓝字数电发票号码:123"])
    d=wb.create_sheet("信息汇总表");d.append(["数电发票号码","项目名称","金额","税额","税率"]);d.append(["999","服务","-100","0","免税"])
    buf=BytesIO();wb.save(buf)
    r=parse_workbook(buf.getvalue(),"output","本公司")
    assert r["errors"]==[]
    assert r["invoices"][0]["is_red"]
    assert r["invoices"][0]["original_invoice_no"]=="123"
    assert r["invoices"][0]["lines"][0]["tax_rate"]=="0"


def test_differential_tax_star_rate():
    wb = Workbook()
    b = wb.active
    b.title = "发票基础信息"
    b.append(["数电发票号码", "开票日期", "销方名称", "购买方名称", "金额", "税额", "价税合计", "是否正数发票", "备注"])
    b.append(["26422000004497435946", "2026-12-15 12:57:05", "旅行社", "本公司", "3115.46", "4.54", "3120.00", "是", "扣除额:2964"])
    d = wb.create_sheet("信息汇总表")
    d.append(["数电发票号码", "货物或应税劳务名称", "金额", "税率", "税额", "价税合计"])
    d.append(["26422000004497435946", "*生产生活服务*旅游服务", "3115.46", "***", "4.54", "3120.00"])
    buf = BytesIO()
    wb.save(buf)
    r = parse_workbook(buf.getvalue(), "input", "本公司")
    assert r["errors"] == []
    assert len(r["invoices"]) == 1
    inv = r["invoices"][0]
    assert inv["net"] == "3115.46"
    assert inv["tax"] == "4.54"
    assert inv["gross"] == "3120.00"
    assert inv["lines"][0]["tax_rate"] == "0.001457"
