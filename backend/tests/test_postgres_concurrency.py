from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
import threading

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.models.post import Post
from app.models.user import User
from app.tasks.dispatcher import dispatch_due_posts

TEST_POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL")


@pytest.mark.skipif(
    not TEST_POSTGRES_URL,
    reason="TEST_POSTGRES_URL not set; skipping real PostgreSQL SKIP LOCKED concurrency test",
)
def test_postgres_skip_locked_concurrent_dispatch(monkeypatch):
    old_url = settings.DATABASE_URL
    settings.DATABASE_URL = TEST_POSTGRES_URL
    os.environ["DATABASE_URL"] = TEST_POSTGRES_URL

    cfg = Config("alembic.ini")
    command.upgrade(cfg, "head")

    pg_engine = create_engine(TEST_POSTGRES_URL, pool_size=10)
    PgSession = sessionmaker(autocommit=False, autoflush=False, bind=pg_engine)
    monkeypatch.setattr("app.tasks.dispatcher.SessionLocal", PgSession)

    dispatched_ids: list[int] = []
    lock = threading.Lock()

    def record_delay(post_id: int):
        with lock:
            dispatched_ids.append(post_id)

    monkeypatch.setattr("app.tasks.dispatcher.publish_linkedin_task.delay", record_delay)

    db = PgSession()
    try:
        db.query(Post).delete()
        db.query(User).delete()
        db.commit()

        user = User(email="pg-conc@example.com", password_hash="hash")
        db.add(user)
        db.commit()
        db.refresh(user)

        now = datetime.now(timezone.utc)
        for i in range(6):
            db.add(
                Post(
                    user_id=user.id,
                    platform="linkedin",
                    content=f"pg post {i}",
                    status="scheduled",
                    scheduled_at=now - timedelta(seconds=10),
                )
            )
        db.commit()
    finally:
        db.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(dispatch_due_posts)
        f2 = pool.submit(dispatch_due_posts)
        c1 = f1.result()
        c2 = f2.result()

    assert c1 + c2 == 6
    assert len(dispatched_ids) == 6
    assert len(set(dispatched_ids)) == 6

    pg_engine.dispose()
    settings.DATABASE_URL = old_url
