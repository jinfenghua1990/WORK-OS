import secrets

import pytest

from test_stage3_l3 import _login, stage3_client


@pytest.fixture()
def reimbursement(stage3_client):
    client, factory = stage3_client
    suffix = secrets.token_hex(4).upper()
    _login(client, "jinfenghua")

    def create(path, **data):
        res = client.post("/api/v1/" + path, json=data)
        assert res.is_success, res.text
        return res.json()

    eid = create("foundation/entities", code=f"RM{suffix}", name=f"人民币{suffix}",
                 taxpayer_type="general", base_currency="CNY")["id"]
    create("ledger/periods", entity_id=eid, period_ym="2026-01")
    supplier, emp = [create("foundation/parties", entity_id=eid, code=f"{role[0]}{suffix}",
                            name=f"{role}{suffix}", party_roles=[role])["id"]
                     for role in ("supplier", "employee")]
    bind = client.put(f"/api/v1/foundation/parties/{emp}/employee", json={"username": "limin"})
    assert bind.is_success, bind.text

    def invoice(amount, original=None):
        return create("treasury/invoices/input", entity_id=eid, party_id=supplier,
                      invoice_no=secrets.token_hex(9), issue_date="2026-01-05",
                      is_red=original is not None, original_invoice_id=original,
                      lines=[dict(item_name="包材", tax_rate="0", amount_excl_tax=str(amount), tax_amount="0")])["id"]

    def claim(inv, amount):
        return client.post("/api/v1/treasury/personal-advances", json=dict(
            entity_id=eid, employee_party_id=emp, claim_date="2026-01-10", currency_code="CNY",
            items=[dict(invoice_id=inv, amount=str(amount), claim_mode="expense")]))

    return client, eid, emp, invoice, claim


def test_net_invoice_and_approval_recheck(reimbursement):
    client, eid, emp, invoice, claim = reimbursement
    inv = invoice(100)
    invoice(-20, inv)
    url = f"/api/v1/treasury/invoices/input?entity_id={eid}&only_available_for_advance=true&employee_party_id={emp}"
    assert [r["advance_amount"] for r in client.get(url).json()] == ["80.00"]
    assert claim(inv, 100).json()["code"] == "INVOICE_NET_EXCEEDED"
    submitted = claim(inv, 80)
    assert submitted.is_success, submitted.text
    assert client.get(url).json() == []
    assert claim(inv, 80).json()["code"] == "INVOICE_ALREADY_BOUND_TO_ADVANCE"
    invoice(-1, inv)
    _login(client, "limin")
    req = submitted.json()["approval_request"]["id"]
    result = client.post(f"/api/v1/ledger/approvals/{req}/approve", json={})
    assert result.status_code == 409 and result.json()["code"] == "INVOICE_NET_EXCEEDED"


def test_employee_payment_and_reversal(reimbursement):
    client, eid, _, invoice, claim = reimbursement
    submitted = claim(invoice(100), 100)
    assert submitted.is_success, submitted.text
    req = submitted.json()["approval_request"]["id"]
    _login(client, "limin")
    result = client.post(f"/api/v1/ledger/approvals/{req}/approve", json={})
    assert result.is_success, result.text
    _login(client, "jinfenghua")

    def advance():
        return client.get(f"/api/v1/treasury/personal-advances?entity_id={eid}").json()[0]

    item = advance()["employee_subledger_item_id"]

    def pay(amount):
        res = client.post(f"/api/v1/ledger/subledger-items/{item}/settle", json={
            "settlement_date": "2026-01-15", "settled_orig_amount": str(amount), "settlement_rate": "1"})
        assert res.status_code == 201, res.text
        return res.json()["journal_entry_id"]

    pay(40)
    assert advance()["status"] == "posted"
    journal = pay(60)
    assert advance()["status"] == "settled"
    url = f"/api/v1/ledger/journals/{journal}/reverse"
    payload = {"reversal_date": "2026-01-15", "reason": "付款录错冲销"}
    reversal = client.post(url, json=payload)
    assert reversal.status_code == 201, reversal.text
    assert advance()["status"] == "posted"
    records = client.get(f"/api/v1/ledger/settlements?subledger_item_id={item}").json()
    assert [r["journal_status"] for r in records] == ["reversed", "posted"]
    assert client.post(url, json=payload).status_code == 409
    pay(60)
    assert advance()["status"] == "settled"


