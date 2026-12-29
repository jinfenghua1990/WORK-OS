"""Comprehensive migration, model, and HTTP integration tests for cloud_invoice_items."""
from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace

from alembic.config import Config as AlembicConfig
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import BigInteger, create_engine, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB, insert as real_pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import get_db
from app.main import app
from app.modules.foundation.deps import CurrentUser, get_current_user
from app.modules.foundation.models import AuditLog, Entity, User
from app.modules.tax_integration import router as tax_router
from app.modules.tax_integration.models import CloudInvoiceItem

BACKEND_DIR = Path(__file__).resolve().parents[1]


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "JSON"


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_type, _compiler, **_kw):
    return "INTEGER"


def _make_actor(*roles: str, user_id: int = 1, username: str = "tester") -> CurrentUser:
    return CurrentUser(
        id=user_id,
        username=username,
        display_name=username,
        email=f"{username}@test.local",
        roles=frozenset(roles),
        ip_address="127.0.0.1",
    )


class _PostgresGuardSqliteInsert:
    """Test-only adapter that validates real PG upsert SQL and executes via SQLite upsert."""

    def __init__(self, table):
        self._table = table
        self._pg_stmt = real_pg_insert(table)
        self._sqlite_stmt = sqlite_insert(table)
        self._rows: list[dict] = []

    def values(self, rows):
        self._rows = list(rows)
        keys = [(row["entity_id"], row["source_key"]) for row in self._rows]
        assert len(keys) == len(set(keys)), "Duplicate (entity_id, source_key) would trigger PostgreSQL CardinalityViolation"
        self._pg_stmt = self._pg_stmt.values(self._rows)
        self._sqlite_stmt = self._sqlite_stmt.values(self._rows)
        return self

    @property
    def excluded(self):
        return self._sqlite_stmt.excluded

    def on_conflict_do_update(self, *, constraint: str, set_: dict):
        assert constraint == "uq_cloud_invoice_item_source"
        pg_set = {
            k: (getattr(self._pg_stmt.excluded, k) if getattr(v, "table", None) is self._sqlite_stmt.excluded else v)
            for k, v in set_.items()
        }
        compiled = self._pg_stmt.on_conflict_do_update(constraint=constraint, set_=pg_set).compile(
            dialect=postgresql.dialect()
        )
        sql_text = str(compiled)
        assert "ON CONFLICT ON CONSTRAINT uq_cloud_invoice_item_source DO UPDATE SET" in sql_text
        assert "synced_at = now()" in sql_text
        return self._sqlite_stmt.on_conflict_do_update(
            index_elements=["entity_id", "source_key"],
            set_=set_,
        )


@pytest.fixture
def client_ctx(monkeypatch):
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    for tbl in (User.__table__, Entity.__table__, AuditLog.__table__, CloudInvoiceItem.__table__):
        tbl.create(bind=engine, checkfirst=True)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    seed = SessionLocal()
    active_user = User(id=1, username="clerk", display_name="财务专员", password_hash="test-only", is_active=True)
    entity_a = Entity(id=1, code="ENT-A", name="启用主体A", tax_id="91330100MA2000000A", base_currency="CNY", is_active=True)
    entity_b = Entity(id=2, code="ENT-B", name="启用主体B", tax_id="91330100MA2000000B", base_currency="CNY", is_active=True)
    entity_inactive = Entity(
        id=3, code="ENT-OFF", name="停用主体", tax_id="91330100MA2000000C", base_currency="CNY", is_active=False
    )
    seed.add_all([active_user, entity_a, entity_b, entity_inactive])
    seed.commit()
    seed.close()

    actor_box = {"current": _make_actor("finance_clerk", user_id=1, username="clerk")}

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    def override_get_current_user():
        return actor_box["current"]

    monkeypatch.setattr(tax_router, "pg_insert", lambda table: _PostgresGuardSqliteInsert(table))
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_get_current_user
    try:
        with TestClient(app) as client:
            yield SimpleNamespace(client=client, session_factory=SessionLocal, actor_box=actor_box)
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user, None)
        engine.dispose()


