from types import SimpleNamespace
import pytest
from app.core.errors import AppError
from app.modules.evidence.raw_payloads import MAX_ROWS, RawPayloadReader, prepare_payloads
from app.modules.evidence.raw_db import RawDatabase, chunks, get_raw_engine, target_url, serialize, digest

def make_rows(batch_id, prepared):
    return [SimpleNamespace(batch_id=batch_id, row_number=i, raw_data=payload, raw_archive_ref=ref)
            for i,(payload,ref) in enumerate(prepared,1)]

def prepare(raw_db, rows, batch=123):
    return prepare_payloads(batch, rows, batch_code="test-"+str(batch), file_sha256="a"*64,
                            enabled=True, raw_db=raw_db)

class MemoryStore:
    """Fault-injection test double; actual PostgreSQL tested separately."""
    def __init__(self):
        self.values={}
    def put_chunks(self, values):
        for v in values:
            self.values[v["sha256"]]=v["payload"]
    def read_chunk(self, key):
        return self.values[key]

def test_archive_preserves_order_and_all_original_cells():
    store=MemoryStore()
    raw=[{"交易日期":"2026-12-01","金额":"0.01","字段":{"明细":[i,None,"001"]}} for i in range(MAX_ROWS+3)]
    prepared=prepare(store,raw)
    assert all(payload=={} and ref for payload,ref in prepared)
    assert len(store.values)==2
    rows=make_rows(123,prepared)
    reader=RawPayloadReader(raw_db=store)
    assert [reader.read(r) for r in rows]==raw
    reader.read(rows[0])["字段"]["明细"][0]=-1
    assert reader.read(rows[0])==raw[0]
    assert prepare(store,raw)==prepared

def test_legacy_and_wrong_row_ref():
    store=MemoryStore()
    raw=[{"发票号码":"000123"}]
    legacy=make_rows(1,prepare_payloads(1,raw,enabled=False))
    assert RawPayloadReader(raw_db=store).read(legacy[0])==raw[0]
    row=make_rows(1,prepare(store,raw,batch=1))[0]
    row.batch_id=2
    with pytest.raises(AppError): RawPayloadReader(raw_db=store).read(row)

def test_missing_or_corrupt_object_fails_closed():
    store=MemoryStore()
    row=make_rows(123,prepare(store,[{"金额":"100"}]))[0]
    key=row.raw_archive_ref["sha256"]
    store.values[key]["rows"][0][1]["金额"]="999"
    with pytest.raises(AppError): RawPayloadReader(raw_db=store).read(row)
    del store.values[key]
    with pytest.raises(AppError): RawPayloadReader(raw_db=store).read(row)

def test_no_sql_reference_when_write_fails():
    class Broken(MemoryStore):
        def put_chunks(self, values): raise RuntimeError("DB02 failed")
    with pytest.raises(AppError): prepare(Broken(),[{"金额":"100"}])

def test_distinct_database_guard():
    settings=SimpleNamespace(app_env="production", raw_database_url="postgresql://user:pwd@db.example.com/postgres", database_url="postgresql://other:pwd@db.example.com/postgres")
    with pytest.raises(RuntimeError): target_url(settings)
    settings.raw_database_url="postgresql://postgres.project2:pwd@region.pooler.supabase.com/postgres"
    settings.database_url="postgresql://postgres.project1:pwd@region.pooler.supabase.com/postgres"
    assert target_url(settings)==settings.raw_database_url
    settings.database_url="postgresql://postgres:pwd@db.project2.supabase.co/postgres"
    with pytest.raises(RuntimeError): target_url(settings)


def test_bounded_bulk_read_keeps_order_and_checks_hash():
    class BulkStore(MemoryStore):
        calls = []
        def read_chunks(self, keys):
            self.calls.append(len(keys))
            return {key: self.values[key] for key in keys}
        def read_chunk(self, key):
            raise AssertionError("Bulk reader must not fall back to a round trip per chunk")
    store = BulkStore()
    raw = [{"index": i} for i in range(MAX_ROWS * 8 + 1)]
    rows = make_rows(123, prepare(store, raw))
    assert list(RawPayloadReader(raw_db=store).iter_rows(rows)) == raw
    assert store.calls == [8, 1]
    key = rows[0].raw_archive_ref["sha256"]
    store.values[key]["rows"][0][1]["index"] = -1
    with pytest.raises(AppError):
        list(RawPayloadReader(raw_db=store).iter_rows(rows))


