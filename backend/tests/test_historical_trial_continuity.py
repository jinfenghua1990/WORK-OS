from types import SimpleNamespace as N
from decimal import Decimal
import pytest
from app.modules.ledger.historical_trial import trial_continuity


def row(opening, closing, debit="0", credit="0"):
    return {"科目编码":"1002","科目名称":"银行存款","期初余额-借方":opening,"期初余额-贷方":"0",
        "期末余额-借方":closing,"期末余额-贷方":"0","本期发生-借方":debit,"本期发生-贷方":credit}


def test_continuity_checks_adjacent_months_and_rollforward():
    periods = [N(period_ym="2025-12", rows=[row("1,000","1,100","100")]),
               N(period_ym="2026-01", rows=[row("1,100","1,120","20")]),
               N(period_ym="2026-02", rows=[row("1,125","1,130","5")]),
               N(period_ym="2026-04", rows=[row("1,130","1,130")])]
    rows = {r["period"]:r for r in trial_continuity(periods)}
    assert rows["2026-01"]["status"] == "一致"
    assert rows["2026-02"]["status"] == "跨期差异"
    assert rows["2026-02"]["rollforward_difference"] == "0"
    assert rows["2026-04"]["status"] == "缺少上期对照"


def test_cutover_does_not_double_count_parent_or_force_balance():
    from app.modules.ledger.historical_trial import cutover_opening_preview
    period = N(period_ym="2026-05", rows=[
        {"科目编码":"1002","科目名称":"银行存款","期末余额-借方":"100","期末余额-贷方":"0"},
        {"科目编码":"100201","科目名称":"账户","期末余额-借方":"100","期末余额-贷方":"0"},
        {"科目编码":"2202","科目名称":"应付账款","期末余额-借方":"0","期末余额-贷方":"100"}])
    def account(i, code, name, parent=None):
        return N(id=i,code=code,name=name,parent_code=parent,is_active=True,
                 requires_party=False,requires_business_line=False,requires_project=False)
    accounts = [account(1,"1002","银行存款"),account(2,"100201","账户","1002"),
                account(3,"2202","应付账款")]
    result = cutover_opening_preview(period, accounts)
    assert result["balanced"] and len(result["lines"]) == 2
    accounts[1].name = "银行存款-账户"
    assert cutover_opening_preview(period, accounts)["balanced"]
    accounts[2].name = "不同名称"
    result = cutover_opening_preview(period, accounts)
    assert not result["balanced"] and result["issues"][0]["code"] == "2202"


def test_payable_opening_split_requires_exact_source_total():
    from app.modules.ledger.historical_trial import payable_opening_split
    from app.core.errors import AppError
    data = {"period":"2026-05","subject_code":"2202","source":"lemon_acc_auxiliary_trial",
        "source_totals":["-90"],"lines":[
            {"source_code":"01","source_id":1,"name":"甲","tax_id":"","debit":"10","credit":"0","master_match":True},
            {"source_code":"02","source_id":2,"name":"乙","tax_id":"","debit":"0","credit":"100","master_match":True}]}
    result = payable_opening_split(data, Decimal("-90"), [N(id=8,name="甲",normalized_tax_id="")])
    assert result["lines"][0]["party_candidates"] == [8]
    assert result["posting_allowed"] is False
    with pytest.raises(AppError):
        payable_opening_split(data, Decimal("-100"), [])
    data["lines"][1]["source_code"] = "01"
    with pytest.raises(AppError):
        payable_opening_split(data, Decimal("-90"), [])
