from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock

from fastapi import HTTPException, UploadFile
import pytest
import redis

from app.config import settings
from app.services.media_service import save_media
from app.services.storage import save_image_and_get_url


def test_auth_login_rate_limit_returns_429_with_retry_after(client, monkeypatch):
    client.post("/auth/register", json={"email": "rl@example.com", "password": "good"})
    monkeypatch.setattr(settings, "RATE_LIMIT_AUTH_LIMIT", 2)
    monkeypatch.setattr(settings, "RATE_LIMIT_WINDOW_SECONDS", 60)

    r1 = client.post("/auth/login", json={"email": "rl@example.com", "password": "good"})
    r2 = client.post("/auth/login", json={"email": "nobody@example.com", "password": "bad"})
    r3 = client.post("/auth/login", json={"email": "nobody@example.com", "password": "bad"})

    assert r1.status_code == 200
    assert r1.headers["X-RateLimit-Limit"] == "2"
    assert r1.headers["X-RateLimit-Remaining"] == "1"

    assert r2.status_code == 401

    assert r3.status_code == 429
    assert int(r3.headers["Retry-After"]) >= 1
    assert r3.headers["X-RateLimit-Limit"] == "2"
    assert r3.headers["X-RateLimit-Remaining"] == "0"


def test_publish_rate_limit_is_isolated_per_user(client, monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_PUBLISH_LIMIT", 1)

    client.post("/auth/register", json={"email": "u1@example.com", "password": "pw1"})
    t1 = client.post("/auth/login", json={"email": "u1@example.com", "password": "pw1"}).json()["access_token"]
    h1 = {"Authorization": f"Bearer {t1}"}

    client.post("/auth/register", json={"email": "u2@example.com", "password": "pw2"})
    t2 = client.post("/auth/login", json={"email": "u2@example.com", "password": "pw2"}).json()["access_token"]
    h2 = {"Authorization": f"Bearer {t2}"}

    # User 1 hits limit on second call (first returns 400 LinkedIn not connected, second returns 429)
    u1_first = client.post("/social/publish", headers=h1, data={"content": "hi"})
    u1_second = client.post("/social/publish", headers=h1, data={"content": "hi"})
    assert u1_first.status_code == 400
    assert u1_second.status_code == 429

    # User 2 is NOT affected by User 1's rate limit
    u2_first = client.post("/social/publish", headers=h2, data={"content": "hi"})
    assert u2_first.status_code == 400


def test_rate_limiter_fails_open_on_redis_error(client, monkeypatch):
    def broken_redis():
        raise redis.ConnectionError("Redis unreachable")

    monkeypatch.setattr("app.services.rate_limit.get_redis_client", broken_redis)

    res = client.post("/auth/login", json={"email": "nobody@example.com", "password": "bad"})
    assert res.status_code == 401


def test_rate_limit_proxy_headers_ttl_recovery_and_window_reset(client, fake_redis, monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_AUTH_LIMIT", 1)
    monkeypatch.setattr(settings, "RATE_LIMIT_WINDOW_SECONDS", 60)

    # TRUST_PROXY_HEADERS=False ignores X-Forwarded-For
    monkeypatch.setattr(settings, "TRUST_PROXY_HEADERS", False)
    r1 = client.post(
        "/auth/login",
        headers={"X-Forwarded-For": "1.1.1.1"},
        json={"email": "nobody@example.com", "password": "bad"},
    )
    r2 = client.post(
        "/auth/login",
        headers={"X-Forwarded-For": "2.2.2.2"},
        json={"email": "nobody@example.com", "password": "bad"},
    )
    assert r1.status_code == 401
    assert r2.status_code == 429

    # Window reset allows requests again
    fake_redis.store.clear()
    fake_redis.ttls.clear()

    # TRUST_PROXY_HEADERS=True isolates by X-Forwarded-For
    monkeypatch.setattr(settings, "TRUST_PROXY_HEADERS", True)
    p1 = client.post(
        "/auth/login",
        headers={"X-Forwarded-For": "10.0.0.1"},
        json={"email": "nobody@example.com", "password": "bad"},
    )
    p2 = client.post(
        "/auth/login",
        headers={"X-Forwarded-For": "10.0.0.2"},
        json={"email": "nobody@example.com", "password": "bad"},
    )
    assert p1.status_code == 401
    assert p2.status_code == 401

    # ttl == -1 recovery sets expiry
    key = "rl:auth:10.0.0.3:/auth/login"
    fake_redis.store[key] = "0"
    fake_redis.ttls[key] = -1
    p3 = client.post(
        "/auth/login",
        headers={"X-Forwarded-For": "10.0.0.3"},
        json={"email": "nobody@example.com", "password": "bad"},
    )
    assert p3.status_code == 401
    assert fake_redis.ttls[key] == 60


def test_media_service_sanitizes_path_traversal_and_enforces_limits(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.media_service.UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(settings, "MAX_UPLOAD_BYTES", 16)

    # Disallowed extension / path traversal
    evil_file = UploadFile(
        filename="../../evil.py",
        file=BytesIO(b"print('pwned')"),
        headers={"content-type": "text/x-python"},
    )
    with pytest.raises(HTTPException) as exc_ext:
        save_media(evil_file)
    assert exc_ext.value.status_code == 400

    # Oversized image
    big_img = UploadFile(
        filename="../../big.png",
        file=BytesIO(b"x" * 32),
        headers={"content-type": "image/png"},
    )
    with pytest.raises(HTTPException) as exc_size:
        save_media(big_img)
    assert exc_size.value.status_code == 413

    # Valid image with traversal filename gets UUID name strictly inside tmp_path
    ok_img = UploadFile(
        filename="../../pic.png",
        file=BytesIO(b"\x89PNG\r\n\x1a\nvalid"),
        headers={"content-type": "image/png"},
    )
    saved_path = Path(save_media(ok_img))
    assert saved_path.parent == tmp_path.resolve()
    assert saved_path.suffix == ".png"
    assert saved_path.name != "pic.png"
    assert saved_path.exists()


def test_storage_validates_type_and_size_before_cloudinary_upload(monkeypatch):
    monkeypatch.setattr(settings, "MAX_UPLOAD_BYTES", 10)
    upload_mock = MagicMock(return_value={"secure_url": "https://res.cloudinary.com/test/ok.jpg"})
    monkeypatch.setattr("app.services.storage.cloudinary.uploader.upload", upload_mock)

    bad_type = UploadFile(
        filename="script.sh",
        file=BytesIO(b"echo hi"),
        headers={"content-type": "application/x-sh"},
    )
    with pytest.raises(HTTPException) as exc_bad:
        save_image_and_get_url(bad_type)
    assert exc_bad.value.status_code == 400
    upload_mock.assert_not_called()

    too_big = UploadFile(
        filename="photo.jpg",
        file=BytesIO(b"a" * 20),
        headers={"content-type": "image/jpeg"},
    )
    with pytest.raises(HTTPException) as exc_big:
        save_image_and_get_url(too_big)
    assert exc_big.value.status_code == 413
    upload_mock.assert_not_called()

    valid = UploadFile(
        filename="photo.jpg",
        file=BytesIO(b"\xff\xd8\xff\xe0ok"),
        headers={"content-type": "image/jpeg"},
    )
    assert save_image_and_get_url(valid) == "https://res.cloudinary.com/test/ok.jpg"
    upload_mock.assert_called_once()

    # Spoofed extension/MIME with non-image magic bytes is rejected
    spoofed = UploadFile(
        filename="evil.jpg",
        file=BytesIO(b"not-a-jpg"),
        headers={"content-type": "image/jpeg"},
    )
    with pytest.raises(HTTPException) as exc_spoof:
        save_image_and_get_url(spoofed)
    assert exc_spoof.value.status_code == 400
