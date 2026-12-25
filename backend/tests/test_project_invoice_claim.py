"""Finance allocates a business line, the project claims pool invoices into a meeting.

Covers the agreed rules: one invoice one archive, unclaimed invoices stay in the pool,
claiming is a business link only and never posts to the ledger.
"""
import secrets
from test_stage2_l2 import stage2_client, _login

BASE = "/api/v1/business-bridge"


def _setup(c, token):
    e = c.post("/api/v1/foundation/entities", json={
        "code": "CL" + token, "name": "领取测试" + token,
        "taxpayer_type": "general", "base_currency": "CNY"})
    assert e.status_code == 201, e.text
    eid = e.json()["id"]
    p = c.post("/api/v1/ledger/periods", json={"entity_id": eid, "period_ym": "2026-12", "is_opening": True})
    assert p.status_code == 201, p.text
    lines = {x["code"]: x["id"] for x in c.get("/api/v1/foundation/business-lines").json()}
    users = {x["username"]: x["id"] for x in c.get("/api/v1/foundation/users").json()}
    return eid, lines, users


def _invoice(c, eid, no, net="100", tax="13"):
    r = c.post("/api/v1/treasury/invoices/input", json={
        "entity_id": eid, "invoice_no": no, "issue_date": "2026-12-08",
        "counterparty_name": "样例往来",
        "lines": [{"item_name": "样例", "amount_excl_tax": net, "tax_amount": tax, "tax_rate": "0.13"}]})
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


def _allocate(c, iid, splits, reason="财务分配"):
    r = c.put(BASE + f"/finance/invoices/{iid}/allocations", json={"version": 0, "reason": reason, "splits": splits})
    assert r.status_code == 200, r.text
    return r.json()


def test_claim_directly_to_project_with_cost_account(stage2_client):
    c, _ = stage2_client
    _login(c, "jinfenghua")
    token = secrets.token_hex(4)
    eid, lines, _ = _setup(c, token)
    line = lines["exhibition"]
    project_response = c.post("/api/v1/projects/exhibitions/projects", json={"entity_id": eid, "name": "项目领票 " + token})
    assert project_response.status_code == 200, project_response.text
    project = project_response.json()
    invoice_id = _invoice(c, eid, "DIRECT" + token)
    allocation = _allocate(c, invoice_id, [{"business_line_id": line, "net": "100", "tax": "13"}])["allocations"][0]["id"]
    accounts = {row["code"]: row["id"] for row in c.get("/api/v1/ledger/accounts").json()}
    payload = {"entity_id": eid, "business_line_id": line, "target_id": project["target_id"], "allocation_ids": [allocation], "account_id": accounts["400201"]}
    wrong = c.post(BASE + "/project/contract-claims", json={**payload, "account_id": accounts["6001"]})
    assert wrong.status_code == 422 and wrong.json()["code"] == "INVOICE_ACCOUNT_INVALID"
    assert c.get(BASE + "/finance/invoices/" + str(invoice_id)).json()["claim_status"] == "available"
    result = c.post(BASE + "/project/contract-claims", json=payload)
    assert result.status_code == 200, result.text
    assert result.json()["claimed"] == 1
    rows = c.get("/api/v1/projects/exhibitions/projects/" + str(project["id"]) + "/invoices").json()
    assert len(rows) == 1 and rows[0]["invoice_id"] == invoice_id
    assert rows[0]["contract_id"] is None and rows[0]["account_code"] == "400201"
    journals = c.get("/api/v1/ledger/journals", params={"entity_id": eid})
    assert journals.status_code == 200 and journals.json() == []


