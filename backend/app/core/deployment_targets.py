"""Production deployment target guard. No connections, writes, or credential output."""
from __future__ import annotations

import os
import re
from pathlib import Path

from sqlalchemy.engine import make_url

NEON_HOST = "ep-calm-poetry-bib77h2p-pooler.c-5.ap-southeast-1.aws.neon.tech"
WORKOS_NEON_HOST = "ep-red-resonance-biic3rj8.c-5.ap-southeast-1.aws.neon.tech"
WORKOS_SUPABASE_SINGLE_REF = "wmfdbjlugftvftketftp"
APPROVED_SUPABASE_PROJECTS = ("moltgkfigzzpnpcbhmxt", "zkklsljbsnxxdjaydbxt")
ROUTING_PARAMS = {"host", "hostaddr", "port", "service", "servicefile", "dbname", "database", "user", "password", "options"}


def checked_url(value):
    if not value:
        raise ValueError("Required database URL is missing")
    try:
        url = make_url(value.strip())
    except Exception:
        raise ValueError("Invalid database URL") from None
    if not url.drivername.startswith("postgresql") or not url.host or not url.database:
        raise ValueError("Invalid PostgreSQL target")
    if ROUTING_PARAMS.intersection(k.lower() for k in url.query):
        raise ValueError("Database URL contains forbidden connection overrides")
    rootcert = url.query.get("sslrootcert")
    if rootcert and rootcert != "system" and not Path(rootcert).is_file():
        url = url.update_query_dict({"sslmode": "require"}).difference_update_query(["sslrootcert"])
    return url


def supabase_project(url):
    host = (url.host or "").lower()
    direct = re.fullmatch(r"db\.([a-z0-9]+)\.supabase\.co", host)
    if direct:
        return direct.group(1)
    if host.endswith(".pooler.supabase.com") and url.username:
        return url.username.rsplit(".", 1)[1] if "." in url.username else None
    return None


def same_database(a, b):
    x, y = supabase_project(a), supabase_project(b)
    if x or y:
        return bool(x and y and x == y and a.database == b.database)
    return ((a.host or "").lower(), a.port or 5432, a.database) == ((b.host or "").lower(), b.port or 5432, b.database)


def single_database_runtime(settings) -> bool:
    """True when original rows are stored inline in the approved single database.

    Supports the approved Supabase single database as well as self-hosted Q4 and
    Neon single-database deployments (``RAW_DB_ENABLED=false``). Legacy dual
    Supabase mode remains false because it stores originals separately.
    """
    if getattr(settings, "raw_db_enabled", False):
        return False
    provider = getattr(settings, "db_provider", "supabase")
    try:
        url = checked_url(settings.database_url)
    except ValueError:
        return False
    if provider in ("self_hosted", "neon"):
        return True
    if provider != "supabase":
        return False
    return supabase_project(url) == WORKOS_SUPABASE_SINGLE_REF


def raw_archive_ready(settings) -> bool:
    """Whether original parsed rows can be persisted for the current runtime.

    Dual-database mode archives rows in the separate Originals store; the
    approved single database keeps them inline in the business database. A
    non-production runtime may also keep them inline.
    """
    if getattr(settings, "raw_db_enabled", False):
        return True
    if getattr(settings, "app_env", "development") != "production":
        return True
    return single_database_runtime(settings)


def supabase_url(value, expected, *, migration=False):
    url = checked_url(value)
    if not expected or supabase_project(url) != expected or url.database != "postgres":
        raise ValueError("Unexpected Supabase project or database")
    if url.query.get("sslmode") not in ("require", "verify-ca", "verify-full"):
        raise ValueError("Supabase production connections must require TLS")
    if url.port not in (None, 5432):
        raise ValueError("Production requires a direct or session connection until transaction pooling is separately verified")
    return url


