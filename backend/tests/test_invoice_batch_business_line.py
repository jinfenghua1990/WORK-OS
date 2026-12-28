"""Batch business-line assignment for the invoice register.

Run against a disposable PostgreSQL workos_v2_test DB migrated to the latest head.

Covered rules:
1. batch assign    -> all selected invoices updated in one transaction
2. clear assign    -> business_line_id = null is allowed (un-assign)
3. void invoice    -> skipped and reported, the rest still updated
4. unknown id      -> hard 404, nothing is written
5. invalid line    -> hard 400, nothing is written
6. empty selection -> 400
7. too large       -> 400 above the cap
8. read-only role  -> 403
"""

from __future__ import annotations

import secrets

from sqlalchemy import text
from test_invoice_workbook import workbook
from test_stage2_l2 import _login, stage2_client  # noqa: F401  (fixture import)


def _import(client, entity_id: int, direction: str, suffix: str, numbers: list[str]) -> list[dict]:
    """Import one workbook per invoice number and return the register rows."""
    for n in numbers:
        content = workbook(direction, number=n, entity_name=f"本公司-{suffix}", entity_tax_id=f"TEST{suffix}")
        draft = client.post(
            f"/api/v1/treasury/invoice-import/{direction}/preview",
            files={"file": ("invoice.xlsx", content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            data={"entity_id": str(entity_id)},
        )
        assert draft.status_code == 200, draft.text
        body = draft.json()
        assert body["errors"] == [], body
        confirm = client.post(f"/api/v1/treasury/invoice-import/{body['batch_id']}/confirm")
        assert confirm.status_code == 200, confirm.text
        assert confirm.json()["created"] == 1, confirm.text
    listing = client.get(
        f"/api/v1/treasury/invoice-register/{direction}", params={"entity_id": entity_id, "page_size": 100}
    ).json()
    return listing["items"]


def _setup(client, suffix: str) -> int:
    _login(client, "jinfenghua")
    ent = client.post(
        "/api/v1/foundation/entities",
        json={
            "code": f"BLB{suffix}",
            "name": f"本公司-{suffix}",
            "tax_id": f"TEST{suffix}",
            "taxpayer_type": "general",
            "base_currency": "CNY",
        },
    )
    assert ent.status_code == 201, ent.text
    entity_id = ent.json()["id"]
    period = client.post(
        "/api/v1/ledger/periods",
        json={"entity_id": entity_id, "period_ym": "2026-12", "is_opening": True},
    )
    assert period.status_code == 201, period.text
    return entity_id


def _business_lines(client) -> dict[str, int]:
    rows = client.get("/api/v1/foundation/business-lines").json()
    return {r["code"]: r["id"] for r in rows}


def test_batch_assign_updates_all_and_audits(stage2_client) -> None:  # noqa: F811
    client, session_factory = stage2_client
    suffix = secrets.token_hex(3).upper()
    entity_id = _setup(client, suffix)
    lines = _business_lines(client)
    rows = _import(client, entity_id, "output", suffix, [f"2026{suffix}001", f"2026{suffix}002", f"2026{suffix}003"])
    assert len(rows) == 3
    ids = [r["id"] for r in rows]
    assert all(r["business_line_id"] is None for r in rows)

    res = client.post(
        "/api/v1/treasury/invoices/business-line/batch",
        json={"invoice_ids": ids, "business_line_id": lines["coffee"]},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["updated_count"] == 3 and body["skipped"] == []
    assert all(i["business_line_id"] == lines["coffee"] for i in body["updated"])

    listing = client.get(
        "/api/v1/treasury/invoice-register/output", params={"entity_id": entity_id, "page_size": 100}
    ).json()
    assert listing["unassigned"] == 0
    assert all(i["business_line_id"] == lines["coffee"] for i in listing["items"])

    with session_factory() as db:
        n = db.execute(
            text(
                "select count(*) from audit_logs "
                "where action = 'invoice.allocate' and resource_id = any(:ids)"
            ),
            {"ids": [str(i) for i in ids]},
        ).scalar_one()
    assert n == 3


def test_batch_clear_assignment(stage2_client) -> None:  # noqa: F811
    client, _ = stage2_client
    suffix = secrets.token_hex(3).upper()
    entity_id = _setup(client, suffix)
    lines = _business_lines(client)
    rows = _import(client, entity_id, "output", suffix, [f"2026{suffix}011"])
    inv_id = rows[0]["id"]

    assert client.post(
        "/api/v1/treasury/invoices/business-line/batch",
        json={"invoice_ids": [inv_id], "business_line_id": lines["exhibition"]},
    ).status_code == 200
    res = client.post(
        "/api/v1/treasury/invoices/business-line/batch",
        json={"invoice_ids": [inv_id], "business_line_id": None},
    )
    assert res.status_code == 200, res.text
    assert res.json()["updated"][0]["business_line_id"] is None


def test_batch_skips_void_invoice_and_reports_it(stage2_client) -> None:  # noqa: F811
    client, session_factory = stage2_client
    suffix = secrets.token_hex(3).upper()
    entity_id = _setup(client, suffix)
    lines = _business_lines(client)
    rows = _import(client, entity_id, "output", suffix, [f"2026{suffix}021", f"2026{suffix}022"])
    void_id, ok_id = rows[0]["id"], rows[1]["id"]
    with session_factory() as db:
        db.execute(text("update invoices set tax_status = 'void' where id = :id"), {"id": void_id})
        db.commit()

    res = client.post(
        "/api/v1/treasury/invoices/business-line/batch",
        json={"invoice_ids": [void_id, ok_id], "business_line_id": lines["alsvid"]},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["updated_count"] == 1 and body["updated"][0]["id"] == ok_id
    assert body["skipped"] == [{"id": void_id, "invoice_no": rows[0]["invoice_no"], "reason": "VOID_INVOICE"}]

    listing = client.get(
        "/api/v1/treasury/invoice-register/output", params={"entity_id": entity_id, "page_size": 100}
    ).json()
    by_id = {i["id"]: i for i in listing["items"]}
    assert by_id[void_id]["business_line_id"] is None
    assert by_id[ok_id]["business_line_id"] == lines["alsvid"]


def test_batch_rejects_unknown_ids_without_writing(stage2_client) -> None:  # noqa: F811
    client, _ = stage2_client
    suffix = secrets.token_hex(3).upper()
    entity_id = _setup(client, suffix)
    lines = _business_lines(client)
    rows = _import(client, entity_id, "output", suffix, [f"2026{suffix}031"])
    inv_id = rows[0]["id"]

    res = client.post(
        "/api/v1/treasury/invoices/business-line/batch",
        json={"invoice_ids": [inv_id, 99999999], "business_line_id": lines["coffee"]},
    )
    assert res.status_code == 404, res.text
    assert res.json()["code"] == "INVOICE_NOT_FOUND"

    listing = client.get(
        "/api/v1/treasury/invoice-register/output", params={"entity_id": entity_id, "page_size": 100}
    ).json()
    assert listing["items"][0]["business_line_id"] is None


def test_batch_rejects_invalid_line_empty_and_oversize(stage2_client) -> None:  # noqa: F811
    client, _ = stage2_client
    suffix = secrets.token_hex(3).upper()
    entity_id = _setup(client, suffix)
    rows = _import(client, entity_id, "output", suffix, [f"2026{suffix}041"])
    inv_id = rows[0]["id"]

    bad_line = client.post(
        "/api/v1/treasury/invoices/business-line/batch",
        json={"invoice_ids": [inv_id], "business_line_id": 99999999},
    )
    assert bad_line.status_code == 400, bad_line.text
    assert bad_line.json()["code"] == "INVALID_BUSINESS_LINE"

    empty = client.post(
        "/api/v1/treasury/invoices/business-line/batch",
        json={"invoice_ids": [], "business_line_id": None},
    )
    assert empty.status_code == 400 and empty.json()["code"] == "EMPTY_SELECTION"

    oversize = client.post(
        "/api/v1/treasury/invoices/business-line/batch",
        json={"invoice_ids": list(range(1, 502)), "business_line_id": None},
    )
    assert oversize.status_code == 400 and oversize.json()["code"] == "BATCH_TOO_LARGE"

    listing = client.get(
        "/api/v1/treasury/invoice-register/output", params={"entity_id": entity_id, "page_size": 100}
    ).json()
    assert listing["items"][0]["business_line_id"] is None


def test_batch_requires_write_role(stage2_client) -> None:  # noqa: F811
    client, _ = stage2_client
    suffix = secrets.token_hex(3).upper()
    _login(client, "jinfenghua")
    res = client.post(
        "/api/v1/treasury/invoices/business-line/batch",
        json={"invoice_ids": [1], "business_line_id": None},
    )
    assert res.status_code in (200, 400, 404), res.text  # owner may write

    client.post("/api/v1/foundation/auth/logout")
    _login(client, "linyue")  # ops role: read-only for finance
    denied = client.post(
        "/api/v1/treasury/invoices/business-line/batch",
        json={"invoice_ids": [1], "business_line_id": None},
    )
    assert denied.status_code == 403, denied.text


def test_batch_archived_unassigned_allows_attribution_and_preserves_readonly(stage2_client, monkeypatch) -> None:  # noqa: F811
    client, session_factory = stage2_client
    suffix = secrets.token_hex(3).upper()
    entity_id = _setup(client, suffix)
    lines = _business_lines(client)
    rows = _import(client, entity_id, "output", suffix, [f"2026{suffix}061", f"2026{suffix}062"])
    id1, id2 = rows[0]["id"], rows[1]["id"]

    from app.modules.ledger import archive_cutover
    monkeypatch.setattr(archive_cutover, "START", "2027-01")
    monkeypatch.setattr(archive_cutover, "enabled", lambda db, eid: eid == entity_id)

    assigned = client.post(
        "/api/v1/treasury/invoices/business-line/batch",
        json={"invoice_ids": [id1, id2], "business_line_id": lines["shared"]},
    )
    assert assigned.status_code == 200, assigned.text
    body = assigned.json()
    assert body["updated_count"] == 2
    assert all(item["business_line_id"] == lines["shared"] for item in body["updated"])

    # Archived invoice rows keep their original business_line_id column untouched.
    with session_factory() as db:
        from app.modules.treasury.models import Invoice
        assert db.get(Invoice, id1).business_line_id is None
        assert db.get(Invoice, id2).business_line_id is None

    # Register reflects the supplementary attribution, including later manual changes.
    listing = client.get(
        "/api/v1/treasury/invoice-register/output", params={"entity_id": entity_id, "page_size": 100}
    ).json()
    assert listing["unassigned"] == 0
    assert all(item["business_line_id"] == lines["shared"] for item in listing["items"])

    overwrite = client.post(
        "/api/v1/treasury/invoices/business-line/batch",
        json={"invoice_ids": [id1], "business_line_id": lines["coffee"]},
    )
    assert overwrite.status_code == 200, overwrite.text
    assert overwrite.json()["updated"][0]["business_line_id"] == lines["coffee"]

    cleared = client.post(
        "/api/v1/treasury/invoices/business-line/batch",
        json={"invoice_ids": [id1], "business_line_id": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["updated"][0]["business_line_id"] is None
    with session_factory() as db:
        assert db.get(Invoice, id1).business_line_id is None

