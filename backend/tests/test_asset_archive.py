from unittest.mock import MagicMock

from app.modules.ledger.payroll_assets import _asset_history


def test_archive_keeps_closing_balances_separate_from_movements():
    db = MagicMock()
    balance, movements = MagicMock(), MagicMock()
    db.execute.side_effect = [balance, movements]
    balance.mappings.return_value.first.return_value = {
        "period_ym": "2026-09",
        "rows": [
            {"科目编码": "1601", "期末余额-借方": "1,000.25", "期末余额-贷方": "0"},
            {"科目编码": "1602", "期末余额-借方": "0", "期末余额-贷方": "120.00"},
        ],
    }
    movements.mappings.return_value = [{"credit": "5.00"}]
    result = _asset_history(db, 7)
    assert result["net"] == "880.25"
    assert result["lines"] == [{"credit": "5.00"}]
    assert db.execute.call_args.args[1] == {"eid": 7, "period": "2026-09"}


def test_no_archive_does_not_imply_zero_assets():
    db = MagicMock()
    db.execute.return_value.mappings.return_value.first.return_value = None
    assert _asset_history(db, 7) is None
