"""Exhibition project framework: archive, members, contracts, budget, funding,
payments, expenses, invoice claim linkage and settlement.

Runs against the disposable workos_v2_test database migrated to latest head.
"""

from __future__ import annotations

import secrets

from test_stage2_l2 import stage2_client, _login

BASE = "/api/v1/projects/exhibitions"
BRIDGE = "/api/v1/business-bridge"


def _contract_party(client, entity_id):
    suffix = secrets.token_hex(6).upper()
    response = client.post("/api/v1/foundation/parties", json={
        "entity_id": entity_id, "code": "TEST" + suffix, "name": "合同测试单位" + suffix,
        "tax_id": "TEST" + suffix, "party_roles": ["customer", "supplier"],
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _setup(client) -> tuple[int, dict, dict]:
    suffix = secrets.token_hex(4)
    entity = client.post(
        "/api/v1/foundation/entities",
        json={"code": f"EX{suffix}", "name": f"展会测试主体-{suffix}", "taxpayer_type": "general", "base_currency": "CNY"},
    )
    assert entity.status_code == 201, entity.text
    entity_id = entity.json()["id"]
    period = client.post(
        "/api/v1/ledger/periods", json={"entity_id": entity_id, "period_ym": "2026-12", "is_opening": True}
    )
    assert period.status_code == 201, period.text
    lines = {row["code"]: row["id"] for row in client.get("/api/v1/foundation/business-lines").json()}
    users = {row["username"]: row["id"] for row in client.get("/api/v1/foundation/users").json()}
    return entity_id, lines, users


def test_meeting_number_mode_and_contract_amount(stage2_client) -> None:
    client, _ = stage2_client
    _login(client, "jinfenghua")
    entity_id, lines, users = _setup(client)

    first = client.post(
        BASE + "/projects",
        json={
            "entity_id": entity_id,
            "name": "线上学术会议",
            "project_type": "meeting",
            "meeting_mode": "online",
            "starts_on": "2027-02-18",
            "ends_on": "2027-02-19",
            "start_time": "09:00",
            "end_time": "17:30",
            "customer_name": "华东医学会",
            "association_name": "省医学会",
            "contract_amount": "88000",
        },
    )
    assert first.status_code == 200, first.text
    project = first.json()
    assert project["project_no"] == "ZH-20270218"
    assert project["meeting_mode"] == "online"
    assert project["start_time"] == "09:00:00"
    assert project["end_time"] == "17:30:00"
    assert project["customer_name"] == "华东医学会"
    assert project["association_name"] == "省医学会"
    assert project["contract_amount"] == "88000.0000"
    assert project["contract_income"] == "88000.0000"

    contracts = client.get(BASE + f"/projects/{project['id']}/contracts")
    assert contracts.status_code == 200, contracts.text
    main = next(row for row in contracts.json() if row["contract_role"] == "income_main")
    assert main["name"] == "项目主合同"
    assert main["gross_amount"] == "88000.0000"
    assert main["status"] == "signed"

    second = client.post(
        BASE + "/projects",
        json={
            "entity_id": entity_id,
            "name": "同日线下会议",
            "project_type": "meeting",
            "meeting_mode": "offline",
            "starts_on": "2027-02-18",
            "ends_on": "2027-02-18",
        },
    )
    assert second.status_code == 200, second.text
    assert second.json()["project_no"] == "ZH-20270218-02"
    assert second.json()["meeting_mode"] == "offline"
    assert second.json()["contract_amount"] is None

    updated = client.put(
        BASE + f"/projects/{project['id']}",
        json={
            "contract_amount": "99000.50",
            "meeting_mode": "offline",
            "start_time": "13:30",
            "end_time": "18:00",
            "customer_name": "华南医学会",
            "association_name": "",
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["contract_amount"] == "99000.5000"
    assert updated.json()["meeting_mode"] == "offline"
    assert updated.json()["start_time"] == "13:30:00"
    assert updated.json()["end_time"] == "18:00:00"
    assert updated.json()["customer_name"] == "华南医学会"
    assert updated.json()["association_name"] == ""
    contracts = client.get(BASE + f"/projects/{project['id']}/contracts").json()
    mains = [row for row in contracts if row["contract_role"] == "income_main"]
    assert len(mains) == 1
    assert mains[0]["gross_amount"] == "99000.5000"


def test_exhibition_project_full_framework(stage2_client) -> None:
    client, _ = stage2_client
    _login(client, "jinfenghua")
    entity_id, lines, users = _setup(client)
    suffix = secrets.token_hex(3)

    created = client.post(
        BASE + "/projects",
        json={
            "entity_id": entity_id,
            "name": f"公立医院高质量发展-{suffix}",
            "project_type": "meeting",
            "owner_user_id": users["linyue"],
            "starts_on": "2026-12-18",
            "ends_on": "2026-12-20",
            "city": "杭州",
            "venue": "国际博览中心",
        },
    )
    assert created.status_code == 200, created.text
    project = created.json()
    project_id = project["id"]
    assert project["project_no"].startswith("ZH-")
    assert project["business_line_id"] == lines["exhibition"]
    assert any(member["username"] == "linyue" and member["role"] == "lead" for member in project["members"])

    ledger = client.get(BASE + "/projects")
    assert ledger.status_code == 200, ledger.text
    ledger_project = next(row for row in ledger.json() if row["id"] == project_id)
    assert ledger_project["accounting_currency"] == "CNY"
    assert ledger_project["accounting_line_count"] == 0
    assert ledger_project["accounting_revenue"] is None
    assert ledger_project["accounting_profit"] is None
    assert ledger_project["budget_line_count"] == 0

    # 项目创建时自动生成发票领取目标，供展会发票池直接领取到本项目。
    targets = client.get(
        BRIDGE + "/project/targets",
        params={"entity_id": entity_id, "business_line_id": lines["exhibition"]},
    )
    assert targets.status_code == 200, targets.text
    target = next(row for row in targets.json() if row["code"] == project["project_no"])
    assert target["kind"] == "meeting"

    budgets = client.put(
        BASE + f"/projects/{project_id}/budgets",
        json={
            "lines": [
                {"category": "venue", "initial_amount": "100000", "approved_adjustment": "0"},
                {"category": "booth", "initial_amount": "50000", "approved_adjustment": "-5000", "note": "压减搭建"},
                {"category": "travel", "initial_amount": "20000", "approved_adjustment": "0"},
            ]
        },
    )
    assert budgets.status_code == 200, budgets.text
    ledger_after_budget = client.get(BASE + "/projects")
    assert ledger_after_budget.status_code == 200, ledger_after_budget.text
    budget_project = next(row for row in ledger_after_budget.json() if row["id"] == project_id)
    assert budget_project["budget_line_count"] == 3
    assert budget_project["budget_total"] == "165000.0000"
    venue = next(row for row in budgets.json() if row["category"] == "venue")
    booth = next(row for row in budgets.json() if row["category"] == "booth")
    assert venue["budget_total"] == "100000.0000"
    assert booth["budget_total"] == "45000.0000"

    contract = client.post(
        BASE + f"/projects/{project_id}/contracts",
        json={
            "name": "展台搭建合同",
            "party_id": _contract_party(client, entity_id),
            "direction": "expense",
            "budget_category": "booth",
            "gross_amount": "12000",
            "signed_on": "2026-12-01",
            "status": "signed",
            "milestones": [
                {"name": "预付款", "due_on": "2026-12-05", "amount": "6000"},
                {"name": "尾款", "due_on": "2026-12-25", "amount": "6000"},
            ],
        },
    )
    assert contract.status_code == 200, contract.text
    contract_row = contract.json()[0]
    contract_id = contract_row["id"]
    assert contract_row["contract_no"].endswith("HT01")
    assert len(contract_row["milestones"]) == 2

    overflow = client.post(
        BASE + f"/projects/{project_id}/contracts",
        json={
            "name": "超额节点合同",
            "party_id": _contract_party(client, entity_id),
            "direction": "expense",
            "budget_category": "booth",
            "gross_amount": "1000",
            "milestones": [{"name": "全额", "amount": "1500"}],
        },
    )
    assert overflow.status_code == 422, overflow.text

    funding = client.post(
        BASE + f"/projects/{project_id}/fundings",
        json={
            "investor_name": "朋友 A",
            "committed_amount": "200000",
            "share_note": "按投入比例约定",
            "receipts": [
                {"amount": "80000", "received_on": "2026-12-02", "account_name": "公司基本户"},
                {"amount": "40000", "received_on": "2026-12-03", "account_name": "公司基本户"},
            ],
        },
    )
    assert funding.status_code == 200, funding.text
    funding_row = funding.json()[0]
    assert funding_row["received_amount"] == "120000.0000"
    assert funding_row["outstanding"] == "80000.0000"

    over_receipt = client.post(
        BASE + f"/projects/{project_id}/fundings",
        json={
            "investor_name": "朋友 B",
            "committed_amount": "10000",
            "receipts": [{"amount": "20000", "received_on": "2026-12-02"}],
        },
    )
    assert over_receipt.status_code == 422, over_receipt.text

    payment = client.post(
        BASE + f"/projects/{project_id}/payments",
        json={
            "contract_id": contract_id,
            "direction": "out",
            "amount": "6000",
            "paid_on": "2026-12-05",
            "payer_type": "project_fund",
            "counterparty": "搭建供应商",
            "account_name": "项目资金户",
        },
    )
    assert payment.status_code == 200, payment.text
    assert payment.json()[0]["contract_no"] == contract_row["contract_no"]

    mismatch = client.post(
        BASE + f"/projects/{project_id}/payments",
        json={"contract_id": contract_id, "direction": "in", "amount": "1", "paid_on": "2026-12-05"},
    )
    assert mismatch.status_code == 422, mismatch.text

    expense = client.post(
        BASE + "/expenses",
        json={
            "project_id": project_id,
            "category": "travel",
            "amount": "2000",
            "incurred_on": "2026-12-06",
            "description": "酒店垫付",
            "payer_type": "employee",
            "payer_user_id": users["linyue"],
        },
    )
    assert expense.status_code == 200, expense.text
    assert expense.json()[0]["reimbursement_status"] == "pending"

    task = client.post(
        BASE + f"/projects/{project_id}/tasks",
        json={"title": "确认展馆进场时间", "assignee_user_id": users["linyue"], "due_on": "2026-12-10"},
    )
    assert task.status_code == 200, task.text
    assert task.json()[0]["assignee_name"] == "林悦"

    # 团队公共费用需要业务线授权；运营岗未授权时被拒绝。
    _login(client, "linyue")
    denied_team = client.post(
        BASE + "/expenses",
        json={
            "entity_id": entity_id,
            "category": "other",
            "amount": "500",
            "incurred_on": "2026-12-06",
            "description": "团队办公用品",
        },
    )
    assert denied_team.status_code == 403, denied_team.text

    _login(client, "jinfenghua")
    grant = client.put(
        BRIDGE + "/admin/memberships",
        json={
            "user_id": users["linyue"],
            "entity_id": entity_id,
            "business_line_id": lines["exhibition"],
            "can_classify": True,
        },
    )
    assert grant.status_code == 200, grant.text
    _login(client, "linyue")
    team = client.post(
        BASE + "/expenses",
        json={
            "entity_id": entity_id,
            "category": "other",
            "amount": "500",
            "incurred_on": "2026-12-06",
            "description": "团队办公用品",
        },
    )
    assert team.status_code == 200, team.text
    assert team.json()[0]["project_id"] is None

    # 发票：财务归属到展会业务线 → 项目领取 → 项目内关联合同。
    _login(client, "jinfenghua")
    invoice = client.post(
        "/api/v1/treasury/invoices/input",
        json={
            "entity_id": entity_id,
            "invoice_no": "EXINV" + suffix,
            "issue_date": "2026-12-04",
            "counterparty_name": "搭建供应商",
            "lines": [{"item_name": "展台搭建", "amount_excl_tax": "100", "tax_amount": "13", "tax_rate": "0.13"}],
        },
    )
    assert invoice.status_code in (200, 201), invoice.text
    invoice_id = invoice.json()["id"]
    allocation = client.put(
        BRIDGE + f"/finance/invoices/{invoice_id}/allocations",
        json={
            "version": 0,
            "reason": "展会发生取得发票",
            "splits": [{"business_line_id": lines["exhibition"], "net": "100", "tax": "13"}],
        },
    )
    assert allocation.status_code == 200, allocation.text
    inbox = client.get(
        BRIDGE + "/project/inbox",
        params={"entity_id": entity_id, "business_line_id": lines["exhibition"], "claim": "unclaimed"},
    )
    assert inbox.status_code == 200, inbox.text
    row = next(item for item in inbox.json() if item["invoice_id"] == invoice_id)
    claim = client.put(
        BRIDGE + f"/project/allocations/{row['id']}/classifications",
        json={
            "version": row["version"],
            "reason": "领取到本项目",
            "splits": [{"target_id": target["id"], "net": "100", "tax": "13"}],
        },
    )
    assert claim.status_code == 200, claim.text
    claims = client.get(BASE + f"/projects/{project_id}/invoices")
    assert claims.status_code == 200, claims.text
    assert len(claims.json()) == 1 and claims.json()[0]["invoice_no"] == "EXINV" + suffix
    claim_id = claims.json()[0]["claim_id"]
    linked = client.put(
        BASE + f"/projects/{project_id}/invoices/{claim_id}",
        json={"contract_id": contract_id, "note": "归集到搭建合同"},
    )
    assert linked.status_code == 200, linked.text
    assert linked.json()[0]["contract_id"] == contract_id

    settlement = client.get(BASE + f"/projects/{project_id}/settlement")
    assert settlement.status_code == 200, settlement.text
    figures = settlement.json()["figures"]
    assert figures["contract_expense"] == "12000.0000"
    assert figures["actual_expense"] == "2000.0000"
    assert figures["payments_out"] == "6000.0000"
    assert figures["funding_received"] == "120000.0000"
    assert figures["receivables"] == "0.0000"
    assert figures["payables"] == "6000.0000"
    assert figures["funding_balance"] == "114000.0000"
    assert figures["business_profit"] == "-2000.0000"
    assert figures["invoice_count"] == 1
    assert figures["invoice_net"] == "100.0000"

    # 审计只读岗可以查看，但不能写入。
    _login(client, "shenji")
    assert client.get(BASE + f"/projects/{project_id}/contracts").status_code == 200
    forbidden = client.post(
        BASE + f"/projects/{project_id}/contracts",
        json={"name": "越权合同", "direction": "expense", "gross_amount": "1"},
    )
    assert forbidden.status_code == 403, forbidden.text
