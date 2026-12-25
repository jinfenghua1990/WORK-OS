"""Shared import queue, with transient file bytes and per-user history."""
from alembic import op

revision = "0061_shared_import_queue"
down_revision = "0060_remove_gift_inventory_concept"
branch_labels = depends_on = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE workos_import_jobs (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            uid bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            family text NOT NULL CHECK (family IN ('structured','import','invoice')),
            kind text NOT NULL, name text NOT NULL, settings text, entity bigint,
            data bytea, state text NOT NULL DEFAULT 'queued'
                CHECK (state IN ('queued','running','done','error')),
            detail text NOT NULL DEFAULT '',
            created_at timestamptz NOT NULL DEFAULT now(),
            started_at timestamptz, finished_at timestamptz,
            legacy_key text UNIQUE,
            CHECK ((state IN ('queued','running')) = (data IS NOT NULL))
        )
    """)
    op.execute("CREATE INDEX workos_jobs_pending ON workos_import_jobs(family,id) WHERE state='queued'")
    op.execute("CREATE INDEX workos_jobs_history ON workos_import_jobs(uid,family,id DESC)")
    op.execute("REVOKE ALL ON workos_import_jobs FROM PUBLIC")
    op.execute("ALTER TABLE workos_import_jobs ENABLE ROW LEVEL SECURITY")
    op.execute("""DO $$ DECLARE who text; BEGIN
        FOR who IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon','authenticated') LOOP
            EXECUTE format('REVOKE ALL ON workos_import_jobs FROM %I',who);
        END LOOP;
    END $$""")


def downgrade():
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT FROM workos_import_jobs WHERE state IN ('queued','running')) THEN
            RAISE EXCEPTION 'Unfinished imports';
        END IF;
    END $$""")
    op.drop_table("workos_import_jobs")
