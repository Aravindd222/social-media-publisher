from datetime import datetime, timedelta, timezone
import secrets
import urllib.parse

import redis
import requests
from sqlalchemy.orm import Session

from app.config import settings
from app.models.social_account import SocialAccount
from app.services.crypto import decrypt_token, encrypt_token

LINKEDIN_AUTH_URL = "https://www.linkedin.com/oauth/v2/authorization"
LINKEDIN_TOKEN_URL = "https://www.linkedin.com/oauth/v2/accessToken"
LINKEDIN_PROFILE_URL = "https://api.linkedin.com/v2/userinfo"

OAUTH_STATE_TTL_SECONDS = 600
HTTP_TIMEOUT_SECONDS = 10


class ReauthRequiredError(Exception):
    """Raised when an OAuth token is expired and cannot be refreshed."""


def get_redis_client() -> redis.Redis:
    return redis.Redis.from_url(
        settings.REDIS_BROKER_URL,
        decode_responses=True,
        socket_connect_timeout=settings.HEALTHCHECK_TIMEOUT_SECONDS,
        socket_timeout=settings.HEALTHCHECK_TIMEOUT_SECONDS,
    )


def create_linkedin_oauth_state(user_id: int) -> str:
    state = secrets.token_urlsafe(32)
    get_redis_client().setex(f"oauth:linkedin:state:{state}", OAUTH_STATE_TTL_SECONDS, str(user_id))
    return state


def consume_linkedin_oauth_state(state: str) -> int | None:
    if not state:
        return None
    raw_user_id = get_redis_client().getdel(f"oauth:linkedin:state:{state}")
    if raw_user_id is None:
        return None
    return int(raw_user_id)


def get_linkedin_auth_url(state: str) -> str:
    params = {
        "response_type": "code",
        "client_id": settings.LINKEDIN_CLIENT_ID,
        "redirect_uri": settings.LINKEDIN_REDIRECT_URI,
        "scope": "openid profile email w_member_social",
        "state": state,
    }
    return LINKEDIN_AUTH_URL + "?" + urllib.parse.urlencode(params)


def exchange_code_for_token(code: str) -> dict:
    response = requests.post(
        LINKEDIN_TOKEN_URL,
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": settings.LINKEDIN_REDIRECT_URI,
            "client_id": settings.LINKEDIN_CLIENT_ID,
            "client_secret": settings.LINKEDIN_CLIENT_SECRET,
        },
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        timeout=HTTP_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    return response.json()


def get_linkedin_profile_id(access_token: str) -> str:
    response = requests.get(
        LINKEDIN_PROFILE_URL,
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=HTTP_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    return response.json()["sub"]


def refresh_linkedin_access_token(refresh_token: str) -> dict:
    response = requests.post(
        LINKEDIN_TOKEN_URL,
        data={
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": settings.LINKEDIN_CLIENT_ID,
            "client_secret": settings.LINKEDIN_CLIENT_SECRET,
        },
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        timeout=HTTP_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    return response.json()


def ensure_valid_token(account: SocialAccount, db: Session) -> str:
    access_token = decrypt_token(account.access_token)
    if account.expires_at is None:
        return access_token

    expires_at = account.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)

    if expires_at > datetime.now(timezone.utc) + timedelta(minutes=5):
        return access_token

    if not account.refresh_token:
        account.needs_reconnect = True
        db.commit()
        raise ReauthRequiredError(
            f"{account.platform} token expired and no refresh token is available. Please reconnect."
        )

    decrypted_refresh = decrypt_token(account.refresh_token)
    try:
        token_data = refresh_linkedin_access_token(decrypted_refresh)
    except requests.RequestException as exc:
        account.needs_reconnect = True
        db.commit()
        raise ReauthRequiredError(
            f"{account.platform} token refresh failed. Please reconnect."
        ) from exc

    new_access = token_data["access_token"]
    account.access_token = encrypt_token(new_access)
    account.needs_reconnect = False
    if token_data.get("refresh_token"):
        account.refresh_token = encrypt_token(token_data["refresh_token"])
    if token_data.get("expires_in"):
        account.expires_at = datetime.now(timezone.utc) + timedelta(seconds=int(token_data["expires_in"]))
    db.commit()
    return new_access


def validate_instagram_credentials(access_token: str, ig_user_id: str) -> None:
    response = requests.get(
        f"https://graph.facebook.com/v23.0/{ig_user_id}",
        params={"fields": "id", "access_token": access_token},
        timeout=HTTP_TIMEOUT_SECONDS,
    )
    if response.status_code != 200 or response.json().get("id") != ig_user_id:
        raise ValueError("Invalid Instagram credentials")