def test_claim_target_can_be_corrected_without_losing_history_or_account(stage2_client):
    c, _ = stage2_client
    _login(c, "jinfenghua")
    token = secrets.token_hex(4)
    eid, lines, _ = _setup(c, token)
    line = lines["exhibition"]
    first = c.post("/api/v1/projects/exhibitions/projects", json={"entity_id": eid, "name": "误领项目 " + token}).json()
    second = c.post("/api/v1/projects/exhibitions/projects", json={"entity_id": eid, "name": "正确项目 " + token}).json()
    invoice_id = _invoice(c, eid, "MOVE" + token)
    allocation = _allocate(c, invoice_id, [{"business_line_id": line, "net": "100", "tax": "13"}])["allocations"][0]["id"]
    accounts = {row["code"]: row["id"] for row in c.get("/api/v1/ledger/accounts").json()}
    claim = c.post(BASE + "/project/contract-claims", json={
        "entity_id": eid, "business_line_id": line, "target_id": first["target_id"],
        "allocation_ids": [allocation], "account_id": accounts["400201"]})
    assert claim.status_code == 200, claim.text
    old_claim_id = claim.json()["invoices"][0]["claim_id"]

    moved = c.post(BASE + f"/project/claims/{old_claim_id}/target", json={
        "target_id": second["target_id"], "account_id": accounts["400201"],
        "reason": "误选了项目，改到正确项目"})
    assert moved.status_code == 200, moved.text
    pool = c.get(BASE + "/project/inbox", params={"entity_id": eid, "business_line_id": line, "claim": "claimed"}).json()
    row = next(item for item in pool if item["invoice_id"] == invoice_id)
    assert row["claim_status"] == "claimed" and row["claim_targets"][0]["target_id"] == second["target_id"]
    history = c.get(BASE + "/project/claims/history", params={"allocation_id": allocation}).json()["items"]
    assert len(history) == 2 and {item["target_id"] for item in history} == {first["target_id"], second["target_id"]}
    assert next(item for item in history if item["id"] == old_claim_id)["active"] is False
    new_claim_id = next(item["id"] for item in history if item["active"])
    new_project_invoices = c.get(f"/api/v1/projects/exhibitions/projects/{second['id']}/invoices").json()
    assert len(new_project_invoices) == 1 and new_project_invoices[0]["claim_id"] == new_claim_id
    assert new_project_invoices[0]["account_code"] == "400201"
    assert c.get(f"/api/v1/projects/exhibitions/projects/{first['id']}/invoices").json() == []


def test_claim_edit_updates_person_and_account_in_same_target(stage2_client):
    c, _ = stage2_client
    _login(c, "jinfenghua")
    token = secrets.token_hex(4)
    eid, lines, users = _setup(c, token)
    line = lines["exhibition"]
    project = c.post("/api/v1/projects/exhibitions/projects", json={"entity_id": eid, "name": "修改领取 " + token}).json()
    invoice_id = _invoice(c, eid, "EDIT" + token)
    allocation = _allocate(c, invoice_id, [{"business_line_id": line, "net": "100", "tax": "13"}])["allocations"][0]["id"]
    accounts = {row["code"]: row["id"] for row in c.get("/api/v1/ledger/accounts").json()}
    claim = c.post(BASE + "/project/contract-claims", json={
        "entity_id": eid, "business_line_id": line, "target_id": project["target_id"],
        "allocation_ids": [allocation], "account_id": accounts["400201"]})
    assert claim.status_code == 200, claim.text
    claim_id = claim.json()["invoices"][0]["claim_id"]

    changed = c.post(BASE + f"/project/claims/{claim_id}/target", json={
        "target_id": project["target_id"], "account_id": accounts["400203"],
        "payer_type": "employee", "payer_user_id": users["linyue"], "reimbursement_intent": "pending"})
    assert changed.status_code == 200, changed.text
    row = next(item for item in c.get(BASE + "/project/inbox", params={
        "entity_id": eid, "business_line_id": line, "claim": "claimed"}).json() if item["invoice_id"] == invoice_id)
    target = row["claim_targets"][0]
    assert target["target_id"] == project["target_id"] and target["claim_id"] == claim_id
    assert target["account_id"] == accounts["400203"]
    assert target["payer_type"] == "employee" and target["payer_user_id"] == users["linyue"]
    assert target["reimbursement_intent"] == "pending"
    history = c.get(BASE + "/project/claims/history", params={"allocation_id": allocation}).json()["items"]
    assert len(history) == 1 and history[0]["active"] is True


