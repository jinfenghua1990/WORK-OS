from types import SimpleNamespace as N

import pytest
from app.modules.ledger.historical_operational_drafts import draft_plan, validate_review, handoff_proposal
from app.core.errors import AppError


def test_review_requires_source_evidence_for_confirmation():
    validate_review("confirmed","核对采购原单",[12])
    validate_review("rejected","缺少原单",[])
    for decision,note,ids in [("confirmed","已核对",[]),("confirmed","已核对",[1,1]),
                              ("confirmed","已核对",[-1]),("other","说明",[]),("rejected","  ",[])]:
        with pytest.raises(AppError):
            validate_review(decision,note,ids)


def test_expense_handoff_requires_matching_active_expense_account():
    draft = {"category":"费用核算","destination":"进项与费用分配","lines":[
        {"line_no":1,"subject_code":"5602016","subject_name":"福利费","debit":"10","credit":"0","memo":"福利"}]}
    voucher = N(entity_id=1,period_ym="2026-05",id=2)
    account = N(id=4,code="5602016",name="管理费用-福利费",category="expense",is_active=True)
    result = handoff_proposal(draft,voucher,{account.code:account})
    assert result["fields"]["expense_candidates"][0]["account_id"] == 4
    assert not result["posting_allowed"]
    account.is_active = False
    assert not handoff_proposal(draft,voucher,{account.code:account})["fields"]["expense_candidates"]


def test_operational_draft_plan_is_idempotent_and_detects_changes():
    draft = {"voucher_id": 1, "category": "费用核算", "lines": [{"line_no": 1, "debit": "10"}]}
    new, conflicts, fingerprint = draft_plan([draft], [])
    assert len(new) == 1 and not conflicts
    stored = [N(voucher_id=1, category="费用核算", source_hash=new[0][1])]
    again, conflicts, same = draft_plan([draft], stored)
    assert not again and not conflicts and same == fingerprint
    changed = {**draft, "lines": [{"line_no": 1, "debit": "20"}]}
    assert draft_plan([changed], stored)[1]
    assert draft_plan([], stored)[1]
    with pytest.raises(ValueError):
        draft_plan([draft, draft], [])
