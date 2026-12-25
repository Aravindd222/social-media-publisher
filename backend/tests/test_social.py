from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock
import urllib.parse

import pytest

from app.models.post import Post
from app.models.social_account import SocialAccount
from app.models.user import User
from app.services.crypto import decrypt_token, encrypt_token
from app.services.oauth_service import ReauthRequiredError, ensure_valid_token


def _connect_linkedin_via_oauth(client, auth_headers, monkeypatch):
    init_res = client.post("/social/connect/linkedin/init", headers=auth_headers)
    assert init_res.status_code == 200
    auth_url = init_res.json()["auth_url"]
    parsed = urllib.parse.urlparse(auth_url)
    state = urllib.parse.parse_qs(parsed.query)["state"][0]

    monkeypatch.setattr(
        "app.routers.social.exchange_code_for_token",
        lambda code: {
            "access_token": "li-access-token",
            "expires_in": 3600,
            "refresh_token": "li-refresh-token",
        },
    )
    monkeypatch.setattr("app.routers.social.get_linkedin_profile_id", lambda tok: "li-user-123")

    cb_res = client.get(
        f"/social/callback/linkedin?code=auth-code&state={state}",
        follow_redirects=False,
    )
    assert cb_res.status_code == 303
    return state


def test_social_status_and_instagram_connect_validation(client, auth_headers, db_session, monkeypatch):
    status_res = client.get("/social/status", headers=auth_headers)
    assert status_res.status_code == 200
    assert status_res.json() == {
        "linkedin_connected": False,
        "instagram_connected": False,
        "linkedin_expires_at": None,
        "linkedin_needs_reconnect": False,
        "instagram_expires_at": None,
        "instagram_needs_reconnect": False,
    }

    monkeypatch.setattr(
        "app.routers.social.validate_instagram_credentials",
        MagicMock(side_effect=ValueError("Invalid Instagram credentials")),
    )
    bad_conn = client.post(
        "/social/connect/instagram",
        headers=auth_headers,
        json={"access_token": "bad-token", "ig_user_id": "bad-id"},
    )
    assert bad_conn.status_code == 400
    assert db_session.query(SocialAccount).count() == 0

    monkeypatch.setattr(
        "app.routers.social.validate_instagram_credentials",
        lambda access_token, ig_user_id: None,
    )
    conn_res = client.post(
        "/social/connect/instagram",
        headers=auth_headers,
        json={"access_token": "ig-token", "ig_user_id": "17841400000000"},
    )
    assert conn_res.status_code == 200
    assert conn_res.json() == {"status": "instagram connected"}

    stored = db_session.query(SocialAccount).filter(SocialAccount.platform == "instagram").first()
    assert stored is not None
    assert stored.access_token != "ig-token"
    assert decrypt_token(stored.access_token) == "ig-token"

    status_after = client.get("/social/status", headers=auth_headers)
    assert status_after.json()["instagram_connected"] is True

    del_res = client.delete("/social/account/instagram", headers=auth_headers)
    assert del_res.status_code == 200
    assert del_res.json() == {"status": "instagram disconnected"}


def test_linkedin_oauth_init_callback_encryption_and_replay_protection(
    client, auth_headers, db_session, monkeypatch
):
    unauth_init = client.post("/social/connect/linkedin/init")
    assert unauth_init.status_code in (401, 403)

    state = _connect_linkedin_via_oauth(client, auth_headers, monkeypatch)

    stored = db_session.query(SocialAccount).filter(SocialAccount.platform == "linkedin").first()
    assert stored is not None
    assert stored.access_token != "li-access-token"
    assert stored.refresh_token != "li-refresh-token"
    assert decrypt_token(stored.access_token) == "li-access-token"
    assert decrypt_token(stored.refresh_token) == "li-refresh-token"
    assert stored.expires_at is not None

    status_res = client.get("/social/status", headers=auth_headers)
    assert status_res.json()["linkedin_connected"] is True

    replay_res = client.get(
        f"/social/callback/linkedin?code=auth-code&state={state}",
        follow_redirects=False,
    )
    assert replay_res.status_code == 400
    assert replay_res.json()["detail"] == "Invalid or expired OAuth state"