def test_claim_personal_advance_records_person_and_intent(stage2_client):
    c, _ = stage2_client
    _login(c, "jinfenghua")
    token = secrets.token_hex(4)
    eid, lines, users = _setup(c, token)
    line = lines["exhibition"]
    project = c.post("/api/v1/projects/exhibitions/projects", json={"entity_id": eid, "name": "个人垫付 " + token}).json()
    c.put(BASE + "/admin/memberships", json={"user_id": users["linyue"], "entity_id": eid,
        "business_line_id": line, "can_classify": True})
    invoice_id = _invoice(c, eid, "PERSONAL" + token)
    allocation = _allocate(c, invoice_id, [{"business_line_id": line, "net": "100", "tax": "13"}])["allocations"][0]["id"]
    target_id = project["target_id"]
    payers = c.get(BASE + f"/project/targets/{target_id}/expense-payers", params={"entity_id": eid, "business_line_id": line})
    assert payers.status_code == 200 and users["linyue"] in {p["id"] for p in payers.json()}
    accounts = {row["code"]: row["id"] for row in c.get("/api/v1/ledger/accounts").json()}
    payload = {"entity_id": eid, "business_line_id": line, "target_id": target_id,
        "allocation_ids": [allocation], "account_id": accounts["400201"],
        "payer_type": "employee", "payer_user_id": users["linyue"], "reimbursement_intent": "pending"}
    missing_person = c.post(BASE + "/project/contract-claims", json={**payload, "payer_user_id": None})
    assert missing_person.status_code == 422
    invalid_person = c.post(BASE + "/project/contract-claims", json={**payload, "payer_user_id": 999999999})
    assert invalid_person.status_code == 422
    assert c.get(BASE + "/project/inbox", params={"entity_id": eid, "business_line_id": line}).json()[0]["claim_status"] == "unclaimed"
    claim = c.post(BASE + "/project/contract-claims", json=payload)
    assert claim.status_code == 200, claim.text
    inbox_rows = c.get(BASE + "/project/inbox", params={
        "entity_id": eid, "business_line_id": line, "claim": "claimed"}).json()
    claim_view = next(item["claim_targets"][0] for item in inbox_rows if item["invoice_id"] == invoice_id)
    assert claim_view["payer_user_name"]
    assert claim_view["payer_type"] == "employee" and claim_view["reimbursement_intent"] == "pending"
    rows = c.get("/api/v1/projects/exhibitions/projects/" + str(project["id"]) + "/invoices").json()
    assert rows[0]["payer_type"] == "employee" and rows[0]["payer_user_id"] == users["linyue"]
    assert rows[0]["payer_user_name"] and rows[0]["reimbursement_intent"] == "pending"
    expenses = c.post(f"/api/v1/projects/exhibitions/projects/{project['id']}/invoices/{rows[0]['claim_id']}/register-expense",
        json={"category":"travel"})
    assert expenses.status_code == 200, expenses.text
    expense = next(row for row in expenses.json() if row["description"].startswith("发票 PERSONAL"))
    assert expense["amount"] == "113.0000" and expense["payer_type"] == "employee"
    assert expense["payer_user_id"] == users["linyue"] and expense["reimbursement_status"] == "pending"
    repeated = c.post(f"/api/v1/projects/exhibitions/projects/{project['id']}/invoices/{rows[0]['claim_id']}/register-expense",
        json={"category":"travel"})
    assert repeated.status_code == 200 and len(repeated.json()) == 1
    rows = c.get("/api/v1/projects/exhibitions/projects/" + str(project["id"]) + "/invoices").json()
    assert rows[0]["expense_id"] == expense["id"]
    assert c.get("/api/v1/ledger/journals", params={"entity_id": eid}).json() == []


def test_edit_invoice_link_preserves_account_when_omitted(stage2_client):
    c, _ = stage2_client
    _login(c, "jinfenghua")
    token = secrets.token_hex(4)
    eid, lines, _ = _setup(c, token)
    line = lines["exhibition"]
    project = c.post("/api/v1/projects/exhibitions/projects", json={"entity_id": eid, "name": "保留科目 " + token}).json()
    invoice_id = _invoice(c, eid, "ACCOUNT" + token)
    allocation = _allocate(c, invoice_id, [{"business_line_id": line, "net": "100", "tax": "13"}])["allocations"][0]["id"]
    accounts = {row["code"]: row["id"] for row in c.get("/api/v1/ledger/accounts").json()}
    claim = c.post(BASE + "/project/contract-claims", json={"entity_id": eid, "business_line_id": line,
        "target_id": project["target_id"], "allocation_ids": [allocation], "account_id": accounts["400201"]})
    assert claim.status_code == 200, claim.text
    claim_id = claim.json()["invoices"][0]["claim_id"]
    edit = c.put(f"/api/v1/projects/exhibitions/projects/{project['id']}/invoices/{claim_id}", json={"note":"编辑说明"})
    assert edit.status_code == 200, edit.text
    rows = c.get("/api/v1/projects/exhibitions/projects/" + str(project["id"]) + "/invoices").json()
    assert rows[0]["account_code"] == "400201"


