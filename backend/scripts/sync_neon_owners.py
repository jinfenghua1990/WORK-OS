"""Transfer only the four active WORK-OS owners. Never print password hashes."""
import os

from sqlalchemy import create_engine, text

from app.core.deployment_targets import neon_single_targets, supabase_url


class SyncBlocked(Exception):
    pass


def normalize(value):
    if value.startswith("postgres://"):
        return "postgresql+psycopg://" + value[len("postgres://"):]
    if value.startswith("postgresql://"):
        return "postgresql+psycopg://" + value[len("postgresql://"):]
    return value


def sync():
    source_url = supabase_url(normalize(os.environ["SRC_DATABASE_URL"]), "moltgkfigzzpnpcbhmxt")
    target_url = neon_single_targets({"DATABASE_URL": normalize(os.environ["DST_DATABASE_URL"])})["business"]
    src = create_engine(source_url, hide_parameters=True)
    dst = create_engine(target_url, hide_parameters=True)
    try:
        with src.connect() as conn:
            conn.execute(text("SET TRANSACTION READ ONLY"))
            owners = conn.execute(text("""
                SELECT u.username, u.display_name, u.email, u.phone, u.password_hash
                FROM users u
                WHERE u.is_active AND EXISTS (
                    SELECT 1 FROM user_roles ur JOIN roles r ON r.id=ur.role_id
                    WHERE ur.user_id=u.id AND r.code='owner'
                ) ORDER BY u.id
            """)).mappings().all()
        names = {row["username"] for row in owners}
        if len(owners) != 4 or not {"jinfenghua", "panchao", "kouwei"}.issubset(names) or "owner" in names:
            raise SyncBlocked("Source does not contain the expected four active owners")
        if any(not row["password_hash"].startswith("scrypt$16384$8$1$") for row in owners):
            raise SyncBlocked("Source password format is not supported")

        with dst.begin() as conn:
            conn.execute(text("LOCK TABLE users IN ACCESS EXCLUSIVE MODE"))
            role = conn.execute(text("SELECT id FROM roles WHERE code='owner'")).scalar_one()
            existing = conn.execute(text("SELECT id, username, display_name, password_hash, is_active FROM users")).mappings().all()
            if any(row["username"] not in names | {"owner"} for row in existing):
                raise SyncBlocked("Unexpected target accounts; no changes made")
            bootstrap = next((row for row in existing if row["username"] == "owner"), None)
            if bootstrap:
                if bootstrap["display_name"] != "WORK-OS Owner":
                    raise SyncBlocked("Target owner is not the temporary bootstrap account")
                refs = conn.execute(text("""
                    SELECT n.nspname AS schema_name, t.relname AS table_name, a.attname AS column_name
                    FROM pg_constraint c JOIN pg_class t ON t.oid=c.conrelid
                    JOIN pg_namespace n ON n.oid=t.relnamespace
                    JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attnum=c.conkey[1]
                    WHERE c.contype='f' AND c.confrelid='public.users'::regclass
                      AND cardinality(c.conkey)=1 AND t.relname <> 'user_roles'
                """)).mappings().all()
                quote = conn.dialect.identifier_preparer.quote
                for ref in refs:
                    table = quote(ref["schema_name"]) + "." + quote(ref["table_name"])
                    col = quote(ref["column_name"])
                    if conn.execute(text(f"SELECT EXISTS (SELECT 1 FROM {table} WHERE {col}=:id)"),
                                    {"id": bootstrap["id"]}).scalar_one():
                        raise SyncBlocked("Temporary owner has references; deletion blocked")
            for owner in owners:
                prior = next((row for row in existing if row["username"] == owner["username"]), None)
                if prior:
                    if prior["password_hash"] != owner["password_hash"] or not prior["is_active"]:
                        raise SyncBlocked("An existing target account differs from its source")
                    uid = prior["id"]
                else:
                    uid = conn.execute(text("""
                        INSERT INTO users (username, display_name, email, phone, password_hash, is_active)
                        VALUES (:username, :display_name, :email, :phone, :password_hash, true) RETURNING id
                    """), dict(owner)).scalar_one()
                conn.execute(text("INSERT INTO user_roles (user_id, role_id) VALUES (:uid,:rid) ON CONFLICT DO NOTHING"),
                             {"uid": uid, "rid": role})
            if bootstrap:
                conn.execute(text("DELETE FROM user_roles WHERE user_id=:id"), {"id": bootstrap["id"]})
                conn.execute(text("DELETE FROM users WHERE id=:id AND username='owner'"), {"id": bootstrap["id"]})
            count = conn.execute(text("""
                SELECT count(*) FROM users u WHERE u.is_active AND EXISTS (
                    SELECT 1 FROM user_roles ur JOIN roles r ON r.id=ur.role_id
                    WHERE ur.user_id=u.id AND r.code='owner')
            """)).scalar_one()
            if count != 4:
                raise SyncBlocked("Target does not have exactly four active owners")
        print("Four active owners synchronized; temporary owner removed if present.")
    finally:
        src.dispose()
        dst.dispose()


if __name__ == "__main__":
    try:
        sync()
    except SyncBlocked as exc:
        raise SystemExit(str(exc)) from None
    except Exception:
        raise SystemExit("Account synchronization failed; target transaction rolled back.") from None
