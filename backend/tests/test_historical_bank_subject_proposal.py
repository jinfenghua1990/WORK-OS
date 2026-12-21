from types import SimpleNamespace
from app.modules.ledger.historical_classification import bank_subject_proposal

def test_unique_counterpart_and_ambiguous():
    v=SimpleNamespace(lines=[{"subject_code":"1002001","credit":"100","debit":"0"},
                            {"subject_code":"5602016","debit":"100","credit":"0"}])
    row={"voucher_id":1,"line_no":1,"status":"双向唯一候选"}
    assert bank_subject_proposal([row],{1:v})[0]["counterpart_lines"][0]["subject_code"]=="5602016"
    row["status"]="存在歧义"
    assert bank_subject_proposal([row],{1:v})[0]["counterpart_lines"]==[]

def test_grouped_voucher_does_not_invent_allocation():
    v=SimpleNamespace(lines=[{"credit":"100"},{"debit":"100"},{"debit":"200"}])
    row={"voucher_id":1,"line_no":1,"status":"双向唯一候选"}
    assert bank_subject_proposal([row],{1:v})[0]["counterpart_lines"]==[]


def test_grouped_voucher_same_memo_balanced_counterparts():
    v=SimpleNamespace(lines=[
        {"subject_code":"1002001","credit":"113","memo":"付款甲"},
        {"subject_code":"1002001","credit":"200","memo":"付款乙"},
        {"subject_code":"6602","debit":"100","memo":"付款甲"},
        {"subject_code":"2221","debit":"13","memo":"付款甲"},
        {"subject_code":"1405","debit":"200","memo":"付款乙"}])
    row={"voucher_id":1,"line_no":1,"status":"双向唯一候选"}
    result=bank_subject_proposal([row],{1:v})[0]
    assert [l['subject_code'] for l in result['counterpart_lines']]==['6602','2221']
    v.lines.append({"subject_code":"1002001","credit":"113","memo":"付款甲"})
    assert bank_subject_proposal([row],{1:v})[0]['counterpart_lines']==[]