def test_alembic_0062_migration_chain_and_model_match():
    alembic_cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    script_dir = ScriptDirectory.from_config(alembic_cfg)

    heads = script_dir.get_heads()
    assert heads == ["0062_cloud_invoice_items"]

    rev_0062 = script_dir.get_revision("0062_cloud_invoice_items")
    assert rev_0062 is not None
    assert rev_0062.down_revision == "0061_shared_import_queue"

    revisions = list(script_dir.walk_revisions(base="base", head="heads"))
    assert revisions[0].revision == "0062_cloud_invoice_items"
    assert revisions[1].revision == "0061_shared_import_queue"

    table = CloudInvoiceItem.__table__
    expected_columns = {
        "id",
        "entity_id",
        "source_key",
        "item_name",
        "default_rate",
        "tax_classification_code",
        "tax_classification_short_name",
        "spec",
        "unit",
        "usage",
        "source",
        "synced_at",
    }
    assert set(table.columns.keys()) == expected_columns
    unique_names = {c.name for c in table.constraints if getattr(c, "name", None)}
    assert "uq_cloud_invoice_item_source" in unique_names
    index_names = {idx.name for idx in table.indexes}
    assert "ix_cloud_invoice_items_entity_id" in index_names

    buf = io.StringIO()
    ctx = MigrationContext.configure(
        dialect_name="postgresql",
        opts={"as_sql": True, "output_buffer": buf},
    )
    with Operations.context(ctx):
        rev_0062.module.upgrade()
        rev_0062.module.downgrade()

    ddl = buf.getvalue()
    assert "CREATE TABLE cloud_invoice_items" in ddl
    assert "CONSTRAINT uq_cloud_invoice_item_source UNIQUE (entity_id, source_key)" in ddl
    assert "CREATE INDEX ix_cloud_invoice_items_entity_id ON cloud_invoice_items (entity_id)" in ddl
    assert "ALTER TABLE public.cloud_invoice_items ENABLE ROW LEVEL SECURITY" in ddl
    assert "DROP INDEX ix_cloud_invoice_items_entity_id" in ddl
    assert "DROP TABLE cloud_invoice_items" in ddl


def test_get_cloud_invoice_items_empty_and_sorted(client_ctx):
    resp = client_ctx.client.get("/api/v1/tax-integration/cloud-invoice/items", params={"entity_id": 1})
    assert resp.status_code == 200
    body = resp.json()
    assert body["items"] == []
    assert body["sync_available"] is False
    assert body["sync_note"]

    sync_resp = client_ctx.client.post(
        "/api/v1/tax-integration/cloud-invoice/items/sync",
        json={
            "entity_id": 1,
            "items": [
                {"source_key": "k-z", "item_name": "Z项目", "default_rate": "6%", "tax_classification_code": "3040100000000000000"},
                {"source_key": "k-a2", "item_name": "A项目", "default_rate": "13%", "tax_classification_code": "1030203030000000000"},
                {"source_key": "k-a1", "item_name": "A项目", "default_rate": "6%", "tax_classification_code": "3040303000000000000"},
            ],
        },
    )
    assert sync_resp.status_code == 200

    # Sync a different item into entity 2 to verify isolation
    other_resp = client_ctx.client.post(
        "/api/v1/tax-integration/cloud-invoice/items/sync",
        json={
            "entity_id": 2,
            "items": [{"source_key": "k-e2", "item_name": "主体B专属项目", "default_rate": "6%"}],
        },
    )
    assert other_resp.status_code == 200

    list_resp = client_ctx.client.get("/api/v1/tax-integration/cloud-invoice/items", params={"entity_id": 1})
    assert list_resp.status_code == 200
    items = list_resp.json()["items"]
    assert [it["item_name"] for it in items] == ["A项目", "A项目", "Z项目"]
    assert items[0]["id"] < items[1]["id"]
    assert all(it["source_key"] != "k-e2" for it in items)


def test_post_sync_insert_update_dedup_and_audit_log(client_ctx):
    # Initial insert with duplicate source_key in the same batch (including whitespace variant)
    resp1 = client_ctx.client.post(
        "/api/v1/tax-integration/cloud-invoice/items/sync",
        json={
            "entity_id": 1,
            "items": [
                {
                    "source_key": " item-001 ",
                    "item_name": "旧名称",
                    "default_rate": "6%",
                    "tax_classification_code": "3040303000000000000",
                    "usage": "旧用途",
                },
                {
                    "source_key": "item-001",
                    "item_name": "*会议展览服务*会议服务费",
                    "default_rate": "6%",
                    "tax_classification_code": "3040303000000000000",
                    "tax_classification_short_name": "会议展览服务",
                    "usage": "会务收入",
                },
                {
                    "source_key": "item-002",
                    "item_name": "*软饮料*速溶咖啡",
                    "default_rate": "13%",
                    "tax_classification_code": "1030203030000000000",
                    "usage": "咖啡销售",
                },
            ],
        },
    )
    assert resp1.status_code == 200
    assert resp1.json() == {"ok": True, "upserted": 2, "source": "authorized_client"}

    # Subsequent sync updates item-001 and adds item-003
    resp2 = client_ctx.client.post(
        "/api/v1/tax-integration/cloud-invoice/items/sync",
        json={
            "entity_id": 1,
            "items": [
                {
                    "source_key": "item-001",
                    "item_name": "*会议展览服务*会务服务费(更新)",
                    "default_rate": "6%",
                    "tax_classification_code": "3040303000000000000",
                    "usage": "会务项目更新",
                },
                {
                    "source_key": "item-003",
                    "item_name": "*企业管理服务*咨询费",
                    "default_rate": "6%",
                    "tax_classification_code": "3040801000000000000",
                },
            ],
        },
    )
    assert resp2.status_code == 200
    assert resp2.json() == {"ok": True, "upserted": 2, "source": "authorized_client"}

    listed = client_ctx.client.get("/api/v1/tax-integration/cloud-invoice/items", params={"entity_id": 1}).json()["items"]
    by_key = {row["source_key"]: row for row in listed}
    assert set(by_key.keys()) == {"item-001", "item-002", "item-003"}
    assert by_key["item-001"]["item_name"] == "*会议展览服务*会务服务费(更新)"
    assert by_key["item-001"]["usage"] == "会务项目更新"

    db = client_ctx.session_factory()
    try:
        audits = db.scalars(
            select(AuditLog)
            .where(AuditLog.action == "tax.cloud_invoice_items.sync")
            .order_by(AuditLog.id.asc())
        ).all()
        assert len(audits) == 2
        assert audits[0].actor_username == "clerk"
        assert audits[0].resource_type == "entity"
        assert audits[0].resource_id == "1"
        assert audits[0].after_snapshot["submitted"] == 3
        assert audits[0].after_snapshot["upserted"] == 2
        assert audits[0].after_snapshot["deduplicated"] == 1
        assert audits[1].after_snapshot["submitted"] == 2
        assert audits[1].after_snapshot["upserted"] == 2
        assert audits[1].after_snapshot["deduplicated"] == 0
    finally:
        db.close()