def test_claim_flow(stage2_client):
    c, _ = stage2_client
    _login(c, "jinfenghua")
    token = secrets.token_hex(4)
    eid, lines, users = _setup(c, token)
    ex = lines["exhibition"]

    a = _invoice(c, eid, token + "A", "100", "13")
    b = _invoice(c, eid, token + "B", "200", "26")
    _allocate(c, a, [{"business_line_id": ex, "net": "100", "tax": "13"}])
    _allocate(c, b, [{"business_line_id": ex, "net": "200", "tax": "26"}])

    m = c.put(BASE + "/admin/memberships", json={
        "user_id": users["linyue"], "entity_id": eid, "business_line_id": ex, "can_classify": True})
    assert m.status_code == 200, m.text
    _login(c, "linyue")
    q = {"entity_id": eid, "business_line_id": ex}

    pool = c.get(BASE + "/project/inbox", params={**q, "claim": "unclaimed"})
    assert pool.status_code == 200, pool.text
    rows = pool.json()
    assert len(rows) == 2
    assert all(r["claim_status"] == "unclaimed" and r["claim_targets"] == [] for r in rows)
    assert not any("total" in r for r in rows), "项目侧不得看到整票金额"
    picked = [r["id"] for r in rows]

    t = c.post(BASE + "/project/targets", json={
        **q, "code": "ZH-" + token, "name": "公立医院高质量发展", "kind": "meeting"})
    assert t.status_code == 201, t.text
    tid = t.json()["id"]

    claim = c.post(BASE + "/project/claims", json={
        **q, "target_id": tid, "allocation_ids": picked, "reason": "会议归集"})
    assert claim.status_code == 200, claim.text
    body = claim.json()
    assert body["claimed"] == 2 and body["skipped"] == 0
    assert body["claimed_net"] == "300.0000" and body["claimed_tax"] == "39.0000"

    # The pool no longer offers them, and the meeting archive holds exactly the claimed amounts.
    assert c.get(BASE + "/project/inbox", params={**q, "claim": "unclaimed"}).json() == []
    claimed_pool = c.get(BASE + "/project/inbox", params={**q, "claim": "claimed"}).json()
    assert len(claimed_pool) == 2
    assert all(r["claim_status"] == "claimed" and r["claim_targets"][0]["code"] == "ZH-" + token for r in claimed_pool)

    arch = c.get(BASE + "/project/archive", params={**q, "target_id": tid})
    assert arch.status_code == 200, arch.text
    assert arch.json()["count"] == 2
    assert arch.json()["total_net"] == "300.0000" and arch.json()["total_tax"] == "39.0000"

    listed = c.get(BASE + "/project/targets", params=q).json()
    me = next(x for x in listed if x["id"] == tid)
    assert me["claimed_count"] == 2 and me["claimed_net"] == "300.0000"


def test_claim_is_idempotent_and_exclusive(stage2_client):
    c, _ = stage2_client
    _login(c, "jinfenghua")
    token = secrets.token_hex(4)
    eid, lines, users = _setup(c, token)
    ex = lines["exhibition"]

    iid = _invoice(c, eid, token + "X")
    _allocate(c, iid, [{"business_line_id": ex, "net": "100", "tax": "13"}])
    _login(c, "jinfenghua")
    q = {"entity_id": eid, "business_line_id": ex}
    rows = c.get(BASE + "/project/inbox", params=q).json()
    aid = rows[0]["id"]

    t1 = c.post(BASE + "/project/targets", json={**q, "code": "ZH-" + token + "-1", "name": "会议一", "kind": "meeting"}).json()["id"]
    t2 = c.post(BASE + "/project/targets", json={**q, "code": "ZH-" + token + "-2", "name": "会议二", "kind": "meeting"}).json()["id"]

    first = c.post(BASE + "/project/claims", json={**q, "target_id": t1, "allocation_ids": [aid], "reason": "归集"})
    assert first.status_code == 200, first.text

    # Same meeting again: a no-op, not an error.
    again = c.post(BASE + "/project/claims", json={**q, "target_id": t1, "allocation_ids": [aid], "reason": "重复提交"})
    assert again.status_code == 200, again.text
    assert again.json()["claimed"] == 0 and again.json()["skipped"] == 1

    # Another meeting: hard refusal, rule 4 (one invoice, one archive).
    other = c.post(BASE + "/project/claims", json={**q, "target_id": t2, "allocation_ids": [aid], "reason": "抢占"})
    assert other.status_code == 409, other.text
    assert other.json()["code"] == "ALREADY_CLAIMED"
    assert c.get(BASE + "/project/archive", params={**q, "target_id": t2}).json()["count"] == 0