def validate_live_runtime(settings):
    """Validate approved dual-database runtime (Supabase default, or explicit self_hosted PostgreSQL)."""
    if settings.app_env == "test":
        raise ValueError("Test configuration cannot launch the live application")
    if getattr(settings, "db_provider", "supabase") == "neon":
        neon_single_targets({"DATABASE_URL": settings.database_url, "RAW_DB_ENABLED": str(settings.raw_db_enabled).lower()})
        if (settings.storage_backend != "r2" or settings.r2_bucket != "work-os-production"
                or (settings.r2_endpoint_url or "").rstrip("/") !=
                "https://6023c5c1a7870ab69144389d71bca0a8.r2.cloudflarestorage.com"):
            raise ValueError("Live application requires the shared production R2 bucket")
        return
    if single_database_runtime(settings):
        provider = getattr(settings, "db_provider", "supabase")
        if provider == "self_hosted":
            # Self-hosted Q4 single-database mode may use local or R2 storage.
            checked_url(settings.database_url)
            return
        supabase_url(settings.database_url, WORKOS_SUPABASE_SINGLE_REF)
        if (settings.storage_backend != "r2" or settings.r2_bucket != "work-os-production"
                or (settings.r2_endpoint_url or "").rstrip("/") !=
                "https://6023c5c1a7870ab69144389d71bca0a8.r2.cloudflarestorage.com"):
            raise ValueError("Live application requires the shared production R2 bucket")
        return
    if not settings.raw_db_enabled:
        raise ValueError("Live application requires the approved dual databases")
    if getattr(settings, "db_provider", "supabase") == "self_hosted":
        business = checked_url(settings.database_url)
        raw = checked_url(settings.raw_database_url)
        if same_database(business, raw):
            raise ValueError("Self-hosted mode requires distinct business and raw databases")
        return
    business_ref, raw_ref = APPROVED_SUPABASE_PROJECTS
    supabase_url(settings.database_url, business_ref)
    supabase_url(settings.raw_database_url, raw_ref)
    if (settings.storage_backend != "r2"
            or settings.r2_bucket != "work-os-production"
            or (settings.r2_endpoint_url or "").rstrip("/") !=
            "https://6023c5c1a7870ab69144389d71bca0a8.r2.cloudflarestorage.com"):
        raise ValueError("Live application requires the shared production R2 bucket")


def neon_single_targets(env):
    """Validate the designated Neon production endpoint and derive its direct migration URL."""
    if (env.get("RAW_DB_ENABLED") or "false").lower() != "false":
        raise ValueError("Neon single database mode requires RAW_DB_ENABLED=false")
    url = checked_url(env.get("DATABASE_URL"))
    if ((url.host or "").lower() not in (WORKOS_NEON_HOST, WORKOS_NEON_HOST.replace("biic3rj8.", "biic3rj8-pooler."))
            or url.database != "neondb" or url.port not in (None, 5432)
            or url.query.get("sslmode") not in ("require", "verify-ca", "verify-full")):
        raise ValueError("Unexpected Neon production target or missing TLS")
    return {"provider": "neon", "raw_enabled": False, "business": url.set(drivername="postgresql+psycopg"),
            "business_migration": url.set(drivername="postgresql+psycopg", host=WORKOS_NEON_HOST)}


def production_targets(env):
    """Return validated app/migration URLs. Callers must never log the returned values."""
    provider = (env.get("DB_PROVIDER") or "neon").strip().lower()
    if provider == "neon" and env.get("NEON_SINGLE_DATABASE") == "true":
        return neon_single_targets(env)
    if provider == "supabase" and env.get("SUPABASE_SINGLE_DATABASE") == "true":
        if (env.get("RAW_DB_ENABLED") or "false").lower() != "false":
            raise ValueError("Supabase single database mode requires RAW_DB_ENABLED=false")
        business = supabase_url(env.get("DATABASE_URL"), WORKOS_SUPABASE_SINGLE_REF)
        migration = supabase_url(env.get("DATABASE_MIGRATION_URL") or env.get("DATABASE_URL"),
                                 WORKOS_SUPABASE_SINGLE_REF, migration=True)
        if not same_database(business, migration):
            raise ValueError("Migration target does not match application database")
        return {"provider": "supabase", "raw_enabled": False, "business": business,
                "business_migration": migration.set(drivername="postgresql+psycopg")}
    flag = (env.get("RAW_DB_ENABLED") or "false").strip().lower()
    if flag not in ("true", "false"):
        raise ValueError("RAW_DB_ENABLED must be explicitly true or false")
    if provider == "self_hosted":
        business = checked_url(env.get("DATABASE_URL"))
        migration = checked_url(env.get("DATABASE_MIGRATION_URL") or env.get("DATABASE_URL"))
        if not same_database(business, migration):
            raise ValueError("Migration target does not match application database")
        result = {"provider": "self_hosted", "raw_enabled": flag == "true", "business": business,
                  "business_migration": migration.set(drivername="postgresql+psycopg")}
        if flag == "true":
            raw = checked_url(env.get("RAW_DATABASE_URL"))
            raw_migration = checked_url(env.get("RAW_MIGRATION_DATABASE_URL") or env.get("RAW_DATABASE_URL"))
            if same_database(business, raw) or not same_database(raw, raw_migration):
                raise ValueError("Self-hosted dual mode requires distinct matching business and raw databases")
            result.update(raw=raw, raw_migration=raw_migration.set(drivername="postgresql+psycopg"))
        return result
    if provider == "neon":
        url = checked_url(env.get("DATABASE_URL"))
        if flag != "false" or url.host != NEON_HOST or url.host != env.get("EXPECTED_NEON_HOST") or url.database != "neondb":
            raise ValueError("Unexpected legacy Neon target or dual-database flag")
        return {"provider": "neon", "business_migration": url.set(host=url.host.replace("-pooler.", ".", 1), drivername="postgresql+psycopg"),
                "raw_enabled": False}
    if provider != "supabase":
        raise ValueError("Unknown production database provider")
    if flag != "true" or env.get("DUAL_DB_CUTOVER_APPROVED") != "true":
        raise ValueError("Dual Supabase deployment requires explicit cutover approval")
    business_ref = env.get("SUPABASE_BUSINESS_PROJECT_REF")
    raw_ref = env.get("SUPABASE_RAW_PROJECT_REF")
    if (business_ref, raw_ref) != APPROVED_SUPABASE_PROJECTS:
        raise ValueError("Production Supabase projects do not match the approved Business and Originals targets")
    business = supabase_url(env.get("DATABASE_URL"), business_ref)
    raw = supabase_url(env.get("RAW_DATABASE_URL"), raw_ref)
    migration = supabase_url(env.get("DATABASE_MIGRATION_URL"), business_ref, migration=True)
    raw_migration = supabase_url(env.get("RAW_MIGRATION_DATABASE_URL"), raw_ref, migration=True)
    raw_cleanup = None
    if env.get("RAW_CLEANUP_DATABASE_URL"):
        raw_cleanup = validate_raw_cleanup_target(env["RAW_CLEANUP_DATABASE_URL"], raw, raw_migration)
    if not same_database(business, migration) or not same_database(raw, raw_migration):
        raise ValueError("Migration target does not match application database")
    return {"provider": provider, "raw_enabled": True, "business": business, "raw": raw,
            "business_migration": migration.set(drivername="postgresql+psycopg"),
            "raw_migration": raw_migration.set(drivername="postgresql+psycopg"), "raw_cleanup": raw_cleanup}


