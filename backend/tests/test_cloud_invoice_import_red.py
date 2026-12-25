import pytest

from app.core.errors import AppError
from app.modules.tax_integration.cloud_invoice_import import normalize


def test_normal_status_negative_invoice_is_preserved_as_red():
    header = {"发票状态": "正常", "开票日期": "2026-01-01", "发票种类": "数电发票",
              "供应商名称": "测试供应商", "合计金额": "-100", "合计税额": "-13", "价税合计": "-113"}
    lines = [{"发票号码": "A1", "开票日期": "2026-01-01", "ename": "服务",
              "金额": "-100", "税额": "-13", "taxRateText": "13%"}]
    result = normalize(1, "input", 0, "A1", header, lines)
    assert result["is_red"] is True
    assert result["lines"][0]["amount_excl_tax"] == "-100"
    with pytest.raises(AppError):
        normalize(1, "input", 0, "A1", header, [{**lines[0], "税额": "13"}])
    with pytest.raises(AppError):
        normalize(1, "input", 0, "A1", {**header, "发票状态": "已红冲"}, lines)


@pytest.mark.parametrize("label, treatment", [
    ("不征税", "non_taxable"), ("免税", "exempt"), ("零税率", "zero_rate"),
])
def test_explicit_tax_treatment_is_preserved(label, treatment):
    header = {"发票状态": "正常", "开票日期": "2026-01-01", "发票种类": "数电发票",
              "供应商名称": "测试供应商", "合计金额": "100", "合计税额": "0", "价税合计": "100"}
    lines = [{"发票号码": "A1", "开票日期": "2026-01-01", "ename": "服务",
              "金额": "100", "税额": "0", "taxRateText": label}]
    result = normalize(1, "input", 0, "A1", header, lines)
    assert result["lines"][0]["tax_treatment"] == treatment
    with pytest.raises(AppError):
        normalize(1, "input", 0, "A1", header, [{**lines[0], "税额": "1"}])