def test_ensure_valid_token_refresh_and_missing_refresh_token_fast_fail(
    client, auth_headers, db_session, monkeypatch
):
    user = db_session.query(User).filter(User.email == "testuser@example.com").first()

    no_refresh_account = SocialAccount(
        user_id=user.id,
        platform="linkedin",
        platform_user_id="li-1",
        access_token=encrypt_token("old-access"),
        refresh_token=None,
        expires_at=datetime.now(timezone.utc) - timedelta(minutes=10),
    )
    db_session.add(no_refresh_account)
    db_session.commit()
    db_session.refresh(no_refresh_account)

    with pytest.raises(ReauthRequiredError):
        ensure_valid_token(no_refresh_account, db_session)

    pub_res = client.post(
        "/social/publish",
        headers=auth_headers,
        data={"content": "Should fail fast"},
    )
    assert pub_res.status_code == 401
    status_after_fail = client.get("/social/status", headers=auth_headers)
    assert status_after_fail.json()["linkedin_needs_reconnect"] is True

    no_refresh_account.refresh_token = encrypt_token("valid-refresh-token")
    db_session.commit()

    monkeypatch.setattr(
        "app.services.oauth_service.refresh_linkedin_access_token",
        lambda rt: {
            "access_token": "new-access-token",
            "refresh_token": "new-refresh-token",
            "expires_in": 3600,
        },
    )

    refreshed = ensure_valid_token(no_refresh_account, db_session)
    assert refreshed == "new-access-token"
    db_session.refresh(no_refresh_account)
    assert decrypt_token(no_refresh_account.access_token) == "new-access-token"
    assert decrypt_token(no_refresh_account.refresh_token) == "new-refresh-token"


def test_linkedin_publish_idempotency_schedule_and_edit_conflicts(
    client, auth_headers, db_session, monkeypatch
):
    _connect_linkedin_via_oauth(client, auth_headers, monkeypatch)

    publish_mock = MagicMock(return_value="urn:li:share:999")
    monkeypatch.setattr("app.routers.social.publish_linkedin_with_image", publish_mock)

    headers_with_key = {**auth_headers, "Idempotency-Key": "idem-li-1"}
    pub_res1 = client.post(
        "/social/publish",
        headers=headers_with_key,
        data={"content": "Hello LinkedIn!"},
    )
    assert pub_res1.status_code == 200
    assert pub_res1.json()["status"] == "published"
    assert pub_res1.json()["external_post_id"] == "urn:li:share:999"

    # Second call with same Idempotency-Key must not re-publish
    pub_res2 = client.post(
        "/social/publish",
        headers=headers_with_key,
        data={"content": "Hello LinkedIn!"},
    )
    assert pub_res2.status_code == 200
    assert pub_res2.json() == pub_res1.json()
    publish_mock.assert_called_once_with("li-access-token", "li-user-123", "Hello LinkedIn!", None)

    # Different user can reuse the same Idempotency-Key
    client.post("/auth/register", json={"email": "other@example.com", "password": "pw"})
    other_tok = client.post(
        "/auth/login", json={"email": "other@example.com", "password": "pw"}
    ).json()["access_token"]
    other_headers = {"Authorization": f"Bearer {other_tok}", "Idempotency-Key": "idem-li-1"}
    other_res = client.post("/social/publish", headers=other_headers, data={"content": "Other"})
    assert other_res.status_code == 400  # LinkedIn not connected for other user, not 409/dedup

    # Idempotency-Key while publishing returns 409
    user = db_session.query(User).filter(User.email == "testuser@example.com").first()
    in_flight = Post(
        user_id=user.id,
        platform="linkedin",
        content="In flight",
        status="publishing",
        idempotency_key="idem-in-flight",
    )
    db_session.add(in_flight)
    db_session.commit()
    inflight_res = client.post(
        "/social/publish",
        headers={**auth_headers, "Idempotency-Key": "idem-in-flight"},
        data={"content": "In flight"},
    )
    assert inflight_res.status_code == 409

    eta = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    sched_res = client.post(
        "/social/schedule/linkedin",
        headers=auth_headers,
        data={"content": "Scheduled LinkedIn", "scheduled_at": eta},
    )
    assert sched_res.status_code == 200
    assert sched_res.json()["status"] == "scheduled"
    post_id = sched_res.json()["post_id"]

    new_eta = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    edit_res = client.put(
        f"/social/{post_id}",
        headers=auth_headers,
        data={"content": "Updated LinkedIn", "scheduled_at": new_eta},
    )
    assert edit_res.status_code == 200
    assert edit_res.json()["status"] == "rescheduled"

    post = db_session.query(Post).filter(Post.id == post_id).first()
    post.status = "retrying"
    post.retry_count = 2
    post.next_retry_at = datetime.now(timezone.utc) + timedelta(minutes=5)
    post.error_message = "transient"
    db_session.commit()

    retrying_edit_res = client.put(
        f"/social/{post_id}",
        headers=auth_headers,
        data={"content": "Rescheduled from retrying", "scheduled_at": new_eta},
    )
    assert retrying_edit_res.status_code == 200
    db_session.refresh(post)
    assert post.status == "scheduled"
    assert post.retry_count == 0
    assert post.next_retry_at is None
    assert post.locked_at is None
    assert post.error_message is None

    # Editing a publishing/published post returns 409 Conflict
    post.status = "publishing"
    db_session.commit()
    conflict_res = client.put(
        f"/social/{post_id}",
        headers=auth_headers,
        data={"content": "Blocked", "scheduled_at": new_eta},
    )
    assert conflict_res.status_code == 409