def validate_raw_cleanup_target(value, runtime, migration=None):
    """Allow only the dedicated cleanup role on approved Originals."""
    candidate = supabase_url(value, APPROVED_SUPABASE_PROJECTS[1])
    def role(url):
        return (url.username or "").split(".", 1)[0]
    if (not same_database(candidate, runtime)
            or role(candidate) != "workos_originals_cleanup"
            or role(candidate) == role(runtime)
            or (migration is not None and role(candidate) == role(migration))):
        raise ValueError("Originals cleanup requires its own dedicated role")
    return candidate


def check_raw_cleanup_permissions(connection):
    from sqlalchemy import text
    good = connection.execute(text("""
        SELECT current_user = 'workos_originals_cleanup'
            AND has_schema_privilege('workos_evidence', 'USAGE')
            AND NOT has_schema_privilege('workos_evidence', 'CREATE')
            AND has_table_privilege('workos_evidence.workos_raw_payload_chunks', 'SELECT')
            AND has_table_privilege('workos_evidence.workos_raw_payload_chunks', 'DELETE')
            AND NOT has_table_privilege('workos_evidence.workos_raw_payload_chunks', 'INSERT')
            AND NOT has_table_privilege('workos_evidence.workos_raw_payload_chunks', 'UPDATE')
            AND NOT has_table_privilege('workos_evidence.workos_raw_payload_chunks', 'TRUNCATE')
    """)).scalar_one()
    if not good:
        raise RuntimeError("Originals cleanup account does not have the required restricted permissions")


def check_raw_runtime_permissions(connection):
    """Require append-only DB02 app privileges; reject an owner/admin runtime role."""
    from sqlalchemy import text
    checks = connection.execute(text("""
        SELECT has_schema_privilege('workos_evidence', 'USAGE'),
               has_table_privilege('workos_evidence.workos_raw_payload_chunks', 'SELECT'),
               has_table_privilege('workos_evidence.workos_raw_payload_chunks', 'INSERT'),
               has_table_privilege('workos_evidence.workos_raw_payload_chunks', 'UPDATE'),
               has_table_privilege('workos_evidence.workos_raw_payload_chunks', 'DELETE'),
               has_table_privilege('workos_evidence.workos_raw_payload_chunks', 'TRUNCATE'),
               has_schema_privilege('workos_evidence', 'CREATE')
    """)).one()
    if not all(checks[:3]) or any(checks[3:]):
        raise RuntimeError("DB02 app role must have schema USAGE and table SELECT/INSERT only")


def check_business_runtime_permissions(connection):
    """Block deployment if essential business tables cannot be accessed."""
    from sqlalchemy import text
    allowed = connection.execute(text("""
        SELECT has_table_privilege('public.users', 'SELECT')
               AND has_table_privilege('public.ops_capacity_samples', 'SELECT') AND bool_and(has_table_privilege(t, p))
        FROM unnest(ARRAY['public.import_batches','public.import_raw_rows','public.invoices','public.goods_receipts']) AS tables(t)
        CROSS JOIN unnest(ARRAY['SELECT','INSERT','UPDATE']) AS privileges(p)
    """)).scalar_one()
    if not allowed:
        raise RuntimeError("DB01 runtime role lacks required application privileges")


if __name__ == "__main__":
    try:
        result = production_targets(os.environ)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    print("Production target validation passed:", result["provider"], "dual DB:", result["raw_enabled"])
