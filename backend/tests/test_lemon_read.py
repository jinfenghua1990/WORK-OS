from types import SimpleNamespace

import pytest

from app.core.errors import AppError
from app.modules.tax_integration import lemon_read as lr


def test_query_rejects_write_actions():
    with pytest.raises(ValueError):
        lr._query("invoice-issue")


def test_account_mismatch_blocks_query(monkeypatch):
    cfg = SimpleNamespace(app_env="development", lemonclaw_read_enabled=True,
                          lemonclaw_expected_asid="expected", lemonclaw_expected_serviceid="1",
                          lemonclaw_entity_id=1)
    monkeypatch.setattr(lr, "get_settings", lambda: cfg)
    def run(args, payload=None):
        if args == ["auth", "status"]:
            return {"status": "authenticated"}
        return {"result": {"activeProduct": "acc", "current": {
            "asid": "other", "serviceid": "1", "accountSetName": "Test"}}}
    monkeypatch.setattr(lr, "_run", run)
    with pytest.raises(AppError) as error:
        lr.read_finance(SimpleNamespace(id=1, name="Test"))
    assert error.value.code == "LEMON_ACCOUNT_MISMATCH"


def test_production_disabled(monkeypatch):
    monkeypatch.setattr(lr, "get_settings", lambda: SimpleNamespace(app_env="production"))
    with pytest.raises(AppError) as error:
        lr.read_finance(SimpleNamespace(id=1))
    assert error.value.code == "LEMON_DISABLED"


def test_report_rejects_unlisted_action():
    with pytest.raises(AppError) as error:
        lr.read_report(SimpleNamespace(id=1), "voucher-create", 1)
    assert error.value.code == "LEMON_REPORT_INVALID"


def test_bank_account_must_belong_to_book(monkeypatch):
    monkeypatch.setattr(lr, "_account", lambda entity: None)
    def query(action, query=None, body=None):
        if action == "setting-period-list":
            return {"数据列表": [{"内部期间ID": 1, "开始日期": "2026-10-01", "结束日期": "2026-10-31"}]}
        if action == "cashier-cd-account-list":
            return {"数据列表": [{"账户ID": 42, "账户名称": "银行"}]}
        raise AssertionError("Unexpected provider request")
    monkeypatch.setattr(lr, "_query", query)
    with pytest.raises(AppError) as error:
        lr.read_report(SimpleNamespace(id=1), "bank", 1, bank_id="99")
    assert error.value.code == "LEMON_BANK_INVALID"


def test_full_response_is_paginated_locally(monkeypatch):
    monkeypatch.setattr(lr, "_account", lambda entity: None)
    def query(action, query=None, body=None):
        if action == "setting-period-list":
            return {"数据列表": [{"内部期间ID": 1, "开始日期": "2026-10-01", "结束日期": "2026-10-31"}]}
        return {"数据列表": [{"凭证ID": i, "期间ID": 1} for i in range(45)], "总数": 45}
    monkeypatch.setattr(lr, "_query", query)
    first = lr.read_report(SimpleNamespace(id=1), "vouchers", 1, 1)
    second = lr.read_report(SimpleNamespace(id=1), "vouchers", 1, 2)
    last = lr.read_report(SimpleNamespace(id=1), "vouchers", 1, 3)
    assert len(first["rows"]) == len(second["rows"]) == 20
    assert second["rows"][0]["凭证ID"] == "20"
    assert len(last["rows"]) == 5 and last["total"] == 45


def test_read_recently_entered_headers_and_uncredited_count(monkeypatch):
    monkeypatch.setattr(lr, "_account", lambda entity: None)
    seen = []

    def fake_query(action, query=None, body=None):
        seen.append((action, query, body))
        if action == "invoice-purchase-uncredited-paging-list":
            return {"总数": 4, "数据列表": [{"发票号码": "U1"}]}
        return {"总数": 1, "数据列表": [{"发票号码": "P1", "开票日期": "2026-10-17", "录入日期": "2026-12-18"}]}

    monkeypatch.setattr(lr, "_query", fake_query)
    rows, trunc = lr.read_recently_entered_invoice_headers(
        SimpleNamespace(id=1), "input", "2026-12-01", "2026-12-28", issue_start_date="2020-01-01"
    )
    assert not trunc and len(rows) == 1
    assert seen[0][0] == "invoice-purchase-paging-list"
    assert seen[0][2]["startEntryDate"] == "2026-12-01"
    assert seen[0][2]["endEntryDate"] == "2026-12-28"

    cnt = lr.count_uncredited_purchase_invoices(SimpleNamespace(id=1), "2020-01-01", "2026-12-28")
    assert cnt == 4
    assert seen[1][0] == "invoice-purchase-uncredited-paging-list"
