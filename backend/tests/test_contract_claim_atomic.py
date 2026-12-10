"""Contract claims commit only when the contract link succeeds."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from app.modules.business_bridge import router as bridge
from importlib import import_module
projects = import_module("app.modules.projects.router")


def payload():
    return bridge.ContractClaim(entity_id=1, business_line_id=2, target_id=3, contract_id=4, account_id=6, allocation_ids=[5], reason="合同归集")


def test_contract_claim_commits_claim_and_link_together(monkeypatch):
    db = Mock()
    user = SimpleNamespace(id=8)
    monkeypatch.setattr(bridge, "meeting_for_target", lambda *args: SimpleNamespace(id=9))
    claim = Mock(return_value={"skipped": 0, "invoices": [{"claim_id": 10}]})
    link = Mock()
    monkeypatch.setattr(bridge, "claim_batch_impl", claim)
    monkeypatch.setattr(projects, "link_project_invoice_impl", link)
    bridge.claim_to_contract(payload(), db, user)
    assert claim.call_args.kwargs["commit"] is False
    assert link.call_args.kwargs["commit"] is False
    assert link.call_args.args[2].contract_id == 4
    assert link.call_args.args[2].account_id == 6
    db.commit.assert_called_once()


def test_project_claim_does_not_require_contract(monkeypatch):
    db = Mock()
    user = SimpleNamespace(id=8)
    monkeypatch.setattr(bridge, "meeting_for_target", lambda *args: SimpleNamespace(id=9))
    monkeypatch.setattr(bridge, "claim_batch_impl", Mock(return_value={"skipped": 0, "invoices": [{"claim_id": 10}]}))
    link = Mock()
    monkeypatch.setattr(projects, "link_project_invoice_impl", link)
    request = bridge.ContractClaim(entity_id=1, business_line_id=2, target_id=3, account_id=6, allocation_ids=[5])
    bridge.claim_to_contract(request, db, user)
    assert link.call_args.args[2].contract_id is None
    assert link.call_args.args[2].account_id == 6
    db.commit.assert_called_once()


def test_failed_contract_link_does_not_commit_claim(monkeypatch):
    db = Mock()
    user = SimpleNamespace(id=8)
    monkeypatch.setattr(bridge, "meeting_for_target", lambda *args: SimpleNamespace(id=9))
    monkeypatch.setattr(bridge, "claim_batch_impl", lambda *args, **kwargs: {"skipped": 0, "invoices": [{"claim_id": 10}]})
    monkeypatch.setattr(projects, "link_project_invoice_impl", Mock(side_effect=ValueError("合同校验失败")))
    with pytest.raises(ValueError):
        bridge.claim_to_contract(payload(), db, user)
    db.commit.assert_not_called()