def test_claim_rejects_cross_scope_and_unknown(stage2_client):
    c, _ = stage2_client
    _login(c, "jinfenghua")
    token = secrets.token_hex(4)
    eid, lines, users = _setup(c, token)
    ex, cof = lines["exhibition"], lines["coffee"]

    iid = _invoice(c, eid, token + "S")
    _allocate(c, iid, [{"business_line_id": cof, "net": "100", "tax": "13"}])
    q = {"entity_id": eid, "business_line_id": ex}
    cof_rows = c.get(BASE + "/project/inbox", params={"entity_id": eid, "business_line_id": cof}).json()
    aid = cof_rows[0]["id"]

    tid = c.post(BASE + "/project/targets", json={**q, "code": "ZH-" + token, "name": "会议", "kind": "meeting"}).json()["id"]
    # A coffee allocation must not be claimable by the exhibition pool.
    r = c.post(BASE + "/project/claims", json={**q, "target_id": tid, "allocation_ids": [aid], "reason": "越界"})
    assert r.status_code in (404, 409), r.text

    # Unknown allocation ids fail loudly instead of silently dropping.
    r = c.post(BASE + "/project/claims", json={**q, "target_id": tid, "allocation_ids": [999999999], "reason": "无效"})
    assert r.status_code == 404, r.text
    assert r.json()["code"] == "ALLOC_NOT_FOUND"

    # A target that belongs to another business line is refused.
    other = c.post(BASE + "/project/targets", json={"entity_id": eid, "business_line_id": cof, "code": "ZH-" + token + "-C", "name": "咖啡会议", "kind": "meeting"}).json()["id"]
    pick = c.get(BASE + "/project/inbox", params={**q, "claim": "unclaimed"}).json()
    if pick:
        r = c.post(BASE + "/project/claims", json={**q, "target_id": other, "allocation_ids": [pick[0]["id"]], "reason": "错目标"})
        assert r.status_code == 422 and r.json()["code"] == "TARGET_SCOPE"


def test_scope_permission_required_for_claim(stage2_client):
    c, _ = stage2_client
    _login(c, "jinfenghua")
    token = secrets.token_hex(4)
    eid, lines, users = _setup(c, token)
    ex = lines["exhibition"]
    iid = _invoice(c, eid, token + "P")
    _allocate(c, iid, [{"business_line_id": ex, "net": "100", "tax": "13"}])
    q = {"entity_id": eid, "business_line_id": ex}
    api = {"entity_id": eid, "business_line_id": ex}
    aid = c.get(BASE + "/project/inbox", params=api).json()[0]["id"]
    tid = c.post(BASE + "/project/targets", json={**q, "code": "ZH-" + token, "name": "会议", "kind": "meeting"}).json()["id"]

    # linyue has no membership yet: the pool itself is closed to her.
    _login(c, "linyue")
    assert c.get(BASE + "/project/inbox", params=api).status_code == 403
    r = c.post(BASE + "/project/claims", json={**api, "target_id": tid, "allocation_ids": [aid], "reason": "越权"})
    assert r.status_code == 403, r.text

    # Read-only membership can see the pool but must not claim.
    _login(c, "jinfenghua")
    c.put(BASE + "/admin/memberships", json={"user_id": users["linyue"], "entity_id": eid, "business_line_id": ex, "can_classify": False})
    _login(c, "linyue")
    assert c.get(BASE + "/project/inbox", params=api).status_code == 200
    r = c.post(BASE + "/project/claims", json={**api, "target_id": tid, "allocation_ids": [aid], "reason": "只读"})
    assert r.status_code == 403, r.text


