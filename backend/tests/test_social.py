from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock
import urllib.parse

import pytest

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
    }

    # Invalid Instagram credentials rejected before DB write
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

    # Valid Instagram credentials encrypted at rest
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

    # Replaying the same state must fail because GETDEL consumed it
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

    # Case 1: Expired token without refresh_token -> fast fail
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

    # Case 2: Expired token with refresh_token -> refreshes and re-encrypts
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


def test_linkedin_publish_schedule_and_reschedule(client, auth_headers, monkeypatch, mock_celery):
    _connect_linkedin_via_oauth(client, auth_headers, monkeypatch)

    publish_mock = MagicMock()
    monkeypatch.setattr("app.routers.social.publish_linkedin_with_image", publish_mock)

    pub_res = client.post(
        "/social/publish",
        headers=auth_headers,
        data={"content": "Hello LinkedIn!"},
    )
    assert pub_res.status_code == 200
    assert pub_res.json() == {"status": "published"}
    publish_mock.assert_called_once_with("li-access-token", "li-user-123", "Hello LinkedIn!", None)

    eta = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    sched_res = client.post(
        "/social/schedule/linkedin",
        headers=auth_headers,
        data={"content": "Scheduled LinkedIn", "scheduled_at": eta},
    )
    assert sched_res.status_code == 200
    assert sched_res.json() == {"status": "scheduled"}
    mock_celery["linkedin_apply_async"].assert_called_once()

    scheduled_posts = client.get("/posts/me?status=scheduled", headers=auth_headers).json()
    assert len(scheduled_posts) == 1
    post_id = scheduled_posts[0]["id"]

    new_eta = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    edit_res = client.put(
        f"/social/{post_id}",
        headers=auth_headers,
        data={"content": "Updated LinkedIn", "scheduled_at": new_eta},
    )
    assert edit_res.status_code == 200
    assert edit_res.json()["status"] == "rescheduled"
    mock_celery["revoke"].assert_called_once_with("mock-celery-task-id")


def test_instagram_publish_and_schedule(client, auth_headers, monkeypatch, mock_celery):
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
    monkeypatch.setattr("app.routers.social.create_media_container", lambda **kwargs: "container-1")
    monkeypatch.setattr("app.routers.social.wait_for_container", lambda token, cid: None)
    monkeypatch.setattr("app.routers.social.publish_media", lambda **kwargs: {"id": "ig-post-1"})

    pub_res = client.post(
        "/social/publish/instagram",
        headers=auth_headers,
        data={"caption": "Hello IG!"},
        files={"image": ("photo.jpg", b"fake-image-bytes", "image/jpeg")},
    )
    assert pub_res.status_code == 200
    assert pub_res.json() == {"status": "published"}

    eta = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    sched_res = client.post(
        "/social/schedule/instagram",
        headers=auth_headers,
        data={"caption": "Scheduled IG", "scheduled_at": eta},
        files={"image": ("photo.jpg", b"fake-image-bytes", "image/jpeg")},
    )
    assert sched_res.status_code == 200
    assert sched_res.json()["status"] == "scheduled"
    mock_celery["instagram_apply_async"].assert_called_once()
