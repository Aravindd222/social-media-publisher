from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import time
import requests

from app.config import settings

REQUEST_TIMEOUT = (5, 25)


class PermanentPublishError(Exception):
    """Non-retryable publishing error (4xx validation/auth, missing data)."""


class RetryablePublishError(Exception):
    """Transient publishing error (429, 5xx, connect timeout, network error)."""

    def __init__(self, message: str, retry_after_seconds: int | None = None):
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class AmbiguousPublishError(Exception):
    """Read timeout on a non-idempotent publish POST where outcome is unknown."""


def _parse_retry_after(res: requests.Response) -> int | None:
    raw = res.headers.get("Retry-After")
    if not raw:
        return None
    cleaned = raw.strip()
    try:
        seconds = int(cleaned)
        return max(1, min(seconds, settings.RETRY_BACKOFF_MAX_SECONDS))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = int((dt - datetime.now(timezone.utc)).total_seconds())
        return max(1, min(delta, settings.RETRY_BACKOFF_MAX_SECONDS))
    except Exception:
        return None


def _raise_for_platform_response(res: requests.Response, platform: str) -> None:
    if res.status_code < 400:
        return
    snippet = (res.text or "")[:500]
    if res.status_code == 429:
        retry_after = _parse_retry_after(res)
        raise RetryablePublishError(
            f"{platform} rate limited (429): {snippet}",
            retry_after_seconds=retry_after,
        )
    if 500 <= res.status_code < 600:
        raise RetryablePublishError(f"{platform} server error ({res.status_code}): {snippet}")
    raise PermanentPublishError(f"{platform} client error ({res.status_code}): {snippet}")


def _request_with_classification(
    method: str,
    url: str,
    *,
    platform: str,
    ambiguous_on_read_timeout: bool = False,
    **kwargs,
) -> requests.Response:
    kwargs.setdefault("timeout", REQUEST_TIMEOUT)
    try:
        res = requests.request(method, url, **kwargs)
    except requests.ConnectTimeout as exc:
        raise RetryablePublishError(f"{platform} connect timeout: {exc}") from exc
    except requests.ReadTimeout as exc:
        if ambiguous_on_read_timeout:
            raise AmbiguousPublishError(
                f"{platform} read timeout during publish; outcome unknown: {exc}"
            ) from exc
        raise RetryablePublishError(f"{platform} read timeout: {exc}") from exc
    except requests.RequestException as exc:
        raise RetryablePublishError(f"{platform} network error: {exc}") from exc

    _raise_for_platform_response(res, platform)
    return res


def download_image_as_bytes(url: str) -> bytes:
    res = _request_with_classification("GET", url, platform="Media")
    return res.content


def post_to_linkedin(token: str, linkedin_user_id: str, text: str, asset=None) -> str | None:
    url = "https://api.linkedin.com/v2/ugcPosts"
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Restli-Protocol-Version": "2.0.0",
        "Content-Type": "application/json",
    }

    media_part = []
    category = "NONE"
    if asset:
        category = "IMAGE"
        media_part = [
            {
                "status": "READY",
                "media": asset,
                "title": {"text": "Image"},
            }
        ]

    payload = {
        "author": f"urn:li:person:{linkedin_user_id}",
        "lifecycleState": "PUBLISHED",
        "specificContent": {
            "com.linkedin.ugc.ShareContent": {
                "shareCommentary": {"text": text},
                "shareMediaCategory": category,
                "media": media_part,
            }
        },
        "visibility": {
            "com.linkedin.ugc.MemberNetworkVisibility": "PUBLIC",
        },
    }

    res = _request_with_classification(
        "POST",
        url,
        platform="LinkedIn",
        ambiguous_on_read_timeout=True,
        json=payload,
        headers=headers,
    )
    external_id = res.headers.get("x-restli-id")
    if not external_id and res.content:
        try:
            external_id = res.json().get("id")
        except ValueError:
            external_id = None
    return external_id


def register_image_upload(token: str, linkedin_user_id: str):
    url = "https://api.linkedin.com/v2/assets?action=registerUpload"
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Restli-Protocol-Version": "2.0.0",
        "Content-Type": "application/json",
    }
    payload = {
        "registerUploadRequest": {
            "owner": f"urn:li:person:{linkedin_user_id}",
            "recipes": ["urn:li:digitalmediaRecipe:feedshare-image"],
            "serviceRelationships": [
                {
                    "relationshipType": "OWNER",
                    "identifier": "urn:li:userGeneratedContent",
                }
            ],
        }
    }

    res = _request_with_classification(
        "POST",
        url,
        platform="LinkedIn",
        json=payload,
        headers=headers,
    )
    data = res.json()
    upload_url = data["value"]["uploadMechanism"][
        "com.linkedin.digitalmedia.uploading.MediaUploadHttpRequest"
    ]["uploadUrl"]
    asset = data["value"]["asset"]
    return upload_url, asset


def upload_image_to_linkedin(upload_url: str, image_bytes: bytes) -> None:
    headers = {"Content-Type": "application/octet-stream"}
    _request_with_classification(
        "PUT",
        upload_url,
        platform="LinkedIn",
        data=image_bytes,
        headers=headers,
    )


def publish_linkedin_with_image(token, linkedin_user_id, text, image_url=None) -> str | None:
    asset = None
    if image_url:
        image_bytes = download_image_as_bytes(image_url)
        upload_url, asset = register_image_upload(token, linkedin_user_id)
        upload_image_to_linkedin(upload_url, image_bytes)
    return post_to_linkedin(token, linkedin_user_id, text, asset)


# Instagram publish flow:


def create_media_container(
    access_token: str, ig_user_id: str, image_url: str, caption: str
) -> str:
    url = f"https://graph.facebook.com/v23.0/{ig_user_id}/media"
    params = {
        "image_url": image_url,
        "caption": caption,
        "access_token": access_token,
    }
    res = _request_with_classification(
        "POST",
        url,
        platform="Instagram",
        params=params,
    )
    return res.json()["id"]


def check_media_container_status(access_token: str, container_id: str) -> str | None:
    status_url = f"https://graph.facebook.com/v23.0/{container_id}"
    res = _request_with_classification(
        "GET",
        status_url,
        platform="Instagram",
        params={"fields": "status_code", "access_token": access_token},
    )
    return res.json().get("status_code")


def wait_for_container(access_token: str, container_id: str) -> None:
    for _ in range(10):
        status = check_media_container_status(access_token, container_id)
        if status == "FINISHED":
            return
        if status in ("ERROR", "EXPIRED"):
            raise PermanentPublishError(f"Instagram container failed: {status}")
        time.sleep(3)

    raise RetryablePublishError("Instagram container not ready in time")


def publish_media(access_token: str, ig_user_id: str, creation_id: str) -> str | None:
    url = f"https://graph.facebook.com/v23.0/{ig_user_id}/media_publish"
    res = _request_with_classification(
        "POST",
        url,
        platform="Instagram",
        ambiguous_on_read_timeout=True,
        params={"creation_id": creation_id, "access_token": access_token},
    )
    return res.json().get("id")
