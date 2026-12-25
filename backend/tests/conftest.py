import os
import tempfile
from unittest.mock import MagicMock

from cryptography.fernet import Fernet
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

# Create an isolated temporary SQLite database before importing app modules.
_db_fd, _db_path = tempfile.mkstemp(prefix="test_social_publisher_", suffix=".db")
os.close(_db_fd)
TEST_DATABASE_URL = f"sqlite:///{_db_path}"

# Set deterministic test environment variables before app.config.settings loads.
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["SECRET_KEY"] = "test-secret-key-not-for-production"
os.environ["ACCESS_TOKEN_EXPIRE_MINUTES"] = "60"
os.environ["TOKEN_ENCRYPTION_KEY"] = Fernet.generate_key().decode("utf-8")
os.environ["CORS_ORIGINS"] = "http://localhost:5173"
os.environ["LINKEDIN_CLIENT_ID"] = "test-linkedin-client-id"
os.environ["LINKEDIN_CLIENT_SECRET"] = "test-linkedin-client-secret"
os.environ["BACKEND_URL"] = "http://testserver"
os.environ["FRONTEND_URL"] = "http://localhost:5173"
os.environ["CLOUDINARY_CLOUD_NAME"] = "test-cloud"
os.environ["CLOUDINARY_API_KEY"] = "test-key"
os.environ["CLOUDINARY_API_SECRET"] = "test-secret"
os.environ["REDIS_BROKER_URL"] = "redis://localhost:6379/15"

import app.models  # noqa: E402, F401
from app.database import Base, get_db  # noqa: E402
from app.main import app  # noqa: E402

test_engine = create_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


app.dependency_overrides[get_db] = override_get_db


class _FakePipeline:
    def __init__(self, redis_client: "FakeRedis"):
        self.redis_client = redis_client
        self.commands: list[tuple] = []

    def incr(self, key: str):
        self.commands.append(("incr", key))
        return self

    def ttl(self, key: str):
        self.commands.append(("ttl", key))
        return self

    def execute(self):
        results = []
        for cmd, key in self.commands:
            if cmd == "incr":
                results.append(self.redis_client.incr(key))
            elif cmd == "ttl":
                results.append(self.redis_client.ttl(key))
        self.commands.clear()
        return results


class FakeRedis:
    def __init__(self):
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    def get(self, key: str) -> str | None:
        return self.store.get(key)

    def delete(self, key: str) -> int:
        self.ttls.pop(key, None)
        return 1 if self.store.pop(key, None) is not None else 0

    def setex(self, key: str, time: int, value: str) -> bool:
        self.store[key] = value
        self.ttls[key] = time
        return True

    def getdel(self, key: str) -> str | None:
        self.ttls.pop(key, None)
        return self.store.pop(key, None)

    def incr(self, key: str) -> int:
        val = int(self.store.get(key, "0")) + 1
        self.store[key] = str(val)
        return val

    def expire(self, key: str, time: int) -> bool:
        if key in self.store:
            self.ttls[key] = time
            return True
        return False

    def ttl(self, key: str) -> int:
        if key not in self.store:
            return -2
        return self.ttls.get(key, -1)

    def pipeline(self) -> _FakePipeline:
        return _FakePipeline(self)

    def ping(self) -> bool:
        return True


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_db():
    yield
    app.dependency_overrides.clear()
    test_engine.dispose()
    try:
        from app.database import engine as app_engine

        app_engine.dispose()
    except Exception:
        pass
    if os.path.exists(_db_path):
        os.remove(_db_path)


@pytest.fixture(autouse=True)
def reset_tables():
    Base.metadata.drop_all(bind=test_engine)
    Base.metadata.create_all(bind=test_engine)
    yield


@pytest.fixture(autouse=True)
def fake_redis(monkeypatch):
    client = FakeRedis()
    monkeypatch.setattr("app.services.oauth_service.get_redis_client", lambda: client)
    monkeypatch.setattr("app.services.rate_limit.get_redis_client", lambda: client)
    monkeypatch.setattr("app.routers.health.get_redis_client", lambda: client)
    monkeypatch.setattr("app.routers.auth.get_redis_client", lambda: client)
    return client


@pytest.fixture(autouse=True)
def patch_task_sessions(monkeypatch):
    monkeypatch.setattr("app.tasks.dispatcher.SessionLocal", TestingSessionLocal)
    monkeypatch.setattr("app.tasks.linkedin.SessionLocal", TestingSessionLocal)
    monkeypatch.setattr("app.tasks.instagram.SessionLocal", TestingSessionLocal)
    monkeypatch.setattr("app.scripts.encrypt_tokens.SessionLocal", TestingSessionLocal)


@pytest.fixture()
def db_session():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def auth_headers(client):
    client.post(
        "/auth/register",
        json={"email": "testuser@example.com", "password": "strongpassword123"},
    )
    res = client.post(
        "/auth/login",
        json={"email": "testuser@example.com", "password": "strongpassword123"},
    )
    assert res.status_code == 200
    token = res.json()["access_token"]
    client.cookies.clear()
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def mock_celery(monkeypatch):
    li_delay = MagicMock()
    ig_delay = MagicMock()

    monkeypatch.setattr("app.tasks.dispatcher.publish_linkedin_task.delay", li_delay)
    monkeypatch.setattr("app.tasks.dispatcher.publish_instagram_task.delay", ig_delay)

    return {
        "linkedin_delay": li_delay,
        "instagram_delay": ig_delay,
    }