def test_finance_cannot_rewrite_a_claimed_allocation(stage2_client):
    c, _ = stage2_client
    _login(c, "jinfenghua")
    token = secrets.token_hex(4)
    eid, lines, users = _setup(c, token)
    ex, cof = lines["exhibition"], lines["coffee"]
    iid = _invoice(c, eid, token + "F")
    view = _allocate(c, iid, [{"business_line_id": ex, "net": "100", "tax": "13"}])
    q = {"entity_id": eid, "business_line_id": ex}
    aid = c.get(BASE + "/project/inbox", params=q).json()[0]["id"]
    tid = c.post(BASE + "/project/targets", json={**q, "code": "ZH-" + token, "name": "会议", "kind": "meeting"}).json()["id"]
    assert c.post(BASE + "/project/claims", json={**q, "target_id": tid, "allocation_ids": [aid], "reason": "归集"}).status_code == 200

    # Finance must ask the project to revoke first; allocation is now protected.
    version = c.get(BASE + f"/finance/invoices/{iid}").json()["version"]
    r = c.put(BASE + f"/finance/invoices/{iid}/allocations", json={
        "version": version, "reason": "改派", "splits": [{"business_line_id": cof, "net": "100", "tax": "13"}]})
    assert r.status_code == 409, r.text
    assert r.json()["code"] == "CLASSIFIED"


def test_finance_list_exposes_claim_status(stage2_client):
    c, _ = stage2_client
    _login(c, "jinfenghua")
    token = secrets.token_hex(4)
    eid, lines, users = _setup(c, token)
    ex = lines["exhibition"]
    iid = _invoice(c, eid, token + "L")
    _allocate(c, iid, [{"business_line_id": ex, "net": "100", "tax": "13"}])

    detail = c.get(BASE + f"/finance/invoices/{iid}").json()
    assert detail["allocations"][0]["claim_status"] == "unclaimed"
    q = {"entity_id": eid, "business_line_id": ex}
    aid = c.get(BASE + "/project/inbox", params=q).json()[0]["id"]
    tid = c.post(BASE + "/project/targets", json={**q, "code": "ZH-" + token, "name": "会议", "kind": "meeting"}).json()["id"]
    c.post(BASE + "/project/claims", json={**q, "target_id": tid, "allocation_ids": [aid], "reason": "归集"})

    detail = c.get(BASE + f"/finance/invoices/{iid}").json()
    alloc_row = detail["allocations"][0]
    assert alloc_row["claim_status"] == "claimed"
    assert alloc_row["claim_targets"][0]["code"] == "ZH-" + token


def test_treasury_shortcuts_share_authoritative_pool(stage2_client):
    c, _ = stage2_client
    _login(c, "jinfenghua")
    token = secrets.token_hex(4)
    eid, lines, _ = _setup(c, token)
    ex, coffee = lines["exhibition"], lines["coffee"]
    iid = _invoice(c, eid, token + "W")
    q = {"entity_id": eid, "business_line_id": ex, "claim": "unclaimed"}
    r = c.patch(f"/api/v1/treasury/invoices/{iid}/business-line", json={"business_line_id": ex})
    assert r.status_code == 200, r.text
    pool = c.get(BASE + "/project/inbox", params=q).json()
    assert len(pool) == 1 and pool[0]["invoice_id"] == iid
    f = c.get(BASE + f"/finance/invoices/{iid}").json()
    assert f["assignment_status"] == "assigned"
    assert f["legacy_business_line_id"] == ex
    r = c.post("/api/v1/treasury/invoices/business-line/batch", json={
        "invoice_ids":[iid], "business_line_id": coffee})
    assert r.status_code == 200, r.text
    assert c.get(BASE + "/project/inbox", params=q).json() == []
    assert len(c.get(BASE + "/project/inbox", params={**q, "business_line_id":coffee}).json()) == 1
    r = c.patch(f"/api/v1/treasury/invoices/{iid}/business-line", json={"business_line_id":None})
    assert r.status_code == 200, r.text
    assert c.get(BASE + f"/finance/invoices/{iid}").json()["assignment_status"] == "unassigned"


