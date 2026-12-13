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
    from app.core.deployment_targets import production_targets, NEON_HOST
    legacy = {"DATABASE_URL": f"postgresql+psycopg://user:password@{NEON_HOST}/neondb?sslmode=require",
              "EXPECTED_NEON_HOST": NEON_HOST}
    assert production_targets(legacy)["provider"] == "neon"
    def pooled(ref):
        return f"postgresql+psycopg://app.{ref}:password@region.pooler.supabase.com:5432/postgres?sslmode=require"
    def direct(ref):
        return f"postgresql+psycopg://migration:password@db.{ref}.supabase.co:5432/postgres?sslmode=require"
    env = dict(DB_PROVIDER="supabase", RAW_DB_ENABLED="true", DUAL_DB_CUTOVER_APPROVED="true",
               SUPABASE_BUSINESS_PROJECT_REF="project1", SUPABASE_RAW_PROJECT_REF="project2",
               DATABASE_URL=pooled("project1"), RAW_DATABASE_URL=pooled("project2"),
               DATABASE_MIGRATION_URL=direct("project1"), RAW_MIGRATION_DATABASE_URL=direct("project2"))
    assert production_targets(env)["raw_enabled"]
    for patch in ({"DUAL_DB_CUTOVER_APPROVED": ""}, {"RAW_DB_ENABLED": "false"},
                  {"RAW_DATABASE_URL": pooled("project1")}, {"RAW_MIGRATION_DATABASE_URL": direct("project1")},
                  {"RAW_DATABASE_URL": pooled("project2") + "&host=other.example"},
                  {"RAW_DATABASE_URL": pooled("project2").replace("sslmode=require", "sslmode=disable")},
                  {"RAW_DATABASE_URL": pooled("project2").replace(":5432", ":6543")},
                  {"SUPABASE_RAW_PROJECT_REF": "project1"}):
        with pytest.raises(ValueError):
            production_targets({**env, **patch})