def test_mixed_employee_claims(stage3_client):
    from test_project_invoice_claim import _setup, _invoice, _allocate

    c, _ = stage3_client
    _login(c, "jinfenghua")
    token = secrets.token_hex(4)
    base = "/api/v1/projects/exhibitions"
    eid, lines, users = _setup(c, token)
    line = lines["exhibition"]
    project = c.post(base + "/projects", json={"entity_id": eid, "name": "分摊" + token}).json()
    pid = project["id"]
    inv = _invoice(c, eid, token + "INV")
    alloc = _allocate(c, inv, [{"business_line_id": line, "net": "100", "tax": "13"}])["allocations"][0]
    res = c.post("/api/v1/business-bridge/project/claims", json={"entity_id": eid, "business_line_id": line,
                 "target_id": project["target_id"], "allocation_ids": [alloc["id"]], "reason": "会议领票"})
    claim = res.json()["invoices"][0]["claim_id"]
    expense = c.post(base + "/expenses", json={"project_id": pid, "amount": "113",
                     "incurred_on": "2026-12-09", "description": "场租"}).json()[0]["id"]
    url = base + f"/expenses/{expense}"
    link = c.put(url + "/references", json={"claim_id": claim})
    assert link.is_success, link.text
    payers = [("limin", "50.00"), ("chenhang", "63.00")]
    data = {"splits": [dict(payer_type="employee", payer_user_id=users[name],
                            amount=amt, reimbursement_intent="pending") for name, amt in payers]}
    res = c.put(url + "/payer-splits", json=data)
    assert res.is_success, res.text
    approvals = []
    for name, amt in payers:
        emp = c.post("/api/v1/foundation/parties", json=dict(entity_id=eid, code=name + token,
                     name=name + token, party_roles=["employee"])).json()["id"]
        bind = c.put(f"/api/v1/foundation/parties/{emp}/employee", json={"username": name})
        assert bind.is_success, bind.text
        options = f"/api/v1/treasury/invoices/input?entity_id={eid}&only_available_for_advance=true&employee_party_id={emp}"
        assert [r["advance_amount"] for r in c.get(options).json()] == [amt]
        item = dict(invoice_id=inv, claim_mode="expense", amount="49", project_id=pid, business_line_id=line)
        form = dict(entity_id=eid, employee_party_id=emp, claim_date="2026-12-10", items=[item])
        api = "/api/v1/treasury/personal-advances"
        assert c.post(api, json=form).status_code == 409
        item["amount"] = amt
        result = c.post(api, json=form)
        assert result.is_success, result.text
        approvals.append(result.json()["approval_request"]["id"])
        assert c.get(options).json() == []
        assert c.post(api, json=form).status_code == 409
        assert c.put(url + "/payer-splits", json=data).status_code == 409
    _login(c, "limin")
    for req in approvals:
        result = c.post(f"/api/v1/ledger/approvals/{req}/approve", json={})
        assert result.is_success, result.text


