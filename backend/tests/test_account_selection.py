from types import SimpleNamespace as N
from unittest.mock import MagicMock
import pytest
from app.core.errors import AppError
from app.modules.treasury.account_choices import save_choices


@pytest.mark.parametrize("kind", ["invoice", "bank"])
def test_account_choice_batch(monkeypatch,kind):
    monkeypatch.setattr("app.modules.ledger.monthly_bookkeeper.has_invoice_account_column",lambda db:False)
    db = MagicMock()
    rows = [N(id=i,entity_id=1,period_ym="2026-10",direction="input",journal_entry_id=None,tax_status="pending",claim_status="unclaimed") for i in (1,2)]
    db.scalars.return_value.all.return_value = rows
    db.scalar.return_value = None
    db.get.return_value = N(category="expense",code="5602016",name="福利费",is_active=True)
    actor = N(id=1,username="test",ip_address=None)
    rows[1].journal_entry_id = 9
    with pytest.raises(AppError):
        save_choices(db,kind,[1,2],5,actor)
    db.add.assert_not_called()
    rows[1].journal_entry_id = None
    assert save_choices(db,kind,[1,2],5,actor)["updated"] == 2
    assert db.add.call_count == 2
    assert db.add.call_args.args[0].after_snapshot["account_id"] == 5
    save_choices(db,kind,[1,2],None,actor)
    assert db.add.call_args.args[0].after_snapshot["account_id"] is None
