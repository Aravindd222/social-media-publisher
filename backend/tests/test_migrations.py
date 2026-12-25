import os
import tempfile

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
import pytest


def test_alembic_dedup_and_roundtrip_on_clean_db():
    fd, db_path = tempfile.mkstemp(prefix="test_alembic_dedup_", suffix=".db")
    os.close(fd)
    db_url = f"sqlite:///{db_path}"

    old_db_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = db_url
    try:
        from app.config import settings

        old_settings_url = settings.DATABASE_URL
        settings.DATABASE_URL = db_url

        cfg = Config("alembic.ini")
        command.upgrade(cfg, "0001_baseline")

        engine = create_engine(db_url)
        with engine.begin() as conn:
            conn.execute(
                text("INSERT INTO users (id, email, password_hash) VALUES (1, 'a@b.com', 'h')")
            )
            conn.execute(
                text(
                    "INSERT INTO social_accounts (id, user_id, platform, platform_user_id, access_token) "
                    "VALUES (10, 1, 'linkedin', 'old-li', 'tok-old')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO social_accounts (id, user_id, platform, platform_user_id, access_token) "
                    "VALUES (20, 1, 'linkedin', 'new-li', 'tok-new')"
                )
            )

        command.upgrade(cfg, "head")

        with engine.begin() as conn:
            rows = conn.execute(
                text("SELECT id, platform_user_id FROM social_accounts WHERE user_id = 1")
            ).fetchall()
            assert rows == [(20, "new-li")]

            with pytest.raises(IntegrityError):
                conn.execute(
                    text(
                        "INSERT INTO social_accounts (user_id, platform, platform_user_id, access_token) "
                        "VALUES (1, 'linkedin', 'dup-li', 'tok-dup')"
                    )
                )

        # Verify downgrade of 0003 -> 0002 -> upgrade head
        command.downgrade(cfg, "0002_social_account_constraints")
        cols = {c["name"] for c in inspect(engine).get_columns("posts")}
        assert "idempotency_key" not in cols

        command.upgrade(cfg, "head")
        cols_after = {c["name"] for c in inspect(engine).get_columns("posts")}
        assert "idempotency_key" in cols_after

        engine.dispose()
    finally:
        from app.config import settings

        settings.DATABASE_URL = old_settings_url
        if old_db_url is not None:
            os.environ["DATABASE_URL"] = old_db_url
        if os.path.exists(db_path):
            os.remove(db_path)