def test_shortcut_cannot_flatten_split(stage2_client):
    c, _ = stage2_client
    _login(c,"jinfenghua")
    token = secrets.token_hex(4)
    eid, lines, _ = _setup(c,token)
    iid = _invoice(c,eid,token+"S")
    _allocate(c,iid,[
        {"business_line_id":lines["exhibition"],"net":"60","tax":"8"},
        {"business_line_id":lines["coffee"],"net":"40","tax":"5"}])
    r=c.patch(f"/api/v1/treasury/invoices/{iid}/business-line",json={"business_line_id":lines["coffee"]})
    assert r.status_code==409,r.text
    f=c.get(BASE+f"/finance/invoices/{iid}").json()
    assert len(f["allocations"])==2
    assert f["legacy_business_line_id"] is None


def test_exhibition_contract_cannot_be_independent_target(stage2_client):
    c, _ = stage2_client
    _login(c,"jinfenghua")
    token=secrets.token_hex(4)
    eid,lines,_=_setup(c,token)
    r=c.post(BASE+"/project/targets",json={"entity_id":eid,"business_line_id":lines["exhibition"],
        "code":"CT-"+token,"name":"独立合同","kind":"contract"})
    assert r.status_code==422,r.text
def test_desk_assignment(stage2_client):
    c, factory = stage2_client
    _login(c, "jinfenghua")
    token = secrets.token_hex(4)
    eid, lines, _ = _setup(c, token)
    line = lines["exhibition"]
    meeting = c.post("/api/v1/projects/exhibitions/projects", json={"entity_id":eid, "name":"测试会议"+token, "city":"杭州", "venue":"西湖会场"}).json()
    iid = _invoice(c, eid, "DESK"+token)
    url = BASE + f"/finance/invoices/{iid}"
    options = c.get(url+"/meetings", params={"business_line_id":line})
    assert options.status_code == 200 and meeting["target_id"] in [x["value"] for x in options.json()], options.text
    option = next(x for x in options.json() if x["value"] == meeting["target_id"])
    assert "杭州" in option["label"] and "西湖会场" in option["label"]
    accounts = {a["code"]:a["id"] for a in c.get("/api/v1/ledger/accounts").json()}
    data = dict(version=0, target_id=meeting["target_id"], business_line_id=line, account_id=accounts["400201"])
    assert c.put(url+"/assignment", json={**data,"account_id":accounts["6001"]}).status_code == 422
    assert not c.get(url).json()["allocations"]
    result = c.put(url+"/assignment", json=data)
    assert result.status_code == 200, result.text
    doc = c.get(url).json()
    claim, = doc["allocations"][0]["claim_targets"]
    assert claim["account_id"] == data["account_id"] and claim["target_id"] == data["target_id"]
    assert c.put(url+"/assignment", json=data).status_code == 409
    from app.modules.treasury.models import Invoice
    with factory() as db:
        db.get(Invoice, iid).tax_status = "non_deductible"
        db.commit()
    party = c.post("/api/v1/foundation/parties",json={"entity_id":eid,"name":"样例往来","code":"P"+token,
        "party_roles":["supplier"],"default_currency":"CNY"}).json()
    opts = dict(version=doc["version"], party_id=party["id"], account_id=data["account_id"], confirm=False)
    response = c.post(url+"/draft", json=opts)
    assert response.status_code == 200, response.text
    preview = response.json()["preview"]
    assert preview["lines"][0]["project_id"] == meeting["id"]
    assert preview["lines"][0]["account_id"] == data["account_id"]
    created = c.post(url+"/draft",json={**opts,"confirm":True,"preview":preview})
    assert created.status_code == 200 and created.json()["status"] == "draft", created.text
    assert c.put(url+"/assignment",json={**data,"version":doc["version"]}).status_code == 409

    ref = f"/api/v1/projects/exhibitions/projects/{meeting['id']}/invoices/{claim['claim_id']}"
    assert c.put(ref, json={"account_id": data["account_id"]}).status_code == 409
    assert c.delete(ref).status_code == 409
    assert c.patch("/api/v1/treasury/account-selection",
                   json={"kind":"invoice","ids":[iid],"account_id":None}).status_code == 409
