"""Index original evidence by verified business period; preserve existing data.

Revision ID: 0036_evidence_period
Revises: 0035_user_phone
"""
from alembic import op
import sqlalchemy as sa

revision = "0036_evidence_period"
down_revision = "0035_user_phone"
branch_labels = None
depends_on = None


def upgrade():
    for name, dtype in (("period_code", sa.String(16)), ("period_source", sa.String(24)),
                        ("period_start", sa.Date()), ("period_end", sa.Date()), ("period_rows", sa.Integer())):
        op.add_column("evidence_files", sa.Column(name, dtype, nullable=True))
    for field in ("period_code", "period_start", "period_end"):
        op.create_index("ix_evidence_files_" + field, "evidence_files", [field])
    # Backfill only from already retained raw rows. No objects, ledger or inventory
    # are deleted or changed. Files without reliable dates stay unclassified.
    from app.modules.evidence.periods import kind_for, record_dates, inferred_code
    conn = op.get_bind()
    cursor = 0
    while True:
        files = conn.execute(sa.text("SELECT id, file_category FROM evidence_files WHERE id > :cursor ORDER BY id LIMIT 100"),
                             {"cursor": cursor}).all()
        if not files:
            break
        for fid, category in files:
            cursor = fid
            kind = kind_for(category)
            if not kind:
                continue
            # Multiple import attempts can refer to one object. Use the union
            # of observed date bounds, but never sum counts across attempts.
            batches = conn.execute(sa.text("SELECT id FROM import_batches WHERE evidence_file_id=:fid ORDER BY id"), {"fid": fid}).scalars().all()
            ranges = []
            for bid in batches:
                raw = conn.execute(sa.text("SELECT raw_data FROM import_raw_rows WHERE batch_id=:bid ORDER BY row_number"), {"bid": bid}).scalars()
                info = record_dates(raw, kind)
                if not info["period_rows"] or info["missing"] or not info["period_start"]:
                    continue
                ranges.append(info)
            if not ranges or len(ranges) != len(batches):
                continue
            start = min(r["period_start"] for r in ranges)
            end = max(r["period_end"] for r in ranges)
            count = ranges[0]["period_rows"] if len(ranges) == 1 else None
            conn.execute(sa.text("""UPDATE evidence_files SET period_code=:code, period_source='legacy_raw',
                period_start=:start, period_end=:end, period_rows=:count WHERE id=:fid"""),
                {"code": inferred_code(start, end), "start": start, "end": end, "count": count, "fid": fid})


def downgrade():
    for field in ("period_code", "period_start", "period_end"):
        op.drop_index("ix_evidence_files_" + field, table_name="evidence_files")
    for field in ("period_rows", "period_end", "period_start", "period_source", "period_code"):
        op.drop_column("evidence_files", field)
