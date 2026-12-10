"""Conference project contract hierarchy and invoice purpose association."""
from __future__ import annotations
import secrets
from test_stage2_l2 import stage2_client, _login
from test_exhibition_projects import BASE, BRIDGE, _setup, _contract_party

def _project(client, entity_id, name):
    response = client.post(BASE + "/projects", json={"entity_id": entity_id, "name": name + "-" + secrets.token_hex(3), "project_type": "meeting"})
    assert response.status_code == 200, response.text
    return response.json()

def _contract(client, pid, name, role, amount="10000", parent_id=None):
    entity_id = client.get(BASE + f"/projects/{pid}").json()["entity_id"]
    return client.post(BASE + f"/projects/{pid}/contracts", json={
        "name": name, "direction": "expense" if role == "expense" else "income",
        "party_id": _contract_party(client, entity_id),
        "contract_role": role, "parent_contract_id": parent_id, "gross_amount": amount, "budget_category": "other",
    })

def test_one_income_main_many_expense_contracts_and_amendments(stage2_client):
    client, _ = stage2_client
    _login(client, "jinfenghua")
    entity_id, _, _ = _setup(client)
    project = _project(client, entity_id, "公立医院高质量发展")
    pid = project["id"]
    main = _contract(client, pid, "上游会议服务合同", "income_main", "500000")
    assert main.status_code == 200, main.text
    main_row = next(row for row in main.json() if row["contract_role"] == "income_main")
    duplicate = _contract(client, pid, "第二份独立收入合同", "income_main", "10000")
    assert duplicate.status_code == 409 and duplicate.json()["code"] == "INCOME_MAIN_EXISTS"
    # 自关联校验必须在主合同产生补充协议之前验证，否则会先触发“合同类型已被引用”保护。
    self_parent = client.put(BASE + f"/contracts/{main_row['id']}", json={
        "contract_role": "income_amendment", "parent_contract_id": main_row["id"],
    })
    assert self_parent.status_code == 422
    assert self_parent.json()["code"] == "CONTRACT_PARENT_INVALID"
    amendment = _contract(client, pid, "上游合同补充协议一", "income_amendment", "20000", main_row["id"])
    assert amendment.status_code == 200, amendment.text
    amendment_row = next(row for row in amendment.json() if row["contract_role"] == "income_amendment")
    assert amendment_row["parent_contract_id"] == main_row["id"]
    assert amendment_row["parent_contract_no"] == main_row["contract_no"]
    assert _contract(client, pid, "酒店会场合同", "expense", "80000").status_code == 200
    assert _contract(client, pid, "物流合同", "expense", "12000").status_code == 200
    rows = client.get(BASE + f"/projects/{pid}/contracts").json()
    assert [row["contract_role"] for row in rows] == ["income_main", "income_amendment", "expense", "expense"]
    report = client.get(BASE + f"/projects/{pid}/operating-report")
    assert report.status_code == 200, report.text
    roles = [row["contract_role"] for row in report.json()["reconciliation"]["contracts"]]
    assert roles.count("income_main") == 1 and roles.count("income_amendment") == 1 and roles.count("expense") == 2
    no_income = _project(client, entity_id, "无收入主合同会议")
    blocked = client.put(BASE + f"/projects/{no_income['id']}", json={"status": "settled"})
    assert blocked.status_code == 409 and blocked.json()["code"] == "PROJECT_MAIN_INCOME_REQUIRED"

def test_income_amendment_must_reference_same_project_main(stage2_client):
    client, _ = stage2_client
    _login(client, "jinfenghua")
    entity_id, _, _ = _setup(client)
    first = _project(client, entity_id, "项目甲")
    second = _project(client, entity_id, "项目乙")
    main = _contract(client, first["id"], "项目甲上游合同", "income_main")
    assert main.status_code == 200, main.text
    main_id = next(row["id"] for row in main.json() if row["contract_role"] == "income_main")
    bad = _contract(client, second["id"], "跨项目补充协议", "income_amendment", parent_id=main_id)
    assert bad.status_code == 422 and bad.json()["code"] == "CONTRACT_PARENT_INVALID"

def test_input_invoice_can_link_to_project_expense_contract_or_expense_item(stage2_client):
    client, _ = stage2_client
    _login(client, "jinfenghua")
    entity_id, lines, _ = _setup(client)
    project = _project(client, entity_id, "会议发票归集")
    pid = project["id"]
    main = _contract(client, pid, "上游收入合同", "income_main", "500000")
    assert main.status_code == 200, main.text
    main_id = next(row["id"] for row in main.json() if row["contract_role"] == "income_main")
    expense_contract = _contract(client, pid, "酒店场地合同", "expense", "80000")
    assert expense_contract.status_code == 200, expense_contract.text
    expense_contract_id = next(row["id"] for row in expense_contract.json() if row["contract_role"] == "expense")
    suffix = secrets.token_hex(4)
    invoice = client.post("/api/v1/treasury/invoices/input", json={
        "entity_id": entity_id, "invoice_no": "MEET" + suffix, "issue_date": "2026-12-08",
        "counterparty_name": "酒店场地方",
        "lines": [{"item_name": "会议场地", "amount_excl_tax": "1000", "tax_amount": "60", "tax_rate": "0.06"}],
    })
    assert invoice.status_code in (200, 201), invoice.text
    invoice_id = invoice.json()["id"]
    allocated = client.put(BRIDGE + f"/finance/invoices/{invoice_id}/allocations", json={
        "version": 0, "reason": "会议取得发票",
        "splits": [{"business_line_id": lines["exhibition"], "net": "1000", "tax": "60"}],
    })
    assert allocated.status_code == 200, allocated.text
    inbox = client.get(BRIDGE + "/project/inbox", params={"entity_id": entity_id, "business_line_id": lines["exhibition"], "claim": "unclaimed"})
    assert inbox.status_code == 200, inbox.text
    row = next(item for item in inbox.json() if item["invoice_id"] == invoice_id)
    claimed = client.put(BRIDGE + f"/project/allocations/{row['id']}/classifications", json={
        "version": row["version"], "reason": "领取到会议",
        "splits": [{"target_id": project["target_id"], "net": "1000", "tax": "60"}],
    })
    assert claimed.status_code == 200, claimed.text
    claim_id = client.get(BASE + f"/projects/{pid}/invoices").json()[0]["claim_id"]
    wrong = client.put(BASE + f"/projects/{pid}/invoices/{claim_id}", json={"contract_id": main_id})
    assert wrong.status_code == 422 and wrong.json()["code"] == "INVOICE_CONTRACT_DIRECTION"
    linked = client.put(BASE + f"/projects/{pid}/invoices/{claim_id}", json={"contract_id": expense_contract_id})
    assert linked.status_code == 200, linked.text
    assert linked.json()[0]["contract_id"] == expense_contract_id
    assert client.delete(BASE + f"/projects/{pid}/invoices/{claim_id}").status_code == 200
    expense = client.post(BASE + "/expenses", json={
        "project_id": pid, "category": "other", "amount": "1060", "incurred_on": "2026-12-08",
        "description": "酒店住宿费", "payer_type": "company", "reimbursement_status": "none",
    })
    assert expense.status_code == 200, expense.text
    expense_id = expense.json()[0]["id"]
    linked_expense = client.put(BASE + f"/projects/{pid}/invoices/{claim_id}", json={"expense_id": expense_id})
    assert linked_expense.status_code == 200, linked_expense.text
    assert linked_expense.json()[0]["expense_id"] == expense_id and linked_expense.json()[0]["contract_id"] is None
