"""Isolated CI drill: seed both databases, then validate independent restored copies.

Never targets a user or provider database. Only disposable loopback CI PostgreSQLs.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import secrets

from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.storage import LocalStorageBackend
from app.modules.coffee import receipt_service
from app.modules.coffee.models import Warehouse
from app.modules.evidence import service as evidence
from app.modules.evidence.consistency import audit_batches
from app.modules.evidence import raw_db
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import Currency, Entity, Uom, User
from app.modules.ledger.models import Account
from app.modules.treasury import invoice_import, service as treasury
from test_invoice_workbook import workbook


def isolated_urls():
    settings = get_settings()
    if settings.app_env != "test" or settings.storage_backend != "local" or not settings.raw_db_enabled:
        raise RuntimeError("Recovery drill requires test environment and local object storage")
    a, b = make_url(settings.test_database_url or settings.database_url), make_url(settings.raw_test_database_url)
    for url, port, name in ((a, 5432, "workos_v2_test"), (b, 5433, "workos_raw_test")):
        if (url.host, url.port, url.database, url.username) != ("127.0.0.1", port, name, "workos") or url.query:
            raise RuntimeError("Unexpected recovery drill target")
    return a, b


def snapshot(engine, schemas):
    result = {}
    with engine.connect() as connection:
        for schema in schemas:
            for table in sorted(inspect(connection).get_table_names(schema=schema)):
                quote = engine.dialect.identifier_preparer.quote
                name = f"{quote(schema)}.{quote(table)}"
                # Small isolated fixture only. Compare every table's row multiset without
                # retaining rows or printing sensitive values.
                count, fingerprint = connection.execute(text(f"""
                    SELECT count(*), md5(coalesce(string_agg(md5(to_jsonb(t)::text), ''
                        ORDER BY md5(to_jsonb(t)::text)), '')) FROM {name} AS t
                """)).one()
                result[f"{schema}.{table}"] = [count, fingerprint]
    return result


def check_originals(engine, storage):
    with Session(engine) as db:
        cursor = 0
        checked = []
        while cursor is not None:
            result = audit_batches(db, storage, after_id=cursor, limit=3)
            for row in result["items"]:
                if row["status"] != "verified":
                    raise RuntimeError(f"Drill source {row['batch_id']} failed: {row['issues']}")
                if row["archived_rows"] != row["raw_rows"]:
                    raise RuntimeError("Expected entire fixture in DB02")
                checked.append([row["batch_id"], row["file_id"], row["raw_rows"]])
            cursor = result["next_after_id"]
        if len(checked) < 3:
            raise RuntimeError("Recovery drill fixture incomplete")
        return checked


def seed(engine, storage):
    token = secrets.token_hex(6)
    with Session(engine) as db:
        entity = Entity(code=f"DR-{token}", name=f"备份演练-{token}", tax_id=f"TEST{token.upper()}", base_currency="CNY")
        user = User(username=f"drill-{token}", display_name="Recovery drill", password_hash="test-only")
        db.add_all([entity, user])
        if not db.get(Currency, "CNY"):
            db.add(Currency(code="CNY", name="人民币", symbol="¥", minor_unit=2))
        if not db.get(Uom, "pcs"):
            db.add(Uom(code="pcs", name="件", decimal_places=0))
        if not db.scalar(select(Account.id).where(Account.code == "1002")):
            db.add(Account(code="1002", name="银行存款", category="asset", normal_side="debit"))
        db.flush()
        warehouse = Warehouse(entity_id=entity.id, code="DR", name="演练仓", warehouse_type="owned")
        db.add(warehouse)
        db.commit()
        actor = CurrentUser(user.id, user.username, user.display_name, None, frozenset({"owner"}), None)
        data = workbook("input", number=f"2026{token}123", entity_name=entity.name, entity_tax_id=entity.tax_id)
        batch = invoice_import.preview_upload(db, storage, data, "invoice.xlsx", "application/xlsx", entity.id, "input", actor)
        assert invoice_import.confirm(db, storage, batch["batch_id"], actor)["created"] == 1
        bank = f"交易日期,交易时间,流水号,本方账户,收支方向,金额,币种\n2026-03-01,12:00:01,{token},001,收入,12.30,CNY\n".encode()
        b, _, _ = evidence.create_import_batch_from_upload(db, storage, data=bank, filename="bank.csv",
            content_type="text/csv", batch_type="bank_statement", entity_id=entity.id, actor=actor)
        evidence.confirm_and_post_import_batch(db, batch_id=b.id, note=None, acknowledge_warnings=True, actor=actor)
        assert treasury.sync_from_posted_imports(db, entity_id=entity.id, actor=actor).bank_transactions_created == 1
        receipt = ("申请单号,货品编号,入库数量,采购总金额,入库日期,往来单位\n"
                   f"{token},SKU-{token},2,24,2026-03-01,供应商\n").encode()
        assert receipt_service.import_erp_goods_receipts(db, entity_id=entity.id, warehouse_id=warehouse.id,
            raw_bytes=receipt, filename="receipt.csv", dry_run=False, auto_confirm=False, actor=actor,
            storage=storage)["created"] == 1


def main():
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["seed", "verify"])
    p.add_argument("--objects", type=Path, required=True)
    p.add_argument("--manifest", type=Path, required=True)
    args = p.parse_args()
    a, b = isolated_urls()
    if args.mode == "verify":
        a = a.set(database="workos_v2_restore_test")
        b = b.set(database="workos_raw_restore_test")
    eng, raw = create_engine(a, hide_parameters=True), create_engine(b, hide_parameters=True)
    raw_db.get_raw_engine = lambda settings=None: raw
    try:
        storage = LocalStorageBackend(args.objects)
        if args.mode == "seed":
            seed(eng, storage)
        data = {"business": snapshot(eng, ["public"]), "raw": snapshot(raw, ["public", "workos_evidence"]),
                "originals": check_originals(eng, storage)}
        if args.mode == "seed":
            args.manifest.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
        else:
            assert data == json.loads(args.manifest.read_text(encoding="utf-8")), "Restored table or original references differ"
        print(f"Recovery drill {args.mode}: {len(data['business'])} DB01 tables, {len(data['raw'])} DB02 tables, {len(data['originals'])} original batches verified")
    finally:
        eng.dispose()
        raw.dispose()


if __name__ == "__main__":
    main()
