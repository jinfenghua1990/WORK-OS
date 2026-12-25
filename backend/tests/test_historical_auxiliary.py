import json
from types import SimpleNamespace

import pytest

from app.core.errors import AppError
from app.modules.ledger.historical_auxiliary import parse_auxiliary, resolve_auxiliary


def test_party_candidates_require_exact_identity_and_preserve_ambiguity():
    from app.modules.ledger.historical_auxiliary import party_candidates
    parties = [SimpleNamespace(id=1, name="甲公司", normalized_tax_id="ABC"),
               SimpleNamespace(id=2, name="甲公司", normalized_tax_id="DEF")]
    assert party_candidates({"name": "甲公司"}, parties) == [1, 2]
    assert party_candidates({"name": "甲公司", "tax_id": "abc"}, parties) == [1]
    assert party_candidates({"name": "甲公司", "tax_id": "OTHER"}, parties) == []
    assert party_candidates(None, parties) == []


def test_auxiliary_snapshot_checks_account_and_type():
    doc = {"source": "lemon_acc_auxiliary", "account": "A", "subjects": {"1122": "10001"},
           "masters": {"10001": {"25": {"code": "C01", "name": "客户"}}}}
    subjects, masters, digest = parse_auxiliary(json.dumps(doc).encode(), "A")
    assert subjects["1122"] == "10001"
    assert masters["10001"]["25"]["code"] == "C01"
    assert len(digest) == 64
    with pytest.raises(AppError):
        parse_auxiliary(json.dumps(doc).encode(), "B")
    doc["subjects"]["2202"] = "10002"
    with pytest.raises(AppError):
        parse_auxiliary(json.dumps(doc).encode(), "A")


def test_auxiliary_ids_are_scoped_to_subject_category():
    subjects = {"1122": "10001", "2202": "10002"}
    masters = {"10001": {"25": {"code": "C", "name": "客户"}},
               "10002": {"25": {"code": "S", "name": "供应商"}}}
    line = {"subject_code": "2202001", "source": {"辅助核算ID串": "25"}}
    assert resolve_auxiliary(line, subjects, masters)[3]["code"] == "S"
    line["subject_code"] = "9999"
    assert resolve_auxiliary(line, subjects, masters)[3] is None
def test_historical_party_proposals_do_not_overwrite_or_duplicate():
    from types import SimpleNamespace as N
    from app.modules.ledger.historical_auxiliary import historical_party_proposals
    rows = [{"type_code":"10002","source_id":str(i),"resolved":True,"name":name,"tax_id":tax}
            for i,name,tax in [(1,"甲公司","A"),(2,"乙公司","B"),(3,"丙公司","C")]]
    rows.append(rows[0])
    parties = [N(id=1,entity_id=1,normalized_tax_id="A",name="甲公司",code="EXIST")]
    result = historical_party_proposals(rows, parties, 1)
    assert [p["status"] for p in result] == ["已有档案待核角色","可创建","可创建"]
    assert result[0]["lines"] == 2
    assert result[1]["role"] == "supplier"
    assert historical_party_proposals(rows, parties + [
        N(id=2,entity_id=2,normalized_tax_id="",name="其他",code="LH-1-10002-2")], 1)[1]["status"] == "资料冲突待核"