def test_purchase_payment_does_not_count_same_bank_settlement_twice(reimbursement, stage3_client):
    from test_bank_tx_accounting_modes import _import_bank_rows, _claim, _tx
    from app.modules.coffee.models import PurchaseSource

    c, eid, emp, invoice, claim = reimbursement
    _, factory = stage3_client
    submitted = claim(invoice(100), 100).json()
    req = submitted["approval_request"]["id"]
    _login(c, "limin")
    assert c.post(f"/api/v1/ledger/approvals/{req}/approve", json={}).is_success
    _login(c, "jinfenghua")
    advance = c.get(f"/api/v1/treasury/personal-advances?entity_id={eid}").json()[0]
    key = secrets.token_hex(6)
    tx = _import_bank_rows(c, eid, key, [(key, "A" + key, "支出", "100.00", "员工报销", "")],
                           tx_date="2026-01-20")[key]
    with factory() as db:
        source = PurchaseSource(entity_id=eid, platform_code="pdd", platform_order_no=key, paid_amount=150,
                                created_by=next(u["id"] for u in c.get("/api/v1/foundation/users").json()
                                                if u["username"] == "jinfenghua"))
        db.add(source)
        db.commit()
        url = f"/api/v1/coffee/purchase-sources/{source.id}"

    def payment():
        return c.get(url + "/finance-reconciliation").json()["summary"]["payment_status"]

    def link(kind, target, amount):
        return c.post(url + "/finance-links", json=dict(link_kind=kind, target_id=target, linked_amount=amount))

    from app.modules.treasury.models import BankTransaction
    with factory() as db:
        db.get(BankTransaction, tx["id"]).claim_status = "ignored"
        db.commit()
    assert link("bank_tx", tx["id"], "100").status_code == 404
    request = dict(link_kind="bank_tx", target_id=tx["id"], reference_reason="误点忽略，先留档")
    ref = c.post(url + "/finance-links", json=request)
    assert ref.is_success, ref.text
    assert float(ref.json()["linked_amount"]) == 0 and payment() == "unlinked"
    assert _tx(c, eid, tx["id"])["claim_status"] == "ignored"
    restore = c.post(url + "/finance-links", json={**request, "restore_ignored": True})
    assert restore.is_success, restore.text
    assert _tx(c, eid, tx["id"])["claim_status"] == "unclaimed"
    assert payment() == "unlinked"
    assert link("bank_tx", tx["id"], "101").status_code == 409
    assert link("bank_tx", tx["id"], "100").is_success
    assert payment() == "unpaid"
    assert link("personal_advance", advance["id"], "100").is_success
    res = _claim(c, tx["id"], {"accounting_mode": "subledger",
                              "subledger_item_id": advance["employee_subledger_item_id"]})
    assert res.is_success, res.text
    assert payment() == "unpaid"
    _login(c, "limin")
    req = res.json()["approval_request_id"]
    approved = c.post(f"/api/v1/ledger/approvals/{req}/approve", json={})
    assert approved.is_success, approved.text
    assert payment() == "partial"
    _login(c, "jinfenghua")
    journal = _tx(c, eid, tx["id"])["journal_entry_id"]
    res = c.post(f"/api/v1/ledger/journals/{journal}/reverse",
                 json={"reversal_date": "2026-01-21", "reason": "核销错误"})
    assert res.is_success, res.text
    assert payment() == "unpaid"
    restored = _tx(c, eid, tx["id"])
    assert restored["claim_status"] == "unclaimed"
    assert restored["party_id"] == tx["party_id"]
    retry = _claim(c, tx["id"], {"accounting_mode": "subledger",
                                "subledger_item_id": advance["employee_subledger_item_id"]})
    assert retry.is_success, retry.text


def test_link_checks_both_invoice_and_payable_limits(reimbursement):
    c, eid, _, invoice, _ = reimbursement
    first, second = invoice(100), invoice(60)
    invoice(-20, first)
    supplier = c.get(f"/api/v1/treasury/invoices/input?entity_id={eid}").json()[0]["party_id"]
    ap = c.post("/api/v1/ledger/subledger-items", json=dict(
        entity_id=eid, party_id=supplier, doc_date="2026-01-10", item_type="ap",
        currency_code="CNY", exchange_rate="1", orig_amount="100", auto_post_journal=True))
    assert ap.is_success, ap.text

    def link(inv, amt):
        return c.post(f"/api/v1/treasury/invoices/{inv}/link-subledger", json={
            "subledger_item_id": ap.json()["id"], "linked_amount": str(amt)})

    assert link(first, 81).json()["code"] == "OVER_LINK_BLOCKED"
    assert link(first, 80).is_success
    assert link(second, 21).json()["code"] == "SUBLEDGER_OVER_LINK"
    assert link(second, 20).is_success
