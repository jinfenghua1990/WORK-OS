"""Resume one previously authorized R2 upload via the normal application pipeline."""
import os

from sqlalchemy import select

from app.core.config import get_settings
from app.core.deployment_targets import (APPROVED_SUPABASE_PROJECTS, WORKOS_SUPABASE_SINGLE_REF,
                                         single_database_runtime, supabase_url, validate_live_runtime)
from app.core.errors import AppError
from app.core.storage import get_storage_backend
from app.modules.evidence.models import EvidenceFile, ImportBatch
from app.modules.evidence.service import process_archived_evidence_file
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import Role, User, UserRole


def resume(db, storage, file_id):
    ef = db.get(EvidenceFile, file_id)
    if not ef or ef.storage_backend != "r2" or storage.backend_name != "r2":
        raise ValueError("Expected an R2 original")
    kind = ef.file_category.removeprefix("import_")
    if kind not in ("bank_statement", "sales_ledger"):
        raise ValueError("Unsupported original")
    batches = db.scalars(select(ImportBatch).where(ImportBatch.evidence_file_id == file_id)).all()
    if not any(b.batch_type == "archive_raw" for b in batches) or any(
        b.status == "rejected" or b.batch_type not in ("archive_raw", kind) for b in batches
    ):
        raise ValueError("Review required")
    # Only continue owner uploads. Identify automation explicitly in the audit log.
    owner = db.scalar(select(User).join(UserRole, UserRole.user_id == User.id)
                      .join(Role, Role.id == UserRole.role_id)
                      .where(User.id == ef.uploaded_by, User.is_active.is_(True), Role.code == "owner"))
    if owner is None:
        raise ValueError("Owner upload required")
    actor = CurrentUser(owner.id, "system:evidence-resume", "自动续处理", None, frozenset(), None)
    return process_archived_evidence_file(db, storage, evidence_file=ef, batch_type=kind, actor=actor)


def main():
    cfg = get_settings()
    if cfg.app_env != "production" or cfg.r2_bucket != "work-os-production":
        raise ValueError("Invalid target")
    if cfg.raw_db_enabled:
        supabase_url(cfg.database_url, APPROVED_SUPABASE_PROJECTS[0])
        supabase_url(cfg.raw_database_url, APPROVED_SUPABASE_PROJECTS[1])
    elif single_database_runtime(cfg):
        # Original rows live inline in the approved single business database (Supabase, Q4 self_hosted, or Neon).
        if getattr(cfg, "db_provider", "supabase") == "supabase":
            supabase_url(cfg.database_url, WORKOS_SUPABASE_SINGLE_REF)
        else:
            validate_live_runtime(cfg)
    else:
        raise ValueError("Invalid target")
    from app.core.database import SessionLocal
    with SessionLocal() as db:
        batch = resume(db, get_storage_backend(cfg), int(os.environ["FILE_ID"]))
        print(f"Batch {batch.id} status={batch.status} rows={batch.total_rows} errors={batch.error_rows}")
        if batch.status not in ("posted", "dedup_archived"):
            raise SystemExit("Review required")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # No original rows, connection strings or SQL parameters in CI output.
        code = exc.code if isinstance(exc, AppError) else type(exc).__name__
        raise SystemExit(f"Evidence recovery stopped: {code}") from None