def test_deployment_guard_preserves_neon_and_requires_dual_cutover():
    from app.core.deployment_targets import production_targets, NEON_HOST, APPROVED_SUPABASE_PROJECTS
    legacy = {"DATABASE_URL": f"postgresql+psycopg://user:password@{NEON_HOST}/neondb?sslmode=require",
              "EXPECTED_NEON_HOST": NEON_HOST}
    assert production_targets(legacy)["provider"] == "neon"
    def pooled(ref):
        return f"postgresql+psycopg://app.{ref}:password@region.pooler.supabase.com:5432/postgres?sslmode=require"
    def direct(ref):
        return f"postgresql+psycopg://migration:password@db.{ref}.supabase.co:5432/postgres?sslmode=require"
    business_ref, raw_ref = APPROVED_SUPABASE_PROJECTS
    env = dict(DB_PROVIDER="supabase", RAW_DB_ENABLED="true", DUAL_DB_CUTOVER_APPROVED="true",
               SUPABASE_BUSINESS_PROJECT_REF=business_ref, SUPABASE_RAW_PROJECT_REF=raw_ref,
               DATABASE_URL=pooled(business_ref), RAW_DATABASE_URL=pooled(raw_ref),
               DATABASE_MIGRATION_URL=direct(business_ref), RAW_MIGRATION_DATABASE_URL=direct(raw_ref))
    assert production_targets(env)["raw_enabled"]
    old_ref = "ldtxfnvfotjuxvmhozqb"
    with pytest.raises(ValueError):
        production_targets({**env, "SUPABASE_BUSINESS_PROJECT_REF": old_ref,
                            "DATABASE_URL": pooled(old_ref), "DATABASE_MIGRATION_URL": direct(old_ref)})
    for patch in ({"DUAL_DB_CUTOVER_APPROVED": ""}, {"RAW_DB_ENABLED": "false"},
                  {"RAW_DATABASE_URL": pooled(business_ref)}, {"RAW_MIGRATION_DATABASE_URL": direct(business_ref)},
                  {"RAW_DATABASE_URL": pooled(raw_ref) + "&host=other.example"},
                  {"RAW_DATABASE_URL": pooled(raw_ref).replace("sslmode=require", "sslmode=disable")},
                  {"RAW_DATABASE_URL": pooled(raw_ref).replace(":5432", ":6543")},
                  {"SUPABASE_RAW_PROJECT_REF": business_ref}):
        with pytest.raises(ValueError):
            production_targets({**env, **patch})


def test_readonly_backup_object_copy_rejects_corrupt_and_unexpected_keys(tmp_path):
    import hashlib
    import io
    from app.core.storage import sharded_object_key
    from app.ops.backup_dual import copy_originals
    data = b"immutable original"
    sha = hashlib.sha256(data).hexdigest()
    key = sharded_object_key(sha)
    class FakeR2:
        def __init__(self, payload=data, object_key=key):
            self.payload = payload
            self.key = object_key
        def get_paginator(self, action):
            assert action == "list_objects_v2"
            return self
        def paginate(self, **kwargs):
            return [{"Contents": [{"Key": self.key, "Size": len(data)}]}]
        def get_object(self, **kwargs):
            return {"Body": io.BytesIO(self.payload)}
    root = tmp_path / "good"
    assert copy_originals(FakeR2(), "test", root) == [{"key": key, "size": len(data), "sha256": sha}]
    assert (root / key).read_bytes() == data
    # An already verified immutable file is reused without another R2 GET.
    reuse = FakeR2()
    reuse.get_object = lambda **kw: pytest.fail("unnecessary object download")
    other = tmp_path / "reuse"
    assert copy_originals(reuse, "test", other, root)[0]["sha256"] == sha
    assert (other / key).read_bytes() == data
    with pytest.raises(RuntimeError):
        copy_originals(FakeR2(b"x" * len(data)), "test", tmp_path / "corrupt")
    with pytest.raises(RuntimeError):
        copy_originals(FakeR2(object_key="../escape"), "test", tmp_path / "bad")


def test_backup_completion_manifest_only_after_all_steps(tmp_path, monkeypatch):
    import json
    from app.ops import backup_dual
    order = []
    monkeypatch.setattr(backup_dual, "targets", lambda env: (["database1", "database2"], "https://example.invalid", "test"))
    def dump(url, path, schemas):
        order.append(url)
        path.write_bytes(url.encode())
        return {"file": path.name, "size": path.stat().st_size, "sha256": backup_dual.sha256_file(path)}
    monkeypatch.setattr(backup_dual, "dump_db", dump)
    monkeypatch.setattr(backup_dual.boto3, "client", lambda *a, **kw: object())
    def failed(*args):
        order.append("originals")
        raise RuntimeError("missing object")
    monkeypatch.setattr(backup_dual, "copy_originals", failed)
    env = {"R2_BACKUP_ACCESS_KEY_ID": "test", "R2_BACKUP_SECRET_ACCESS_KEY": "test"}
    with pytest.raises(RuntimeError):
        backup_dual.backup(tmp_path, env)
    assert order == ["database1", "database2", "originals"]
    assert not list(tmp_path.glob("workos-*"))
    assert not list(tmp_path.glob(".workos-incomplete-*/manifest.json"))
    monkeypatch.setattr(backup_dual, "copy_originals", lambda *a: [])
    result = backup_dual.backup(tmp_path, env)
    manifest = json.loads((result / "manifest.json").read_text())
    assert manifest["restoration_verified"] is False
    assert len(manifest["databases"]) == 2
    assert (result / "business.dump").is_file() and (result / "raw.dump").is_file()
