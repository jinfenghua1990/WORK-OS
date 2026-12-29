"""Release (撤回领取), red invoice inheritance and finance-pool filters.

Covers the remaining rules of the invoice pool design: a claim can be released
without losing history, a red invoice follows its blue invoice, and an unlinked
red invoice can never enter a project archive.
"""
import secrets
from types import SimpleNamespace
from decimal import Decimal

import pytest
from sqlalchemy import text
from app.modules.foundation import service as foundation_service
from app.modules.foundation.schemas import UserCreateRequest
from test_stage2_l2 import stage2_client, _login as authenticate

BASE = "/api/v1/business-bridge"


@pytest.fixture()
def pool_client(stage2_client):
    # Isolated test DB only; do not rely on pre-existing user accounts.
    client, sessions = stage2_client
    test_users = {}
    suffix = secrets.token_hex(6)
    actor = SimpleNamespace(id=None, username="invoice-pool-test", ip_address=None)
    with sessions() as db:
        for label, role in (("test_owner", "owner"), ("test_reader", "viewer")):
            username = f"{label}-{suffix}"
            password = secrets.token_urlsafe(24)
            user, _ = foundation_service.create_user(db, UserCreateRequest(
                username=username, display_name=username, password=password, roles=[role]), actor)
            test_users[label] = (username, password, user.id)
    client.invoice_pool_test_users = test_users
    return client, sessions


def _login(client, label):
    username, password, _ = client.invoice_pool_test_users[label]
    return authenticate(client, username, password)


def _setup(c, token):
    e = c.post("/api/v1/foundation/entities", json={
        "code": "RV" + token, "name": "撤回测试" + token,
        "taxpayer_type": "general", "base_currency": "CNY"})
    assert e.status_code == 201, e.text
    eid = e.json()["id"]
    p = c.post("/api/v1/ledger/periods", json={"entity_id": eid, "period_ym": "2026-12", "is_opening": True})
    assert p.status_code == 201, p.text
    lines = {x["code"]: x["id"] for x in c.get("/api/v1/foundation/business-lines").json()}
    users = {label: data[2] for label, data in c.invoice_pool_test_users.items()}
    return eid, lines, users


def _invoice(c, eid, no, net="100", tax="13", red=False, original_id=None):
    body = {
        "entity_id": eid, "invoice_no": no, "issue_date": "2026-12-08",
        "counterparty_name": "样例往来", "is_red": red,
        "lines": [{"item_name": "样例", "amount_excl_tax": net, "tax_amount": tax, "tax_rate": "0.13"}]}
    if original_id is not None:
        body["original_invoice_id"] = original_id
    r = c.post("/api/v1/treasury/invoices/input", json=body)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


def _allocate(c, iid, splits, reason="财务分配"):
    r = c.put(BASE + f"/finance/invoices/{iid}/allocations", json={"version": 0, "reason": reason, "splits": splits})
    assert r.status_code == 200, r.text
    return r.json()