def test_instagram_publish_and_schedule(client, auth_headers, db_session, monkeypatch, mock_celery):
    monkeypatch.setattr(
        "app.routers.social.validate_instagram_credentials",
        lambda access_token, ig_user_id: None,
    )
    client.post(
        "/social/connect/instagram",
        headers=auth_headers,
        json={"access_token": "ig-token", "ig_user_id": "ig-123"},
    )

    monkeypatch.setattr(
        "app.routers.social.save_image_and_get_url",
        lambda file: "https://res.cloudinary.com/test/image/upload/sample.jpg",
    )
    ig_delay_mock = MagicMock()
    monkeypatch.setattr("app.routers.social.publish_instagram_task.delay", ig_delay_mock)

    pub_res = client.post(
        "/social/publish/instagram",
        headers=auth_headers,
        data={"caption": "Hello IG!"},
        files={"image": ("photo.jpg", b"\xff\xd8\xff\xe0fake-jpeg-bytes", "image/jpeg")},
    )
    assert pub_res.status_code == 202
    assert pub_res.json()["status"] == "queued"
    post_id = pub_res.json()["id"]
    ig_delay_mock.assert_called_once_with(post_id)

    post_record = db_session.query(Post).filter(Post.id == post_id).first()
    assert post_record.status == "queued"

    # Different user can reuse the same Idempotency-Key
    client.post("/auth/register", json={"email": "other@example.com", "password": "pw"})
    other_tok = client.post(
        "/auth/login", json={"email": "other@example.com", "password": "pw"}
    ).json()["access_token"]
    other_headers = {"Authorization": f"Bearer {other_tok}", "Idempotency-Key": "idem-li-1"}
    other_res = client.post("/social/publish", headers=other_headers, data={"content": "Other"})
    assert other_res.status_code == 400  # LinkedIn not connected for other user, not 409/dedup

    # Idempotency-Key while publishing returns 409
    user = db_session.query(User).filter(User.email == "testuser@example.com").first()
    in_flight = Post(
        user_id=user.id,
        platform="linkedin",
        content="In flight",
        status="publishing",
        idempotency_key="idem-in-flight",
    )
    db_session.add(in_flight)
    db_session.commit()
    inflight_res = client.post(
        "/social/publish",
        headers={**auth_headers, "Idempotency-Key": "idem-in-flight"},
        data={"content": "In flight"},
    )
    assert inflight_res.status_code == 409

    eta = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    sched_res = client.post(
        "/social/schedule/instagram",
        headers=auth_headers,
        data={"caption": "Scheduled IG", "scheduled_at": eta},
        files={"image": ("photo.jpg", b"\xff\xd8\xff\xe0fake-jpeg-bytes", "image/jpeg")},
    )
    assert sched_res.status_code == 200
    assert sched_res.json()["status"] == "scheduled"
