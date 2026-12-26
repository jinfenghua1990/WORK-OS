from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

SESSION_COOKIE_NAME = "workos_v2_session"
SESSION_TTL_HOURS = 24 * 7


def session_cookie_name(request) -> str:
    # Use the listening socket, independent of the client-supplied Host header.
    server = request.scope.get("server")
    if server and server[0] in ("127.0.0.1", "::1"):
        try:
            from app.core.config import get_settings
            port = get_settings().app_port
        except Exception:
            port = 8086
        if server[1] == port:
            return f"workos_{port}_session"
    return SESSION_COOKIE_NAME


def hash_password(password: str, *, salt_hex: str | None = None) -> str:
    """Hash a password using stdlib scrypt (zero external crypto dependencies)."""
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters long")
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt$16384$8$1${salt.hex()}${derived.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored scrypt digest."""
    try:
        scheme, n_s, r_s, p_s, salt_hex, expected_hex = stored_hash.split("$")
        if scheme != "scrypt":
            return False
        derived = hashlib.scrypt(
            password.encode("utf-8"),
            salt=bytes.fromhex(salt_hex),
            n=int(n_s),
            r=int(r_s),
            p=int(p_s),
            dklen=32,
        )
        return hmac.compare_digest(derived.hex(), expected_hex)
    except Exception:
        return False


def generate_session_token() -> tuple[str, str]:
    """Return (raw_cookie_token, sha256_token_hash_for_db)."""
    raw = secrets.token_urlsafe(32)
    return raw, hash_session_token(raw)


def hash_session_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def session_expiry() -> datetime:
    return datetime.now(timezone.utc) + timedelta(hours=SESSION_TTL_HOURS)
