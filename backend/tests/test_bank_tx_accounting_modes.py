"""Bank transaction claim redesign: four accounting modes, real accounts, splits, dual approval.

Run against a disposable PostgreSQL workos_v2_test DB migrated to the latest head (>= 0010).

Covered rules:
1.  direct            -> draft entry on accountant-chosen real accounts + dual approval
2.  split             -> allocation amounts must sum to the original bank amount exactly
3.  non-leaf account  -> rejected (only leaf accounts may be posted)
4.  inactive account  -> rejected
5.  auxiliary dims    -> requires_party / requires_business_line enforced
6.  party matching    -> immutable raw counterparty text matched against the party master
7.  internal transfer -> cash moves between two asset bank accounts, never revenue/expense
8.  suspense          -> parked in the suspense account immediately, no revenue/expense
9.  reclassify        -> suspense reversed into real accounts after dual approval
10. reject            -> no posted entry left behind, prior state restored
11. closed period     -> hard block
12. postable accounts -> endpoint only offers active leaf accounts
"""

from __future__ import annotations

import secrets
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.config import get_settings
from app.core.database import build_engine, build_session_factory, get_db
from app.core.storage import LocalStorageBackend
from app.main import create_app
from app.modules.evidence.router import get_storage

TX_MONTH = "2026-06"
TX_DATE = "2026-06-15"


@pytest.fixture()
def bank_client(tmp_path: Path):
    settings = get_settings()
    test_db_url = settings.test_database_url or settings.database_url
    assert "workos_v2_test" in test_db_url

    test_engine = build_engine(test_db_url)
    test_session_factory = build_session_factory(test_engine)
    storage = LocalStorageBackend(tmp_path / "storage")

    def override_get_db():
        db = test_session_factory()
        try:
            yield db
        finally:
            db.close()

    app = create_app(settings)
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_storage] = lambda: storage

    try:
        with TestClient(app) as client:
            yield client, test_session_factory
    finally:
        test_engine.dispose()


