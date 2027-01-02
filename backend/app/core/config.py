from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ENV_FILE = REPO_ROOT / ".env"


class Settings(BaseSettings):
    """Application settings loaded from environment or root .env file."""

    model_config = SettingsConfigDict(
        env_file=str(DEFAULT_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "work-os"
    app_version: str = "2.0.0-stage0"
    app_env: Literal["development", "test", "production"] = "development"
    app_host: str = "127.0.0.1"
    app_port: int = 8086

    # Client-address attribution. Google's edge appends <client-ip>,<its own
    # forwarding-rule ip> to X-Forwarded-For, so the caller is one entry before
    # the edge's own hops. Raise this if another managed proxy is put in front.
    trusted_edge_hops: int = Field(default=1, ge=0, le=8)
    # None = honour X-Forwarded-For only behind the managed Google edge; on a
    # direct local install the header is caller-controlled and must be ignored.
    trust_forwarded_for: bool | None = None

    # Optional, explicitly enabled local read-only LemonCloud connection.
    lemonclaw_read_enabled: bool = False
    lemonclaw_subject_auto_refresh: bool = True
    lemonclaw_subject_refresh_seconds: int = Field(default=21600, ge=3600)
    lemonclaw_allow_production_read: bool = False
    lemonclaw_cloud_bootstrap: bool = False
    lemonclaw_api_key: str | None = Field(default=None, repr=False)
    lemonclaw_launcher_path: str | None = None
    lemonclaw_expected_asid: str | None = None
    lemonclaw_expected_serviceid: str | None = None
    lemonclaw_entity_id: int | None = None
    lemonclaw_invoice_live_enabled: bool = False
    lemonclaw_invoice_eiscid: str | None = None
    # Ceiling on paginated read-only LemonClaw calls. The provider returns at
    # most `page_size` rows per page, so this bounds a single report to
    # `lemonclaw_max_pages * page_size` rows. It must stay high enough for a
    # real month: a cap that a normal period exceeds turns every scheduled run
    # into a permanent failure instead of a completed read.
    lemonclaw_max_pages: int = Field(default=200, ge=1, le=2000)
    # A period that stays truncated after this many attempts is escalated to a
    # human instead of being retried by every scheduled run forever.
    lemonclaw_truncated_retry_limit: int = Field(default=3, ge=1, le=50)

    database_url: str = Field(...)
    db_provider: Literal["supabase", "self_hosted", "neon"] = "supabase"
    test_database_url: str | None = None
    # Defaults match SQLAlchemy's existing pool behavior.
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_max_overflow: int = Field(default=10, ge=0, le=50)
    db_pool_timeout: float = Field(default=30, gt=0, le=120)
    db_pool_recycle: int = Field(default=-1, ge=-1)
    db_pool_use_lifo: bool = False
    db_pool_pre_ping: bool = True
    request_performance_logging: bool = True
    # Internal decimal-MB budgets; configurable, not a provider quota.
    db_capacity_mb: int = Field(default=500, ge=1, le=1000000)
    raw_db_capacity_mb: int = Field(default=500, ge=1, le=1000000)

    # Raw evidence DB is independent of the business DB. Opt-in after both schemas are deployed.
    raw_database_url: str | None = None
    raw_cleanup_database_url: str | None = Field(default=None, repr=False)
    raw_test_database_url: str | None = None
    raw_db_enabled: bool = False
    raw_db_pool_size: int = Field(default=2, ge=1, le=20)
    raw_db_max_overflow: int = Field(default=2, ge=0, le=20)
    raw_db_pool_timeout: float = Field(default=15, gt=0, le=120)
    raw_db_pool_recycle: int = Field(default=-1, ge=-1)
    raw_db_pool_pre_ping: bool = True
    storage_backend: Literal["local", "r2"] = "local"
    evidence_max_upload_bytes: int = Field(default=64 * 1024 * 1024, ge=1024)
    local_storage_root: Path = Path("./.local/storage")

    r2_endpoint_url: str | None = None
    r2_bucket: str | None = None
    r2_access_key_id: str | None = None
    r2_secret_access_key: str | None = None
    r2_region: str = "auto"

    base_currency: str = "CNY"
    auth_secret_key: str = Field(min_length=16)
    # Solo-owner mode: when enabled, users holding the `owner` role can directly
    # approve/reject/post their own ledger & treasury actions without switching to
    # a second account (every action remains fully audited in audit_logs).
    # Defaults to True outside `test` env so a solo manager is never locked out.
    allow_owner_self_approval: bool | None = None

    @property
    def owner_self_approval_enabled(self) -> bool:
        if self.allow_owner_self_approval is not None:
            return self.allow_owner_self_approval
        return self.app_env != "test"

    @field_validator("database_url", "test_database_url", "raw_database_url", "raw_test_database_url", "raw_cleanup_database_url")
    @classmethod
    def reject_non_postgres(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        url = make_url(value.strip())
        if url.get_backend_name() != "postgresql":
            raise ValueError("Work-OS 2.0 requires a PostgreSQL database URL.")
        rootcert = url.query.get("sslrootcert")
        if rootcert and rootcert != "system" and not Path(rootcert).is_file():
            url = url.update_query_dict({"sslmode": "require"}).difference_update_query(["sslrootcert"])
        return url.render_as_string(hide_password=False)

    @field_validator("base_currency")
    @classmethod
    def validate_currency(cls, value: str) -> str:
        code = value.strip().upper()
        if len(code) != 3 or not code.isalpha():
            raise ValueError("base_currency must be a 3-letter ISO currency code")
        return code

    @model_validator(mode="after")
    def validate_storage_config(self) -> "Settings":
        if self.raw_db_enabled and not (self.raw_test_database_url if self.app_env == "test" else self.raw_database_url):
            raise ValueError("RAW_DB_ENABLED requires a distinct raw evidence database URL")
        if self.storage_backend == "r2":
            missing = [
                name
                for name, val in (
                    ("R2_ENDPOINT_URL", self.r2_endpoint_url),
                    ("R2_BUCKET", self.r2_bucket),
                    ("R2_ACCESS_KEY_ID", self.r2_access_key_id),
                    ("R2_SECRET_ACCESS_KEY", self.r2_secret_access_key),
                )
                if not val or not val.strip()
            ]
            if missing:
                raise ValueError(f"R2 storage backend requires: {', '.join(missing)}")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