def test_post_sync_validation_422(client_ctx):
    # Empty items list -> Pydantic 422
    r_empty = client_ctx.client.post(
        "/api/v1/tax-integration/cloud-invoice/items/sync",
        json={"entity_id": 1, "items": []},
    )
    assert r_empty.status_code == 422

    # Whitespace-only source_key -> AppError 422
    r_blank_key = client_ctx.client.post(
        "/api/v1/tax-integration/cloud-invoice/items/sync",
        json={"entity_id": 1, "items": [{"source_key": "   ", "item_name": "服务费"}]},
    )
    assert r_blank_key.status_code == 422
    assert r_blank_key.json()["code"] == "INVOICE_ITEM_REQUIRED"

    # Whitespace-only item_name -> AppError 422
    r_blank_name = client_ctx.client.post(
        "/api/v1/tax-integration/cloud-invoice/items/sync",
        json={"entity_id": 1, "items": [{"source_key": "k1", "item_name": "   "}]},
    )
    assert r_blank_name.status_code == 422
    assert r_blank_name.json()["code"] == "INVOICE_ITEM_REQUIRED"

    # Non-positive entity_id -> Pydantic 422
    r_bad_entity = client_ctx.client.post(
        "/api/v1/tax-integration/cloud-invoice/items/sync",
        json={"entity_id": 0, "items": [{"source_key": "k1", "item_name": "服务费"}]},
    )
    assert r_bad_entity.status_code == 422


def test_rbac_403_enforcement(client_ctx):
    # viewer/auditor can GET, cannot POST sync
    for role in ("viewer", "auditor"):
        client_ctx.actor_box["current"] = _make_actor(role, user_id=2, username=role)
        r_get = client_ctx.client.get("/api/v1/tax-integration/cloud-invoice/items", params={"entity_id": 1})
        assert r_get.status_code == 200
        r_post = client_ctx.client.post(
            "/api/v1/tax-integration/cloud-invoice/items/sync",
            json={"entity_id": 1, "items": [{"source_key": "k1", "item_name": "服务费"}]},
        )
        assert r_post.status_code == 403
        assert r_post.json()["code"] == "FORBIDDEN"

    # unrelated role cannot GET or POST
    client_ctx.actor_box["current"] = _make_actor("guest", user_id=3, username="guest")
    assert client_ctx.client.get("/api/v1/tax-integration/cloud-invoice/items", params={"entity_id": 1}).status_code == 403
    assert (
        client_ctx.client.post(
            "/api/v1/tax-integration/cloud-invoice/items/sync",
            json={"entity_id": 1, "items": [{"source_key": "k1", "item_name": "服务费"}]},
        ).status_code
        == 403
    )

    # write roles succeed
    for role in ("owner", "finance_approver", "finance_clerk"):
        client_ctx.actor_box["current"] = _make_actor(role, user_id=1, username=role)
        r_ok = client_ctx.client.post(
            "/api/v1/tax-integration/cloud-invoice/items/sync",
            json={"entity_id": 1, "items": [{"source_key": f"k-{role}", "item_name": f"项目-{role}"}]},
        )
        assert r_ok.status_code == 200


def test_invalid_or_inactive_entity_id_rejected(client_ctx):
    # Non-existent entity_id -> ENTITY_INVALID (422, consistent with all tax_integration endpoints)
    for bad_entity_id in (999999, 3):
        r_get = client_ctx.client.get(
            "/api/v1/tax-integration/cloud-invoice/items",
            params={"entity_id": bad_entity_id},
        )
        assert r_get.status_code == 422
        assert r_get.json()["code"] == "ENTITY_INVALID"

        r_post = client_ctx.client.post(
            "/api/v1/tax-integration/cloud-invoice/items/sync",
            json={"entity_id": bad_entity_id, "items": [{"source_key": "k1", "item_name": "服务费"}]},
        )
        assert r_post.status_code == 422
        assert r_post.json()["code"] == "ENTITY_INVALID"
