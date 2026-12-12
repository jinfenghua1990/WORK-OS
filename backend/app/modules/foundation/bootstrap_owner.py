"""Initialize the first owner in a fresh production database after migration."""
from __future__ import annotations

import argparse
from getpass import getpass

from sqlalchemy import select, text

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.security import hash_password
from app.modules.foundation.models import Role, User, UserRole


def create_first_owner(username: str, display_name: str, password: str) -> None:
    if get_settings().app_env != "production":
        raise ValueError("Set APP_ENV=production for the intended database.")
    if not 1 <= len(username) <= 64 or not 1 <= len(display_name) <= 64:
        raise ValueError("Provide nonempty username and display name of at most 64 characters each.")
    if len(password) < 16 or password == "WorkOS2026!":
        raise ValueError("Use a unique password of at least 16 characters.")
    with SessionLocal.begin() as db:
        db.execute(text("LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE"))
        if db.scalar(select(User.id).limit(1)) is not None:
            raise ValueError("Refusing to bootstrap a database that already has users.")
        role_id = db.scalar(select(Role.id).where(Role.code == "owner"))
        if role_id is None:
            raise ValueError("Apply Alembic migrations before provisioning an owner.")
        user = User(username=username, display_name=display_name, password_hash=hash_password(password), is_active=True)
        db.add(user)
        db.flush()
        db.add(UserRole(user_id=user.id, role_id=role_id))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("username")
    parser.add_argument("display_name")
    args = parser.parse_args()
    password = getpass("New owner password: ")
    if password != getpass("Repeat owner password: "):
        parser.error("Passwords differ.")
    try:
        create_first_owner(args.username.strip(), args.display_name.strip(), password)
    except ValueError as exc:
        parser.error(str(exc))
    print("Owner created.")


if __name__ == "__main__":
    main()