def _login(client: TestClient, username: str, password: str = "WorkOS2026!") -> dict:
    res = client.post("/api/v1/foundation/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return res.json()


def _setup(client: TestClient, suffix: str, periods: tuple[str, ...] = (TX_MONTH,)) -> dict:
    """Isolated entity + open periods + chart of accounts lookup."""
    _login(client, "jinfenghua")
    ent = client.post(
        "/api/v1/foundation/entities",
        json={
            "code": f"BT{suffix}",
            "name": f"银行认领测试主体-{suffix}",
            "taxpayer_type": "general",
            "base_currency": "CNY",
        },
    )
    assert ent.status_code == 201, ent.text
    entity_id = ent.json()["id"]

    for ym in periods:
        p = client.post("/api/v1/ledger/periods", json={"entity_id": entity_id, "period_ym": ym, "is_opening": False})
        assert p.status_code == 201, p.text

    accounts = {a["code"]: a["id"] for a in client.get("/api/v1/ledger/accounts").json()}
    bls = client.get("/api/v1/foundation/business-lines").json()
    assert bls, "seeded business lines are required"
    return {"entity_id": entity_id, "accounts": accounts, "business_line_id": bls[0]["id"]}


def _import_bank_rows(client: TestClient, entity_id: int, suffix: str, rows: list[tuple[str, str, str, str, str, str]],
                      tx_date: str = TX_DATE) -> dict:
    """rows: (source_key, account_ref, direction_cn, amount, summary, counterparty). Returns {source_key: tx}."""
    lines = ["交易日期,账户,流水号,收支方向,金额,币种,摘要,往来单位"]
    for key, acct, direction_cn, amount, summary, counterparty in rows:
        lines.append(f"{tx_date},{acct},{key},{direction_cn},{amount},CNY,{summary},{counterparty}")
    csv_bytes = ("\n".join(lines) + "\n").encode("utf-8-sig")

    up = client.post(
        "/api/v1/evidence/files/upload",
        data={"file_category": "bank_statement", "entity_id": str(entity_id), "auto_process": "true"},
        files={"file": (f"bank_{suffix}.csv", csv_bytes, "text/csv")},
    )
    assert up.status_code == 201, up.text
    batch_id = up.json()["file"]["processing"]["batch_id"]
    confirm = client.post(
        f"/api/v1/evidence/import-batches/{batch_id}/confirm-and-post",
        json={"note": "银行认领测试", "acknowledge_warnings": True},
    )
    assert confirm.status_code == 200, confirm.text

    sync = client.post(f"/api/v1/treasury/sync-from-imports?entity_id={entity_id}")
    assert sync.status_code == 200, sync.text
    assert sync.json()["bank_transactions_created"] == len(rows), sync.text

    txs = client.get(f"/api/v1/treasury/bank-transactions?entity_id={entity_id}&limit=500").json()
    return {t["source_key"]: t for t in txs}


def _tx(client: TestClient, entity_id: int, tx_id: int) -> dict:
    txs = client.get(f"/api/v1/treasury/bank-transactions?entity_id={entity_id}&limit=500").json()
    return next(t for t in txs if t["id"] == tx_id)


def _journal(client: TestClient, entity_id: int, entry_id: int | None) -> dict | None:
    if entry_id is None:
        return None
    entries = client.get(f"/api/v1/ledger/journals?entity_id={entity_id}&limit=500").json()
    return next((e for e in entries if e["id"] == entry_id), None)


def _claim(client: TestClient, tx_id: int, payload: dict):
    return client.post(f"/api/v1/treasury/bank-transactions/{tx_id}/claim", json=payload)


def _create_account(client: TestClient, code: str, name: str, *, parent_code: str | None = None,
                    category: str = "expense", normal_side: str = "debit") -> int:
    res = client.post(
        "/api/v1/ledger/accounts",
        json={
            "code": code,
            "name": name,
            "category": category,
            "normal_side": normal_side,
            "parent_code": parent_code,
        },
    )
    assert res.status_code == 201, res.text
    return res.json()["id"]


# ---------------------------------------------------------------------------
# 1. Direct accounting: real accounts + dual approval
# ---------------------------------------------------------------------------

def test_direct_single_account_claim_requires_dual_approval(bank_client) -> None:
    client, _ = bank_client
    suffix = secrets.token_hex(3).upper()
    ctx = _setup(client, suffix)
    eid, acc = ctx["entity_id"], ctx["accounts"]
    txs = _import_bank_rows(
        client, eid, suffix,
        [(f"BK-{suffix}-01", f"A{suffix}", "支出", "100.00", "银行手续费", "")],
    )
    tx = txs[f"BK-{suffix}-01"]

    res = _claim(client, tx["id"], {
        "accounting_mode": "direct",
        "allocations": [{"account_id": acc["560301"], "amount": "100.00", "memo": "手续费"}],
        "note": "直接记财务费用",
    })
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "pending_approval"
    assert body["accounting_mode"] == "direct"

    after = _tx(client, eid, tx["id"])
    assert after["claim_status"] == "pending_approval"
    assert after["accounting_mode"] == "direct"
    assert len(after["allocations"]) == 1
    assert after["allocations"][0]["account_code"] == "560301"
    assert after["allocations"][0]["amount"] == "100.00"

    draft = _journal(client, eid, body["journal_entry_id"])
    assert draft["status"] == "draft"
    assert draft["source_type"] == "bank_tx_direct"
    assert draft["total_base_debit"] == draft["total_base_credit"] == "100.00"
    codes = {ln["account_code"] for ln in draft["lines"]}
    assert codes == {"1002", "560301"}

    # Self-approval is a hard block
    self_apr = client.post(f"/api/v1/ledger/approvals/{body['approval_request_id']}/approve", json={"note": "自审"})
    assert self_apr.status_code == 403
    assert self_apr.json()["code"] == "SELF_APPROVAL_FORBIDDEN"

    _login(client, "limin")
    apr = client.post(f"/api/v1/ledger/approvals/{body['approval_request_id']}/approve", json={"note": "复核通过"})
    assert apr.status_code == 200, apr.text

    done = _tx(client, eid, tx["id"])
    assert done["claim_status"] == "claimed_direct"
    posted = _journal(client, eid, body["journal_entry_id"])
    assert posted["status"] == "posted"

    # No second claim on an already claimed transaction
    again = _claim(client, tx["id"], {
        "accounting_mode": "direct",
        "allocations": [{"account_id": acc["560301"], "amount": "100.00"}],
    })
    assert again.status_code == 409
    assert again.json()["code"] == "BANK_TX_ALREADY_CLAIMED"


# ---------------------------------------------------------------------------
# 2. Split allocations must sum to the original amount exactly
# ---------------------------------------------------------------------------

def test_split_allocations_must_sum_to_original_amount(bank_client) -> None:
    client, _ = bank_client
    suffix = secrets.token_hex(3).upper()
    ctx = _setup(client, suffix)
    eid, acc, bl = ctx["entity_id"], ctx["accounts"], ctx["business_line_id"]
    txs = _import_bank_rows(
        client, eid, suffix,
        [(f"BK-{suffix}-01", f"A{suffix}", "支出", "100.00", "混合付款", "")],
    )
    tx = txs[f"BK-{suffix}-01"]

    # Missing allocations
    empty = _claim(client, tx["id"], {"accounting_mode": "direct"})
    assert empty.status_code == 400
    assert empty.json()["code"] == "ALLOCATION_REQUIRED"

    # Sum mismatch (60 + 30 != 100)
    bad = _claim(client, tx["id"], {
        "accounting_mode": "direct",
        "allocations": [
            {"account_id": acc["560301"], "amount": "60.00"},
            {"account_id": acc["5601013"], "amount": "30.00", "business_line_id": bl},
        ],
    })
    assert bad.status_code == 400
    assert bad.json()["code"] == "ALLOCATION_SUM_MISMATCH"

    # Non-positive line
    zero = _claim(client, tx["id"], {
        "accounting_mode": "direct",
        "allocations": [
            {"account_id": acc["560301"], "amount": "0.00"},
            {"account_id": acc["5601013"], "amount": "100.00", "business_line_id": bl},
        ],
    })
    assert zero.status_code == 400
    assert zero.json()["code"] == "ALLOCATION_AMOUNT_POSITIVE"

    # Nothing was persisted by the failed attempts
    still = _tx(client, eid, tx["id"])
    assert still["claim_status"] == "unclaimed"
    assert still["accounting_mode"] is None
    assert still["journal_entry_id"] is None
    assert still["allocations"] == []
    assert client.get(f"/api/v1/ledger/journals?entity_id={eid}&limit=500").json() == []

    # Exact split succeeds
    good = _claim(client, tx["id"], {
        "accounting_mode": "direct",
        "allocations": [
            {"account_id": acc["560301"], "amount": "60.00", "memo": "手续费"},
            {"account_id": acc["5601013"], "amount": "40.00", "business_line_id": bl, "memo": "物流"},
        ],
    })
    assert good.status_code == 200, good.text
    after = _tx(client, eid, tx["id"])
    assert [a["line_no"] for a in after["allocations"]] == [1, 2]
    assert [a["amount"] for a in after["allocations"]] == ["60.00", "40.00"]
    draft = _journal(client, eid, good.json()["journal_entry_id"])
    assert len(draft["lines"]) == 3
    assert draft["total_base_debit"] == draft["total_base_credit"] == "100.00"


# ---------------------------------------------------------------------------
# 3./4. Only active leaf accounts may be posted
# ---------------------------------------------------------------------------

def test_non_leaf_and_inactive_accounts_are_rejected(bank_client) -> None:
    client, session_factory = bank_client
    suffix = secrets.token_hex(3).upper()
    ctx = _setup(client, suffix)
    eid = ctx["entity_id"]
    parent_code = f"P{suffix}"
    child_code = f"P{suffix}C"
    parent_id = _create_account(client, parent_code, f"父科目-{suffix}")
    child_id = _create_account(client, child_code, f"子科目-{suffix}", parent_code=parent_code)
    dead_id = _create_account(client, f"D{suffix}", f"停用科目-{suffix}")

    with session_factory() as db:
        db.execute(text("UPDATE accounts SET is_active = false WHERE id = :id"), {"id": dead_id})
        db.commit()

    txs = _import_bank_rows(
        client, eid, suffix,
        [
            (f"BK-{suffix}-01", f"A{suffix}", "支出", "80.00", "测试非末级", ""),
            (f"BK-{suffix}-02", f"A{suffix}", "支出", "90.00", "测试停用", ""),
        ],
    )

    non_leaf = _claim(client, txs[f"BK-{suffix}-01"]["id"], {
        "accounting_mode": "direct",
        "allocations": [{"account_id": parent_id, "amount": "80.00"}],
    })
    assert non_leaf.status_code == 409
    assert non_leaf.json()["code"] == "ACCOUNT_NOT_LEAF"

    leaf = _claim(client, txs[f"BK-{suffix}-01"]["id"], {
        "accounting_mode": "direct",
        "allocations": [{"account_id": child_id, "amount": "80.00"}],
    })
    assert leaf.status_code == 200, leaf.text

    inactive = _claim(client, txs[f"BK-{suffix}-02"]["id"], {
        "accounting_mode": "direct",
        "allocations": [{"account_id": dead_id, "amount": "90.00"}],
    })
    assert inactive.status_code == 409
    assert inactive.json()["code"] == "ACCOUNT_INACTIVE"
    assert _tx(client, eid, txs[f"BK-{suffix}-02"]["id"])["claim_status"] == "unclaimed"

    # The postable-accounts endpoint never offers a non-leaf or inactive account
    postable = {a["code"] for a in client.get("/api/v1/treasury/postable-accounts").json()}
    assert parent_code not in postable
    assert child_code in postable
    assert f"D{suffix}" not in postable


# ---------------------------------------------------------------------------
# 5./6. Auxiliary dimensions and raw-counterparty party matching
# ---------------------------------------------------------------------------

def test_auxiliary_dimensions_and_party_matching(bank_client) -> None:
    client, _ = bank_client
    suffix = secrets.token_hex(3).upper()
    ctx = _setup(client, suffix)
    eid, acc, bl = ctx["entity_id"], ctx["accounts"], ctx["business_line_id"]

    party_name = f"原始对手方-{suffix}"
    party = client.post(
        "/api/v1/foundation/parties",
        json={"entity_id": eid, "code": f"C{suffix}", "name": party_name, "party_roles": ["customer", "supplier"]},
    )
    assert party.status_code == 201, party.text
    party_id = party.json()["id"]

    txs = _import_bank_rows(
        client, eid, suffix,
        [
            (f"BK-{suffix}-01", f"A{suffix}", "支出", "100.00", "物流费", ""),
            (f"BK-{suffix}-02", f"A{suffix}", "支出", "200.00", "员工借款", party_name),
            (f"BK-{suffix}-03", f"A{suffix}", "支出", "300.00", "不明付款", f"陌生对手-{suffix}"),
        ],
    )

    # 5601013 requires a business line
    missing_bl = _claim(client, txs[f"BK-{suffix}-01"]["id"], {
        "accounting_mode": "direct",
        "allocations": [{"account_id": acc["5601013"], "amount": "100.00"}],
    })
    assert missing_bl.status_code == 400
    assert missing_bl.json()["code"] == "AUX_DIMENSION_REQUIRED"

    with_bl = _claim(client, txs[f"BK-{suffix}-01"]["id"], {
        "accounting_mode": "direct",
        "business_line_id": bl,
        "allocations": [{"account_id": acc["5601013"], "amount": "100.00"}],
    })
    assert with_bl.status_code == 200, with_bl.text

    # 1221 requires a party; the raw counterparty matches the party master -> auto-filled
    matched = _claim(client, txs[f"BK-{suffix}-02"]["id"], {
        "accounting_mode": "direct",
        "allocations": [{"account_id": acc["1221"], "amount": "200.00"}],
    })
    assert matched.status_code == 200, matched.text
    after = _tx(client, eid, txs[f"BK-{suffix}-02"]["id"])
    assert after["allocations"][0]["party_id"] == party_id
    assert after["allocations"][0]["party_name"] == party_name
    # The immutable raw counterparty is preserved, never overwritten by a manual attribution
    assert after["counterparty_raw"] == party_name

    # Unmatched counterparty -> explicit error, no silent guess
    unmatched = _claim(client, txs[f"BK-{suffix}-03"]["id"], {
        "accounting_mode": "direct",
        "allocations": [{"account_id": acc["1221"], "amount": "300.00"}],
    })
    assert unmatched.status_code == 400
    assert unmatched.json()["code"] == "PARTY_REQUIRED"
    assert _tx(client, eid, txs[f"BK-{suffix}-03"]["id"])["claim_status"] == "unclaimed"


# ---------------------------------------------------------------------------
# 7. Internal bank transfer
# ---------------------------------------------------------------------------

def test_internal_transfer_moves_cash_between_asset_accounts(bank_client) -> None:
    client, _ = bank_client
    suffix = secrets.token_hex(3).upper()
    ctx = _setup(client, suffix)
    eid, acc = ctx["entity_id"], ctx["accounts"]

    counter = client.post(
        "/api/v1/treasury/bank-accounts",
        json={
            "entity_id": eid,
            "account_code": f"B{suffix}",
            "account_name": f"对方账户-{suffix}",
            "currency_code": "CNY",
            "gl_account_id": acc["1012"],
        },
    )
    assert counter.status_code == 200, counter.text
    counter_id = counter.json()["id"]

    txs = _import_bank_rows(
        client, eid, suffix,
        [(f"BK-{suffix}-01", f"A{suffix}", "支出", "300.00", "内部划转", "")],
    )
    tx = txs[f"BK-{suffix}-01"]

    res = _claim(client, tx["id"], {
        "accounting_mode": "internal_transfer",
        "counter_bank_account_id": counter_id,
        "note": "资金归集",
    })
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "pending_approval"

    after = _tx(client, eid, tx["id"])
    assert after["accounting_mode"] == "internal_transfer"
    assert after["counter_bank_account_id"] == counter_id
    assert after["counter_bank_account_code"] == f"B{suffix}"

    draft = _journal(client, eid, res.json()["journal_entry_id"])
    assert draft["source_type"] == "bank_tx_internal_transfer"
    assert {ln["account_code"] for ln in draft["lines"]} == {"1002", "1012"}

    _login(client, "limin")
    apr = client.post(f"/api/v1/ledger/approvals/{res.json()['approval_request_id']}/approve", json={"note": "复核通过"})
    assert apr.status_code == 200, apr.text

    done = _tx(client, eid, tx["id"])
    assert done["claim_status"] == "claimed_transfer"
    posted = _journal(client, eid, res.json()["journal_entry_id"])
    assert posted["status"] == "posted"
    # Cash out of this account: Dr counter / Cr cash
    by_code = {ln["account_code"]: ln for ln in posted["lines"]}
    assert by_code["1012"]["base_debit"] == "300.00"
    assert by_code["1002"]["base_credit"] == "300.00"


def test_internal_transfer_validations(bank_client) -> None:
    client, session_factory = bank_client
    suffix = secrets.token_hex(3).upper()
    ctx = _setup(client, suffix)
    eid, acc = ctx["entity_id"], ctx["accounts"]

    usd_account = client.post(
        "/api/v1/treasury/bank-accounts",
        json={
            "entity_id": eid,
            "account_code": f"U{suffix}",
            "account_name": f"美元账户-{suffix}",
            "currency_code": "USD",
            "gl_account_id": acc["1012"],
        },
    )
    assert usd_account.status_code == 400 and usd_account.json()["code"] == "CNY_REQUIRED"
    # A legacy account must still be rejected when selected for a transfer.
    legacy = client.post("/api/v1/treasury/bank-accounts", json={
        "entity_id": eid, "account_code": f"U{suffix}", "account_name": f"历史账户-{suffix}",
        "currency_code": "CNY", "gl_account_id": acc["1012"],
    })
    assert legacy.status_code == 200, legacy.text
    with session_factory() as db:
        db.execute(text("update bank_accounts set currency_code='USD' where id=:id"), {"id": legacy.json()["id"]})
        db.commit()

    txs = _import_bank_rows(
        client, eid, suffix,
        [(f"BK-{suffix}-01", f"A{suffix}", "支出", "300.00", "内部划转", "")],
    )
    tx = txs[f"BK-{suffix}-01"]

    missing = _claim(client, tx["id"], {"accounting_mode": "internal_transfer"})
    assert missing.status_code == 400
    assert missing.json()["code"] == "COUNTER_BANK_ACCOUNT_REQUIRED"

    same = _claim(client, tx["id"], {
        "accounting_mode": "internal_transfer",
        "counter_bank_account_id": tx["bank_account_id"],
    })
    assert same.status_code == 409
    assert same.json()["code"] == "COUNTER_BANK_ACCOUNT_SAME"

    mismatch = _claim(client, tx["id"], {
        "accounting_mode": "internal_transfer",
        "counter_bank_account_id": legacy.json()["id"],
    })
    assert mismatch.status_code == 409
    assert mismatch.json()["code"] == "CURRENCY_MISMATCH"
    assert _tx(client, eid, tx["id"])["claim_status"] == "unclaimed"


# ---------------------------------------------------------------------------
# 8./9. Suspense parking and reclassification
# ---------------------------------------------------------------------------

def test_suspense_claim_parks_immediately_and_blocks_double_claim(bank_client) -> None:
    client, _ = bank_client
    suffix = secrets.token_hex(3).upper()
    ctx = _setup(client, suffix)
    eid = ctx["entity_id"]

    txs = _import_bank_rows(
        client, eid, suffix,
        [
            (f"BK-{suffix}-01", f"A{suffix}", "收入", "500.00", "不明来款", ""),
            (f"BK-{suffix}-02", f"A{suffix}", "收入", "600.00", "未认领", ""),
        ],
    )
    tx = txs[f"BK-{suffix}-01"]

    res = _claim(client, tx["id"], {"accounting_mode": "suspense", "note": "暂挂待查"})
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "claimed_suspense"

    after = _tx(client, eid, tx["id"])
    assert after["claim_status"] == "claimed_suspense"
    assert after["accounting_mode"] == "suspense"
    parking = _journal(client, eid, res.json()["journal_entry_id"])
    assert parking["status"] == "posted"
    assert {ln["account_code"] for ln in parking["lines"]} == {"1002", "1999"}

    again = _claim(client, tx["id"], {"accounting_mode": "suspense"})
    assert again.status_code == 409
    assert again.json()["code"] == "BANK_TX_ALREADY_CLAIMED"

    # Reclassification is only allowed from the parked state
    not_parked = client.post(
        f"/api/v1/treasury/bank-transactions/{txs[f'BK-{suffix}-02']['id']}/reclassify",
        json={"allocations": [{"account_id": ctx["accounts"]["560301"], "amount": "600.00"}]},
    )
    assert not_parked.status_code == 409
    assert not_parked.json()["code"] == "RECLASSIFY_NOT_ALLOWED"


def test_reclassify_from_suspense_after_dual_approval(bank_client) -> None:
    client, _ = bank_client
    suffix = secrets.token_hex(3).upper()
    ctx = _setup(client, suffix)
    eid, acc, bl = ctx["entity_id"], ctx["accounts"], ctx["business_line_id"]

    txs = _import_bank_rows(
        client, eid, suffix,
        [(f"BK-{suffix}-01", f"A{suffix}", "收入", "500.00", "不明来款", "")],
    )
    tx = txs[f"BK-{suffix}-01"]
    park = _claim(client, tx["id"], {"accounting_mode": "suspense"}).json()
    parking_id = park["journal_entry_id"]

    res = client.post(
        f"/api/v1/treasury/bank-transactions/{tx['id']}/reclassify",
        json={
            "allocations": [
                {"account_id": acc["5051"], "amount": "300.00", "business_line_id": bl, "memo": "其他业务收入"},
                {"account_id": acc["560301"], "amount": "200.00", "memo": "手续费冲回"},
            ],
            "note": "查明后重分类",
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "pending_approval"

    pending = _tx(client, eid, tx["id"])
    assert pending["claim_status"] == "pending_approval"
    assert len(pending["allocations"]) == 2
    # The original parking entry stays posted and untouched
    assert _journal(client, eid, parking_id)["status"] == "posted"
    draft = _journal(client, eid, body["journal_entry_id"])
    assert draft["status"] == "draft"
    assert draft["source_type"] == "bank_tx_reclassify"
    by_code = {}
    for ln in draft["lines"]:
        by_code.setdefault(ln["account_code"], []).append(ln)
    assert by_code["1999"][0]["base_debit"] == "500.00"

    _login(client, "limin")
    apr = client.post(f"/api/v1/ledger/approvals/{body['approval_request_id']}/approve", json={"note": "复核通过"})
    assert apr.status_code == 200, apr.text

    done = _tx(client, eid, tx["id"])
    assert done["claim_status"] == "claimed_direct"
    assert _journal(client, eid, body["journal_entry_id"])["status"] == "posted"

    # A settled transaction can no longer be reclassified
    again = client.post(
        f"/api/v1/treasury/bank-transactions/{tx['id']}/reclassify",
        json={"allocations": [{"account_id": acc["560301"], "amount": "500.00"}]},
    )
    assert again.status_code == 409
    assert again.json()["code"] == "RECLASSIFY_NOT_ALLOWED"


# ---------------------------------------------------------------------------
# 10. Rejections leave nothing behind
# ---------------------------------------------------------------------------

def test_rejecting_direct_claim_discards_draft_and_returns_to_unclaimed(bank_client) -> None:
    client, _ = bank_client
    suffix = secrets.token_hex(3).upper()
    ctx = _setup(client, suffix)
    eid, acc = ctx["entity_id"], ctx["accounts"]

    txs = _import_bank_rows(
        client, eid, suffix,
        [(f"BK-{suffix}-01", f"A{suffix}", "支出", "100.00", "待复核", "")],
    )
    tx = txs[f"BK-{suffix}-01"]

    res = _claim(client, tx["id"], {
        "accounting_mode": "direct",
        "allocations": [{"account_id": acc["560301"], "amount": "100.00"}],
    })
    assert res.status_code == 200, res.text
    body = res.json()

    _login(client, "limin")
    rej = client.post(f"/api/v1/ledger/approvals/{body['approval_request_id']}/reject", json={"note": "科目有误"})
    assert rej.status_code == 200, rej.text

    back = _tx(client, eid, tx["id"])
    assert back["claim_status"] == "unclaimed"
    assert back["accounting_mode"] is None
    assert back["journal_entry_id"] is None
    assert back["allocations"] == []
    assert _journal(client, eid, body["journal_entry_id"]) is None
    assert client.get(f"/api/v1/ledger/journals?entity_id={eid}&limit=500").json() == []

    # The transaction can be claimed again with the corrected account
    _login(client, "jinfenghua")
    retry = _claim(client, tx["id"], {
        "accounting_mode": "direct",
        "allocations": [{"account_id": acc["5601013"], "amount": "100.00", "business_line_id": ctx["business_line_id"]}],
    })
    assert retry.status_code == 200, retry.text


def test_rejecting_reclassify_restores_suspense_state(bank_client) -> None:
    client, _ = bank_client
    suffix = secrets.token_hex(3).upper()
    ctx = _setup(client, suffix)
    eid, acc = ctx["entity_id"], ctx["accounts"]

    txs = _import_bank_rows(
        client, eid, suffix,
        [(f"BK-{suffix}-01", f"A{suffix}", "收入", "500.00", "不明来款", "")],
    )
    tx = txs[f"BK-{suffix}-01"]
    parking_id = _claim(client, tx["id"], {"accounting_mode": "suspense"}).json()["journal_entry_id"]

    res = client.post(
        f"/api/v1/treasury/bank-transactions/{tx['id']}/reclassify",
        json={"allocations": [{"account_id": acc["560301"], "amount": "500.00"}]},
    )
    assert res.status_code == 200, res.text
    body = res.json()

    _login(client, "limin")
    rej = client.post(f"/api/v1/ledger/approvals/{body['approval_request_id']}/reject", json={"note": "依据不足"})
    assert rej.status_code == 200, rej.text

    back = _tx(client, eid, tx["id"])
    assert back["claim_status"] == "claimed_suspense"
    assert back["journal_entry_id"] == parking_id
    assert back["allocations"] == []
    assert _journal(client, eid, body["journal_entry_id"]) is None
    assert _journal(client, eid, parking_id)["status"] == "posted"


# ---------------------------------------------------------------------------
# 11./12. Period lock, base-currency rate, postable account catalogue
# ---------------------------------------------------------------------------

def test_closed_period_blocks_claim_and_base_rate_must_be_one(bank_client) -> None:
    client, session_factory = bank_client
    suffix = secrets.token_hex(3).upper()
    ctx = _setup(client, suffix, periods=(TX_MONTH, "2026-07"))
    eid, acc = ctx["entity_id"], ctx["accounts"]

    with session_factory() as db:
        db.execute(
            text("UPDATE accounting_periods SET status = 'closed' WHERE entity_id = :e AND period_ym = '2026-07'"),
            {"e": eid},
        )
        db.commit()

    txs = _import_bank_rows(
        client, eid, suffix,
        [(f"BK-{suffix}-01", f"A{suffix}", "支出", "100.00", "正常期间", "")],
    )
    # The raw columns are immutable (DB trigger), so the closed-period row is imported with its own date.
    txs.update(
        _import_bank_rows(
            client, eid, suffix,
            [(f"BK-{suffix}-02", f"A{suffix}", "支出", "100.00", "已关账期间", "")],
            tx_date="2026-07-15",
        )
    )
    closed_tx = txs[f"BK-{suffix}-02"]
    assert closed_tx["period_ym"] == "2026-07"

    blocked = _claim(client, closed_tx["id"], {
        "accounting_mode": "direct",
        "allocations": [{"account_id": acc["560301"], "amount": "100.00"}],
    })
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "PERIOD_CLOSED"

    open_tx = txs[f"BK-{suffix}-01"]
    bad_rate = _claim(client, open_tx["id"], {
        "accounting_mode": "direct",
        "settlement_rate": "7.10000000",
        "allocations": [{"account_id": acc["560301"], "amount": "100.00"}],
    })
    assert bad_rate.status_code == 400
    assert bad_rate.json()["code"] == "BASE_CURRENCY_RATE_INVALID"

    ok = _claim(client, open_tx["id"], {
        "accounting_mode": "direct",
        "allocations": [{"account_id": acc["560301"], "amount": "100.00"}],
    })
    assert ok.status_code == 200, ok.text


def test_postable_accounts_endpoint_returns_active_leaves_only(bank_client) -> None:
    client, _ = bank_client
    suffix = secrets.token_hex(3).upper()
    _setup(client, suffix)

    all_accounts = {a["code"]: a for a in client.get("/api/v1/ledger/accounts").json()}
    parents = {a["parent_code"] for a in all_accounts.values() if a["parent_code"]}
    postable = client.get("/api/v1/treasury/postable-accounts").json()
    codes = {a["code"] for a in postable}

    assert codes, "postable accounts must not be empty"
    assert not (codes & parents), "non-leaf accounts must never be offered for posting"
    for a in postable:
        assert all_accounts[a["code"]]["is_active"] is True

    suspense_only = client.get("/api/v1/treasury/postable-accounts?category=suspense").json()
    assert [a["code"] for a in suspense_only] == ["1999"]


def test_subledger_mode_still_requires_a_target_item(bank_client) -> None:
    client, _ = bank_client
    suffix = secrets.token_hex(3).upper()
    ctx = _setup(client, suffix)
    eid = ctx["entity_id"]

    txs = _import_bank_rows(
        client, eid, suffix,
        [(f"BK-{suffix}-01", f"A{suffix}", "收入", "1000.00", "客户回款", "")],
    )
    tx = txs[f"BK-{suffix}-01"]

    missing = _claim(client, tx["id"], {"accounting_mode": "subledger"})
    assert missing.status_code == 400
    assert missing.json()["code"] == "SUBLEDGER_ITEM_REQUIRED"

    not_found = _claim(client, tx["id"], {"accounting_mode": "subledger", "subledger_item_id": 99999999})
    assert not_found.status_code == 404
    assert not_found.json()["code"] == "SUBLEDGER_NOT_FOUND"
    assert _tx(client, eid, tx["id"])["claim_status"] == "unclaimed"


def test_bank_tx_keyword_filters_and_summary_facets(bank_client) -> None:
    """The workbench summary must stay accurate beyond the list limit and keep tab facets stable."""
    client, _ = bank_client
    suffix = secrets.token_hex(3).upper()
    ctx = _setup(client, suffix)
    eid = ctx["entity_id"]

    _import_bank_rows(
        client, eid, suffix,
        [
            (f"BK-{suffix}-01", f"A{suffix}", "收入", "100.00", "展会服务费", "甲公司"),
            (f"BK-{suffix}-02", f"A{suffix}", "收入", "50.00", "尾款", "甲公司"),
            (f"BK-{suffix}-03", f"A{suffix}", "支出", "40.00", "线上广告费", "乙公司"),
        ],
    )

    summary = client.get(f"/api/v1/treasury/bank-transactions/summary?entity_id={eid}")
    assert summary.status_code == 200, summary.text
    body = summary.json()
    assert body["total"] == 3
    assert body["by_status"] == {"unclaimed": 3}
    assert body["earliest_date"] == TX_DATE
    assert body["latest_date"] == TX_DATE
    assert {p["period_ym"]: p["count"] for p in body["periods"]} == {TX_MONTH: 3}
    totals = {(d["direction"], d["currency_code"]): d["total_amount"] for d in body["by_direction"]}
    assert totals == {("in", "CNY"): "150.00", ("out", "CNY"): "40.00"}

    # Keyword search covers source key, summary and counterparty text.
    hit = client.get(f"/api/v1/treasury/bank-transactions?entity_id={eid}&keyword=广告")
    assert hit.status_code == 200, hit.text
    assert [t["source_key"] for t in hit.json()] == [f"BK-{suffix}-03"]

    by_party = client.get(f"/api/v1/treasury/bank-transactions?entity_id={eid}&keyword=甲公司")
    assert {t["source_key"] for t in by_party.json()} == {f"BK-{suffix}-01", f"BK-{suffix}-02"}

    # Filtered summary: total follows the keyword, tab facets do not disappear.
    filtered = client.get(f"/api/v1/treasury/bank-transactions/summary?entity_id={eid}&keyword=广告").json()
    assert filtered["total"] == 1
    assert filtered["by_status"] == {"unclaimed": 1}

    # A status filter must not collapse the status tab facets to a single tab.
    status_scoped = client.get(
        f"/api/v1/treasury/bank-transactions/summary?entity_id={eid}&claim_status=claimed_suspense"
    ).json()
    assert status_scoped["total"] == 0
    assert status_scoped["by_status"] == {"unclaimed": 3}

    # A period filter must not collapse the period selector to only the selected month.
    period_scoped = client.get(
        f"/api/v1/treasury/bank-transactions/summary?entity_id={eid}&period_ym=1999-01"
    ).json()
    assert period_scoped["total"] == 0
    assert {p["period_ym"]: p["count"] for p in period_scoped["periods"]} == {TX_MONTH: 3}

