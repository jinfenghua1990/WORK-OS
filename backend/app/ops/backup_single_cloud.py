"""Cloud-runner backup of the approved WORK-OS PostgreSQL database."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from urllib.parse import unquote, urlsplit, parse_qs

REF = "wmfdbjlugftvftketftp"
BUCKET = "work-os-production"
ENDPOINT = "https://6023c5c1a7870ab69144389d71bca0a8.r2.cloudflarestorage.com"


def connection_env(url):
    u = urlsplit(url)
    host = (u.hostname or "").lower()
    user = unquote(u.username or "")
    query = parse_qs(u.query)
    direct = host == f"db.{REF}.supabase.co"
    pool = bool(re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*\.pooler\.supabase\.com", host)) and user.endswith("." + REF)
    if (u.scheme not in ("postgres", "postgresql", "postgresql+psycopg")
            or not (direct or pool) or u.path != "/postgres" or u.port not in (None, 5432)
            or query.get("sslmode") not in (["require"], ["verify-ca"], ["verify-full"])
            or set(query) - {"sslmode", "channel_binding", "sslrootcert"}
            or not user or not u.password):
        raise ValueError("Unexpected database target or TLS configuration")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    env.update(PGHOST=host, PGPORT=str(u.port or 5432), PGUSER=user,
               PGPASSWORD=unquote(u.password), PGDATABASE="postgres",
               PGSSLMODE=query["sslmode"][0], PGOPTIONS="-c default_transaction_read_only=on")
    return env


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def main():
    import boto3
    env = connection_env(os.environ["DATABASE_URL"])
    recipient = os.environ["BACKUP_AGE_RECIPIENT"]
    if not re.fullmatch(r"age1[0-9a-z]{58}", recipient):
        raise ValueError("A valid age public recipient is required")
    if os.environ.get("R2_BUCKET") != BUCKET or os.environ.get("R2_ENDPOINT_URL", "").rstrip("/") != ENDPOINT:
        raise ValueError("Unexpected R2 target")
    client = boto3.client("s3", endpoint_url=ENDPOINT, region_name="auto",
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"], aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"])
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    key = f"database-backups/{stamp}-{os.environ.get('GITHUB_RUN_ID', 'manual')}"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        dump, encrypted = root / "database.dump", root / "database.dump.age"
        pgvars = ["PGHOST", "PGPORT", "PGUSER", "PGPASSWORD", "PGDATABASE", "PGSSLMODE", "PGOPTIONS"]
        docker = ["docker", "run", "--rm", "--network", "host"]
        for name in pgvars:
            docker += ["-e", name]
        with dump.open("wb") as out:
            subprocess.run(docker + ["postgres:18", "pg_dump", "--format=custom", "--no-owner", "--no-acl", "--schema=public"],
                           env=env, stdout=out, stderr=subprocess.DEVNULL, check=True, timeout=3600)
        if dump.stat().st_size == 0:
            raise RuntimeError("Empty database dump")
        with dump.open("rb") as inp:
            subprocess.run(["docker", "run", "--rm", "-i", "postgres:18", "pg_restore", "--list"],
                           stdin=inp, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=600)
        subprocess.run(["age", "-r", recipient, "-o", str(encrypted), str(dump)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=600)
        manifest = {"created_utc": stamp, "database_ref": REF, "scope": "public schema", "format": "pg_dump custom / age",
                    "encrypted_bytes": encrypted.stat().st_size, "encrypted_sha256": digest(encrypted),
                    "dump_sha256": digest(dump), "validation": "pg_restore --list"}
        client.upload_file(str(encrypted), BUCKET, key + ".dump.age")
        # A manifest marks completion only after upload and size verification.
        if client.head_object(Bucket=BUCKET, Key=key + ".dump.age")["ContentLength"] != encrypted.stat().st_size:
            raise RuntimeError("Uploaded size mismatch")
        response = client.get_object(Bucket=BUCKET, Key=key + ".dump.age")
        remote_hash = hashlib.sha256()
        try:
            for block in iter(lambda: response["Body"].read(1024 * 1024), b""):
                remote_hash.update(block)
        finally:
            response["Body"].close()
        if remote_hash.hexdigest() != manifest["encrypted_sha256"]:
            raise RuntimeError("Uploaded checksum mismatch")
        client.put_object(Bucket=BUCKET, Key=key + ".json", Body=json.dumps(manifest).encode(),
                          ContentType="application/json")
    print("Encrypted database backup uploaded and manifest saved.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Exceptions from connection libraries can contain credentials.
        print(f"Backup failed ({type(exc).__name__}); no completion claimed.")
        raise SystemExit(1) from None
