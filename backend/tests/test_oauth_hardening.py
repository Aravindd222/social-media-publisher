from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
import requests

from app.models.social_account import SocialAccount
from app.models.user import User
from app.services.crypto import decrypt_token, encrypt_token
from app.services.oauth_service import ReauthRequiredError, ensure_valid_token


def test_ensure_valid_token_returns_directly_when_not_expired(db_session, monkeypatch):
    user = User(email="validtok@example.com", password_hash="hash")
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    acc = SocialAccount(
        user_id=user.id,
        platform="linkedin",
        platform_user_id="li-1",
        access_token=encrypt_token("still-valid"),
        refresh_token=encrypt_token("rt"),
        expires_at=datetime.now(timezone.utc) + timedelta(hours=2),
    )
    db_session.add(acc)
    db_session.commit()

    refresh_mock = MagicMock()
    monkeypatch.setattr("app.services.oauth_service.refresh_linkedin_access_token", refresh_mock)

    token = ensure_valid_token(acc, db_session)
    assert token == "still-valid"
    refresh_mock.assert_not_called()


def test_ensure_valid_token_refreshes_when_near_expiry_and_fails_on_refresh_error(
    db_session, monkeypatch
):
    user = User(email="refreshtok@example.com", password_hash="hash")
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    acc = SocialAccount(
        user_id=user.id,
        platform="linkedin",
        platform_user_id="li-2",
        access_token=encrypt_token("expiring-soon"),
        refresh_token=encrypt_token("rt-1"),
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=2),
    )
    db_session.add(acc)
    db_session.commit()

    monkeypatch.setattr(
        "app.services.oauth_service.refresh_linkedin_access_token",
        lambda rt: {
            "access_token": "rotated-access",
            "refresh_token": "rotated-rt",
            "expires_in": 7200,
        },
    )

    new_tok = ensure_valid_token(acc, db_session)
    assert new_tok == "rotated-access"
    db_session.refresh(acc)
    assert decrypt_token(acc.access_token) == "rotated-access"
    assert decrypt_token(acc.refresh_token) == "rotated-rt"

    # Refresh network/HTTP error raises ReauthRequiredError
    acc.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db_session.commit()
    monkeypatch.setattr(
        "app.services.oauth_service.refresh_linkedin_access_token",
        MagicMock(side_effect=requests.HTTPError("400 invalid_grant")),
    )
    with pytest.raises(ReauthRequiredError):
        ensure_valid_token(acc, db_session)


def test_linkedin_callback_rejects_missing_and_expired_state(client):
    missing = client.get("/social/callback/linkedin?code=abc", follow_redirects=False)
    assert missing.status_code == 400

    expired = client.get(
        "/social/callback/linkedin?code=abc&state=never-issued-nonce",
        follow_redirects=False,
    )
    assert expired.status_code == 400
    assert expired.json()["detail"] == "Invalid or expired OAuth state"