def _target(c, q, code, name="会议"):
    r = c.post(BASE + "/project/targets", json={**q, "code": code, "name": name, "kind": "meeting"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _pool(c, q, claim="unclaimed"):
    r = c.get(BASE + "/project/inbox", params={**q, "claim": claim})
    assert r.status_code == 200, r.text
    return r.json()


def test_release_returns_invoice_to_pool_and_keeps_history(pool_client):
    c, sessions = pool_client
    _login(c, "test_owner")
    token = secrets.token_hex(4)
    eid, lines, users = _setup(c, token)
    ex = lines["exhibition"]
    q = {"entity_id": eid, "business_line_id": ex}

    iid = _invoice(c, eid, token + "R1", "100", "13")
    _allocate(c, iid, [{"business_line_id": ex, "net": "100", "tax": "13"}])
    aid = _pool(c, q)[0]["id"]
    tid = _target(c, q, "ZH-" + token)

    claim = c.post(BASE + "/project/claims", json={**q, "target_id": tid, "allocation_ids": [aid], "reason": "归集"})
    assert claim.status_code == 200, claim.text
    assert c.get(BASE + "/project/archive", params={**q, "target_id": tid}).json()["count"] == 1

    rel = c.post(BASE + f"/project/allocations/{aid}/release",
                 json={**q, "target_id": tid, "reason": "误领取，实际属于另一场会议"})
    assert rel.status_code == 200, rel.text
    assert rel.json()["released"] == 1 and rel.json()["claim_status"] == "unclaimed"

    # Back in the pool, gone from the archive, but the record is still there.
    assert [r["id"] for r in _pool(c, q)] == [aid]
    assert c.get(BASE + "/project/archive", params={**q, "target_id": tid}).json()["count"] == 0
    hist = c.get(BASE + "/project/claims/history", params={"allocation_id": aid}).json()
    assert len(hist["items"]) == 1
    assert hist["items"][0]["active"] is False
    assert "另一场会议" in hist["items"][0]["release_reason"]
    assert hist["items"][0]["released_by_name"]

    # The invoice itself is untouched and no ledger entry appeared.
    detail = c.get(BASE + f"/finance/invoices/{iid}").json()
    assert detail["total"] == "113.0000" and detail["claim_status"] == "available"
    with sessions() as db:
        assert db.execute(text("select count(*) from journal_entries where source_type='business_bridge'")).scalar_one() == 0
    # Claiming again after release is allowed and creates a second active row.
    again = c.post(BASE + "/project/claims", json={**q, "target_id": tid, "allocation_ids": [aid], "reason": "重新归集"})
    assert again.status_code == 200 and again.json()["claimed"] == 1
    hist = c.get(BASE + "/project/claims/history", params={"allocation_id": aid}).json()
    assert len(hist["items"]) == 2 and [x["active"] for x in hist["items"]] == [True, False]


def test_release_requires_reason_and_permission(pool_client):
    c, _ = pool_client
    _login(c, "test_owner")
    token = secrets.token_hex(4)
    eid, lines, users = _setup(c, token)
    ex = lines["exhibition"]
    q = {"entity_id": eid, "business_line_id": ex}

    iid = _invoice(c, eid, token + "R2")
    _allocate(c, iid, [{"business_line_id": ex, "net": "100", "tax": "13"}])
    aid = _pool(c, q)[0]["id"]
    tid = _target(c, q, "ZH-" + token)
    c.post(BASE + "/project/claims", json={**q, "target_id": tid, "allocation_ids": [aid], "reason": "归集"})

    blank = c.post(BASE + f"/project/allocations/{aid}/release", json={**q, "reason": "   "})
    assert blank.status_code == 422 and blank.json()["code"] == "REASON"

    # No membership: cannot touch this pool at all.
    _login(c, "test_reader")
    denied = c.post(BASE + f"/project/allocations/{aid}/release", json={**q, "reason": "越权撤回"})
    assert denied.status_code == 403, denied.text

    # Read-only membership can look but not release.
    _login(c, "test_owner")
    c.put(BASE + "/admin/memberships", json={"user_id": users["test_reader"], "entity_id": eid,
                                             "business_line_id": ex, "can_classify": False})
    _login(c, "test_reader")
    denied = c.post(BASE + f"/project/allocations/{aid}/release", json={**q, "reason": "只读撤回"})
    assert denied.status_code == 403, denied.text

    # Finance may always release, with a reason.
    _login(c, "test_owner")
    ok = c.post(BASE + f"/project/allocations/{aid}/release", json={**q, "reason": "财务纠正"})
    assert ok.status_code == 200, ok.text


def test_red_invoice_follows_blue_claim(pool_client):
    c, _ = pool_client
    _login(c, "test_owner")
    token = secrets.token_hex(4)
    eid, lines, users = _setup(c, token)
    ex = lines["exhibition"]
    q = {"entity_id": eid, "business_line_id": ex}

    blue = _invoice(c, eid, token + "B", "100", "13")
    _allocate(c, blue, [{"business_line_id": ex, "net": "100", "tax": "13"}])
    aid = _pool(c, q)[0]["id"]
    tid = _target(c, q, "ZH-" + token)
    assert c.post(BASE + "/project/claims", json={**q, "target_id": tid, "allocation_ids": [aid], "reason": "归集"}).status_code == 200

    red = _invoice(c, eid, token + "R", "-100", "-13", red=True, original_id=blue)
    view = _allocate(c, red, [{"business_line_id": ex, "net": "-100", "tax": "-13"}], "红票跟随蓝票")
    assert view["claim_status"] == "claimed"
    assert view["allocations"][0]["claim_targets"][0]["code"] == "ZH-" + token

    # Red never appears as claimable; the archive nets to zero.
    assert [r["id"] for r in _pool(c, q)] == []
    arch = c.get(BASE + "/project/archive", params={**q, "target_id": tid}).json()
    assert arch["count"] == 2
    assert arch["total_net"] == "0.0000" and arch["total_tax"] == "0.0000"

    # A red invoice cannot be pushed into another meeting.
    other = _target(c, q, "ZH-" + token + "-2", "另一场会议")
    red_aid = [a["id"] for a in c.get(BASE + f"/finance/invoices/{red}").json()["allocations"]][0]
    refused = c.post(BASE + "/project/claims", json={**q, "target_id": other, "allocation_ids": [red_aid], "reason": "改派"})
    assert refused.status_code == 409, refused.text


def test_unlinked_red_invoice_is_blocked_not_claimable(pool_client):
    c, _ = pool_client
    _login(c, "test_owner")
    token = secrets.token_hex(4)
    eid, lines, users = _setup(c, token)
    ex = lines["exhibition"]
    q = {"entity_id": eid, "business_line_id": ex}

    red = _invoice(c, eid, token + "U", "-50", "-6.5", red=True)
    _allocate(c, red, [{"business_line_id": ex, "net": "-50", "tax": "-6.5"}], "待关联原蓝票")

    assert [r["id"] for r in _pool(c, q)] == []
    blocked = _pool(c, q, "blocked_red")
    assert len(blocked) == 1 and blocked[0]["claim_status"] == "blocked_red"

    tid = _target(c, q, "ZH-" + token)
    r = c.post(BASE + "/project/claims", json={**q, "target_id": tid,
                                               "allocation_ids": [blocked[0]["id"]], "reason": "强行领取"})
    assert r.status_code == 422 and r.json()["code"] == "RED_NOT_LINKED"


def test_manual_red_invoice_can_switch_business_line(pool_client):
    c, _ = pool_client
    _login(c, "test_owner")
    token = secrets.token_hex(4)
    eid, lines, users = _setup(c, token)
    cof, ex = lines["coffee"], lines["exhibition"]
    q = {"entity_id": eid, "business_line_id": cof}

    blue = _invoice(c, eid, token + "BC", "80", "10.4")
    _allocate(c, blue, [{"business_line_id": cof, "net": "80", "tax": "10.4"}])
    red = _invoice(c, eid, token + "RC", "-80", "-10.4", red=True, original_id=blue)

    r = c.put(BASE + f"/finance/invoices/{red}/allocations",
              json={"version": 0, "reason": "改到展会", "splits": [{"business_line_id": ex, "net": "-80", "tax": "-10.4"}]})
    assert r.status_code == 200, r.text
    assert r.json()["allocations"][0]["business_line_id"] == ex
    url = BASE + f"/finance/invoices/{blue}"
    result = c.put(url + "/allocations", json={"version": c.get(url).json()["version"], "reason": "修改蓝票",
        "splits": [{"business_line_id": lines["shared"], "net":"80", "tax":"10.4"}]})
    assert result.status_code == 200, result.text
    detail = c.get(BASE + f"/finance/invoices/{red}").json()
    assert detail["allocations"][0]["business_line_id"] == ex
    assert detail["original_lines"] == [lines["shared"]]


def test_finance_list_filters_by_line_and_claim_status(pool_client):
    c, _ = pool_client
    _login(c, "test_owner")
    token = secrets.token_hex(4)
    eid, lines, users = _setup(c, token)
    cof, ex = lines["coffee"], lines["exhibition"]

    a = _invoice(c, eid, token + "F1")
    b = _invoice(c, eid, token + "F2")
    _invoice(c, eid, token + "F3")  # left unassigned
    _allocate(c, a, [{"business_line_id": ex, "net": "100", "tax": "13"}])
    _allocate(c, b, [{"business_line_id": cof, "net": "100", "tax": "13"}])

    q = {"entity_id": eid, "business_line_id": ex}
    aid = _pool(c, q)[0]["id"]
    tid = _target(c, q, "ZH-" + token)
    claimed = c.post(BASE + "/project/claims", json={**q, "target_id": tid, "allocation_ids": [aid], "reason": "归集"})
    assert claimed.status_code == 200, claimed.text

    def numbers(params):
        r = c.get(BASE + "/finance/invoices", params={"direction": "input", "entity_id": eid, **params})
        assert r.status_code == 200, r.text
        return {x["invoice_no"] for x in r.json()}

    assert numbers({"business_line_id": cof}) == {token + "F2"}
    assert numbers({"business_line_id": ex}) == {token + "F1"}
    assert numbers({"claim_status": "claimed"}) == {token + "F1"}
    assert numbers({"claim_status": "available"}) == {token + "F2"}
    assert numbers({"claim_status": "unassigned_business"}) == {token + "F3"}
    assert numbers({"target_id": tid}) == {token + "F1"}

    row = next(x for x in c.get(BASE + "/finance/invoices",
                                params={"direction": "input", "entity_id": eid, "claim_status": "claimed"}).json())
    assert row["claimed_project_code"] == "ZH-" + token
    assert row["business_line_name"]
    assert row["allocations"][0]["claim_targets"][0]["claimed_at"]


def test_claim_never_touches_invoice_or_ledger(pool_client):
    c, sessions = pool_client
    _login(c, "test_owner")
    token = secrets.token_hex(4)
    eid, lines, users = _setup(c, token)
    ex = lines["exhibition"]
    q = {"entity_id": eid, "business_line_id": ex}

    iid = _invoice(c, eid, token + "N", "200", "26")
    before = c.get(BASE + f"/finance/invoices/{iid}").json()
    _allocate(c, iid, [{"business_line_id": ex, "net": "200", "tax": "26"}])
    aid = _pool(c, q)[0]["id"]
    tid = _target(c, q, "ZH-" + token)
    with sessions() as db:
        entries = db.execute(text("select count(*) from journal_entries")).scalar_one()
        journal_lines = db.execute(text("select count(*) from journal_lines")).scalar_one()
    assert c.post(BASE + "/project/claims", json={**q, "target_id": tid, "allocation_ids": [aid], "reason": "归集"}).status_code == 200

    after = c.get(BASE + f"/finance/invoices/{iid}").json()
    assert (after["net"], after["tax"], after["total"]) == (before["net"], before["tax"], before["total"])
    with sessions() as db:
        assert db.execute(text("select tax_status, evidence_file_id, journal_entry_id from invoices where id=:i"),
                          {"i": iid}).one() == ("pending", None, None)
        assert db.execute(text("select count(*) from journal_entries")).scalar_one() == entries
        assert db.execute(text("select count(*) from journal_lines")).scalar_one() == journal_lines


def test_output_invoice_is_claimable_only_inside_meeting_project(pool_client):
    c, _ = pool_client
    _login(c, "test_owner")
    token = secrets.token_hex(4)
    eid, lines, users = _setup(c, token)
    ex = lines["exhibition"]
    q = {"entity_id": eid, "business_line_id": ex}

    r = c.post("/api/v1/treasury/invoices/output", json={
        "entity_id": eid, "invoice_no": token + "OUT", "issue_date": "2026-12-08",
        "counterparty_name": "样例客户",
        "lines": [{"item_name": "服务费", "amount_excl_tax": "300", "tax_amount": "18", "tax_rate": "0.06"}]})
    assert r.status_code in (200, 201), r.text
    oid = r.json()["id"]
    _allocate(c, oid, [{"business_line_id": ex, "net": "300", "tax": "18"}])

    # 销项发票保留自己的台账，不混入取得发票的项目领取池。
    assert _pool(c, q) == []
    aid = c.get(BASE + f"/finance/invoices/{oid}").json()["allocations"][0]["id"]
    tid = _target(c, q, "ZH-" + token)
    # 会务会议项目可单独归集开具发票，但不进入取得发票池。
    claim = c.post(BASE + "/project/claims", json={**q, "target_id": tid, "allocation_ids": [aid], "reason": "会务销项归集"})
    assert claim.status_code == 200, claim.text
    assert claim.json()["claimed"] == 1
    assert c.get(BASE + "/project/archive", params={**q, "target_id": tid}).json()["count"] == 1


def test_shared_allocation_never_asks_a_project_to_claim(pool_client):
    c, _ = pool_client
    _login(c, "test_owner")
    token = secrets.token_hex(4)
    eid, lines, users = _setup(c, token)
    shared, ex = lines["shared"], lines["exhibition"]
    iid = _invoice(c, eid, token + "SH", "500", "65")
    _allocate(c, iid, [{"business_line_id": shared, "net": "500", "tax": "65"}])

    # 全部落在公共分摊：不需要任何项目领取，也不出现在待领取筛选里。
    detail = c.get(BASE + f"/finance/invoices/{iid}").json()
    assert detail["claim_status"] == "not_required"
    assert detail["business_line_name"] == "公共分摊"
    params = {"direction": "input", "business_line_id": shared, "claim_status": "not_required", "entity_id": eid}
    assert token + "SH" in {x["invoice_no"] for x in c.get(BASE + "/finance/invoices", params=params).json()}
    assert _pool(c, {"entity_id": eid, "business_line_id": shared}) == []

    # 一部分公共、一部分项目：项目那部分仍需领取。
    r = c.put(BASE + f"/finance/invoices/{iid}/allocations", json={"version": 1, "reason": "拆分公共与项目", "splits": [
        {"business_line_id": shared, "net": "300", "tax": "39"},
        {"business_line_id": ex, "net": "200", "tax": "26"}]})
    assert r.status_code == 200, r.text
    assert c.get(BASE + f"/finance/invoices/{iid}").json()["claim_status"] == "available"
    assert token + "SH" not in {x["invoice_no"] for x in c.get(BASE + "/finance/invoices", params=params).json()}


def test_paged_finance_list_supports_shared_scope_search_and_pages(pool_client):
    c, _ = pool_client
    _login(c, "test_owner")
    token = secrets.token_hex(4)
    eid, lines, users = _setup(c, token)
    shared = lines["shared"]
    nos = [token + "P1", token + "P2", token + "P3"]
    for i, no in enumerate(nos):
        iid = _invoice(c, eid, no, str(100 + i), "13")
        _allocate(c, iid, [{"business_line_id": shared, "net": str(100 + i), "tax": "13"}])
    # 未归属公共的发票不会出现在公共分摊页。
    _invoice(c, eid, token + "X9", "90", "11.7")

    url = BASE + "/finance/invoices/page"
    q = {"direction": "input", "entity_id": eid, "business_line_id": shared, "page": 1, "page_size": 2}
    first = c.get(url, params=q)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["total"] == 3 and body["page"] == 1 and len(body["items"]) == 2
    second = c.get(url, params={**q, "page": 2}).json()
    assert len(second["items"]) == 1
    assert {x["invoice_no"] for x in body["items"]} | {x["invoice_no"] for x in second["items"]} == set(nos)

    # 关键词与年份过滤沿用台账口径。
    hit = c.get(url, params={**q, "search": token + "P2"}).json()
    assert hit["total"] == 1 and hit["items"][0]["invoice_no"] == token + "P2"
    assert c.get(url, params={**q, "year": 2026}).json()["total"] == 3
    assert c.get(url, params={**q, "year": 2025}).json()["total"] == 0
    assert c.get(url, params={**q, "assignment": "assigned"}).json()["total"] == 3



def test_coffee_output_view_is_separate_and_read_only(pool_client):
    c, _ = pool_client
    _login(c, "test_owner")
    token = secrets.token_hex(4)
    eid, lines, _ = _setup(c, token)
    coffee = lines["coffee"]
    q = {"entity_id": eid, "business_line_id": coffee}
    r = c.post("/api/v1/treasury/invoices/output", json={
        "entity_id": eid, "invoice_no": token + "COFOUT", "issue_date": "2026-12-08",
        "counterparty_name": "咖啡客户",
        "lines": [{"item_name": "咖啡", "amount_excl_tax": "100", "tax_amount": "13", "tax_rate": "0.13"}]})
    assert r.status_code in (200, 201), r.text
    oid = r.json()["id"]
    _allocate(c, oid, [{"business_line_id": coffee, "net": "100", "tax": "13"}])
    assert all(x["invoice_id"] != oid for x in _pool(c, q))
    response = c.get(BASE + "/project/inbox", params={**q, "direction": "output", "claim": "all"})
    assert response.status_code == 200, response.text
    row = next(x for x in response.json() if x["invoice_id"] == oid)
    assert row["claim_status"] == "not_required"
    assert Decimal(str(row["net"])) == Decimal("100")
    assert c.get(BASE + "/project/inbox", params={**q, "direction": "output", "claim": "unclaimed"}).status_code == 422


def test_coffee_allocation_claims_real_purchase_and_updates_receipt(pool_client):
    from test_coffee_purchase_receipts import _setup_entity_wh_items
    client, _ = pool_client
    _login(client, "test_owner")
    token = secrets.token_hex(4)
    ctx = _setup_entity_wh_items(client, token)
    eid = ctx["entity_id"]
    lines = {x["code"]: x["id"] for x in client.get("/api/v1/foundation/business-lines").json()}
    q = {"entity_id": eid, "business_line_id": lines["coffee"]}

    def purchase(suffix, amount):
        result = client.post("/api/v1/coffee/direct-goods-receipts", json={
            "entity_id": eid, "warehouse_id": ctx["wh"]["id"], "receipt_date": "2026-12-10",
            "source": {"platform_code": "pdd", "platform_order_no": "PDD-" + token + suffix,
                       "paid_amount": amount},
            "lines": [{"item_id": ctx["fin"]["id"], "qty_received": "1", "unit_cost": amount}]})
        assert result.status_code == 200, result.text
        receipt = result.json()
        posted = client.post(f"/api/v1/coffee/direct-goods-receipts/{receipt['id']}/confirm")
        assert posted.status_code == 200, posted.text
        return receipt["purchase_source_id"]

    one, two = purchase("-1", "40.00"), purchase("-2", "27.80")
    iid = _invoice(client, eid, token + "COFIN", "100", "13")
    assert _pool(client, q) == []
    manual = client.post(f"/api/v1/coffee/purchase-sources/{one}/finance-links", json={
        "link_kind":"invoice", "target_id":iid, "linked_amount":"40", "match_basis":"尚未分配"})
    assert manual.status_code == 409, manual.text
    _allocate(client, iid, [{"business_line_id":lines["coffee"],"net":"60","tax":"7.80"},
                           {"business_line_id":lines["exhibition"],"net":"40","tax":"5.20"}])
    row = _pool(client, q)[0]
    assert row["invoice_id"] == iid
    assert Decimal(row["coffee_available_amount"]) == Decimal("67.80")
    options = client.get(BASE + "/project/coffee-purchase-sources", params={**q,"search":token})
    assert options.status_code == 200, options.text
    assert {x["id"] for x in options.json()} == {one, two}

    def claim(source_id, amount):
        return client.post(BASE + "/project/coffee-purchase-claims", json={
            **q, "allocation_id":row["id"], "purchase_source_id":source_id,
            "amount":amount, "reason":"领取至采购订单"})

    _login(client, "test_reader")
    denied = claim(one, "40.00")
    assert denied.status_code == 403, denied.text
    _login(client, "test_owner")
    first = claim(one, "40.00")
    assert first.status_code == 200, first.text
    same = claim(one, "40.00")
    assert same.status_code == 200 and same.json()["link_id"] == first.json()["link_id"], same.text
    pending = _pool(client, q)[0]
    assert Decimal(pending["coffee_available_amount"]) == Decimal("27.80")
    assert len(pending["coffee_purchase_links"]) == 1
    too_much = claim(two, "27.81")
    assert too_much.status_code == 409, too_much.text
    second = claim(two, "27.80")
    assert second.status_code == 200, second.text
    assert _pool(client, q) == []
    claimed = _pool(client, q, claim="claimed")[0]
    assert Decimal(claimed["coffee_linked_amount"]) == Decimal("67.80")
    assert {x["source_id"] for x in claimed["coffee_purchase_links"]} == {one, two}
    for source in (one, two):
        recon = client.get(f"/api/v1/coffee/purchase-sources/{source}/finance-reconciliation")
        assert recon.status_code == 200, recon.text
        assert recon.json()["summary"]["invoice_status"] == "linked"
        assert recon.json()["summary"]["payment_status"] != "paid"
    receipts = client.get("/api/v1/coffee/direct-goods-receipts", params={"entity_id":eid})
    assert receipts.status_code == 200, receipts.text
    assert receipts.json()["missing_invoice_count"] == 0

    finance = client.get(BASE + f"/finance/invoices/{iid}").json()
    assert finance["allocations"][0]["invoice_id"] == iid
    coffee = next(a for a in finance["allocations"] if a["business_line_code"]=="coffee")
    assert coffee["claim_status"]=="claimed"
    refused = client.put(BASE + f"/finance/invoices/{iid}/allocations",json={
        "version":finance["version"],"reason":"尝试撤回已领取归属","splits":[]})
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"]=="COFFEE_PURCHASE_LINKED"

    release = client.post(f"/api/v1/coffee/purchase-sources/{one}/finance-links/{first.json()['link_id']}/release",
        json={"reason":"测试撤回关联"})
    assert release.status_code == 200, release.text
    again = _pool(client,q)[0]
    assert Decimal(again["coffee_available_amount"]) == Decimal("40.00")
    assert client.get("/api/v1/coffee/direct-goods-receipts",params={"entity_id":eid}).json()["missing_invoice_count"] == 1
    rid = _invoice(client, eid, token + "COFRED", "-10", "-1.30", red=True, original_id=iid)
    _allocate(client, rid, [{"business_line_id":lines["coffee"],"net":"-10","tax":"-1.30"}])
    adjusted = next(x for x in _pool(client,q,claim="all") if x["invoice_id"]==iid)
    assert Decimal(adjusted["coffee_available_amount"]) == Decimal("28.70")
    red = next(x for x in _pool(client,q,claim="all") if x["invoice_id"]==rid)
    assert red["claim_status"]=="not_required"


@pytest.mark.parametrize("archived", [False, True])
def test_assign_and_claim_from_receipt(pool_client, monkeypatch, archived):
    from test_coffee_purchase_receipts import _setup_entity_wh_items
    client, _ = pool_client
    _login(client, "test_owner")
    token = secrets.token_hex(4)
    ctx = _setup_entity_wh_items(client, token)
    eid = ctx["entity_id"]
    lines = {x["code"]: x["id"] for x in client.get("/api/v1/foundation/business-lines").json()}
    q = {"entity_id": eid, "business_line_id": lines["coffee"]}

    def purchase(suffix, amount):
        result = client.post("/api/v1/coffee/direct-goods-receipts", json={
            "entity_id": eid, "warehouse_id": ctx["wh"]["id"], "receipt_date": "2026-12-10",
            "source": {"platform_code": "pdd", "platform_order_no": "PDD-" + token + suffix,
                       "paid_amount": amount},
            "lines": [{"item_id": ctx["fin"]["id"], "qty_received": "1", "unit_cost": amount}]})
        assert result.status_code == 200, result.text
        receipt = result.json()
        posted = client.post(f"/api/v1/coffee/direct-goods-receipts/{receipt['id']}/confirm")
        assert posted.status_code == 200, posted.text
        return receipt["purchase_source_id"]

    source = purchase("-direct", "40.00")
    iid = _invoice(client, eid, token + "DIRECT")
    if archived:
        from app.modules.ledger import archive_cutover
        monkeypatch.setattr(archive_cutover, "START", "2027-01")
        monkeypatch.setattr(archive_cutover, "enabled", lambda db, entity: entity == eid)
    endpoint = BASE + "/project/coffee-purchase-claims"
    data = {**q, "allocation_id": 0, "assign_invoice_id": iid, "assignment_version": 0,
            "purchase_source_id": source, "amount": "40.00", "reason": "入库时确认归属"}
    # Exceeding the invoice's own total (113.00) must fail and roll back auto-assignment.
    failed = client.post(endpoint, json={**data, "amount": "114.00"})
    assert failed.status_code == 409, failed.text
    assert _pool(client, q) == []
    saved = client.post(endpoint, json=data)
    assert saved.status_code == 200, saved.text
    assert client.post(endpoint, json=data).status_code == 409
    row = _pool(client, q)[0]
    assert Decimal(row["coffee_available_amount"]) == Decimal("73")
    assert len(row["coffee_purchase_links"]) == 1
    if archived:
        with pool_client[1]() as db:
            from app.modules.treasury.models import Invoice
            assert db.get(Invoice, iid).business_line_id is None


def test_supplier_rule_is_opt_in_exact_and_prospective(pool_client):
    client, _ = pool_client
    _login(client, "test_owner")
    eid, lines, _ = _setup(client, secrets.token_hex(4))
    q = {"entity_id": eid, "business_line_id": lines["coffee"]}
    url = BASE + "/project/coffee-supplier-rule"
    rule = {**q, "supplier": "样例往来"}
    token = secrets.token_hex(5)
    _invoice(client, eid, token + "old")
    assert not client.get(url, params=rule).json()["enabled"]
    assert client.put(url, json={**rule, "enabled": True}).is_success
    assert client.get(url, params=rule).json()["enabled"]
    assert not client.get(url, params={**rule, "supplier":"样例往来分公司"}).json()["enabled"]
    iid = _invoice(client, eid, token + "new")
    assert client.put(url, json={**rule, "enabled": False}).is_success
    _invoice(client, eid, token + "later")
    pool = _pool(client, q)
    assert [row["invoice_id"] for row in pool] == [iid]
    assert not pool[0]["coffee_purchase_links"]


def test_archived_red_owner_visible_without_changing_invoice(pool_client, monkeypatch):
    from app.modules.ledger import archive_cutover
    from app.modules.treasury.models import Invoice
    c, sessions = pool_client
    _login(c, "test_owner")
    token = secrets.token_hex(5)
    eid, lines, _ = _setup(c, token)
    _invoice(c, eid, token + "B")
    red = _invoice(c, eid, token + "R", "-100", "-13", red=True)
    monkeypatch.setattr(archive_cutover, "START", "2027-01")
    monkeypatch.setattr(archive_cutover, "enabled", lambda db, entity: entity == eid)
    detail = c.get(BASE + f"/finance/invoices/{red}").json()
    assert detail["archive_readonly"] and detail["can_add_owner"]
    assert detail["blue_candidates"][0].endswith(token + "B")
    _allocate(c, red, [{"business_line_id": lines["shared"], "net": "-100", "tax": "-13"}])
    result = c.get("/api/v1/treasury/invoice-register/input", params={"entity_id": eid, "search": token + "R"})
    assert result.status_code == 200, result.text
    item = next(r for r in result.json()["items"] if r["id"] == red)
    assert item["allocation_status"] == "assigned" and item["business_line_id"] == lines["shared"]
    url = BASE + f"/finance/invoices/{red}"
    version = c.get(url).json()["version"]
    changed = c.put(url + "/allocations", json={"version": version, "reason": "修正历史归属",
        "splits": [{"business_line_id": lines["exhibition"], "net": "-100", "tax": "-13"}]})
    assert changed.status_code == 200, changed.text
    assert changed.json()["allocations"][0]["business_line_id"] == lines["exhibition"]
    with sessions() as db:
        row = db.get(Invoice, red)
        assert row.business_line_id is None and row.original_invoice_id is None
