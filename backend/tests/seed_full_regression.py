"""Create legacy test identities only in the disposable full-regression CI database."""
import os
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy import create_engine
from app.core.config import get_settings
from app.core.security import hash_password
from app.modules.foundation.models import User, Role, UserRole


def main():
    settings = get_settings()
    url = make_url(settings.test_database_url or settings.database_url)
    if (os.environ.get("CI") != "true" or settings.app_env != "test" or
            (url.host, url.port, url.database, url.username) != ("127.0.0.1", 5432, "workos_v2_test", "workos") or url.query):
        raise RuntimeError("Legacy fixture accounts may only be seeded in the disposable CI database")
    users = [("jinfenghua", "owner"), ("limin", "finance_approver"),
             ("chenhang", "finance_clerk"), ("linyue", "ops_clerk"), ("shenji", "viewer")]
    engine = create_engine(url, hide_parameters=True)
    try:
        with Session(engine) as db:
            for username, role in users:
                if db.scalar(select(User.id).where(User.username == username)):
                    raise RuntimeError("Test account already exists; refusing to overwrite")
                role_id = db.scalar(select(Role.id).where(Role.code == role))
                if role_id is None:
                    raise RuntimeError("Test role not initialized")
                user = User(username=username, display_name={"linyue": "林悦"}.get(username, username), password_hash=hash_password("WorkOS2026!"))
                db.add(user)
                db.flush()
                db.add(UserRole(user_id=user.id, role_id=role_id))
            db.commit()
        print("Created five isolated regression fixture accounts")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
