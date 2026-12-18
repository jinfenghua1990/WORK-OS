from copy import deepcopy
import json
import pytest
from app.core.errors import AppError
from app.modules.ledger.historical import validate_rows, fingerprint

def sample():
    return [{"source_account":"测试主体","source_key":"lemon_acc:测试主体:2026-01:1",
             "period":"2026-01","date":"2026-01-31","voucher_word":"记","voucher_number":"1",
             "lines":[{"subject_code":"1002","currency":"RMB","debit":"-10","credit":"0"},
                      {"subject_code":"6602","currency":"RMB","debit":"0","credit":"-10"}]}]

def check(rows):
    return validate_rows(json.dumps(rows, ensure_ascii=False).encode(), "测试主体")

def test_signed_and_stable():
    rows = check(sample())
    assert rows[0].lines[0].debit == -10
    assert fingerprint(rows[0]) == fingerprint(check(sample())[0])

def test_duplicate():
    rows = sample()
    rows.append(deepcopy(rows[0]))
    with pytest.raises(AppError, match="来源键"):
        check(rows)

@pytest.mark.parametrize("change", ["balance", "currency", "entity"])
def test_reject_invalid(change):
    rows = sample()
    if change == "balance": rows[0]["lines"][0]["debit"] = "-11"
    if change == "currency": rows[0]["lines"][0]["currency"] = "USD"
    if change == "entity": rows[0]["source_account"] = "其他主体"
    with pytest.raises(AppError):
        check(rows)
