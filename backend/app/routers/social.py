from datetime import datetime, timedelta, timezone
from typing import Optional
import urllib.parse

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Response, UploadFile
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models.post import Post
from app.models.social_account import SocialAccount
from app.routers.auth import get_current_user
from app.schemas.post import InstagramConnectRequest
from app.services.crypto import decrypt_token, encrypt_token
from app.services.oauth_service import (
    ReauthRequiredError,
    consume_linkedin_oauth_state,
    create_linkedin_oauth_state,
    ensure_valid_token,
    exchange_code_for_token,
    get_linkedin_auth_url,
    get_linkedin_profile_id,
    validate_instagram_credentials,
)
from app.services.publish_service import (
    PermanentPublishError,
    create_media_container,
    publish_linkedin_with_image,
    publish_media,
    wait_for_container,
)
from app.services.rate_limit import enforce_publish_rate_limit
from app.services.storage import save_image_and_get_url

router = APIRouter(prefix="/social", tags=["Social"])


def rate_limit_publish(response: Response, user=Depends(get_current_user)) -> None:
    enforce_publish_rate_limit(user.id, response)


def _check_idempotency(db: Session, user_id: int, idempotency_key: str | None):
    if not idempotency_key:
        return None
    existing = (
        db.query(Post)
        .filter(Post.user_id == user_id, Post.idempotency_key == idempotency_key)
        .first()
    )
    if not existing:
        return None
    if existing.status == "publishing":
        raise HTTPException(status_code=409, detail="Request is already in progress")
    if existing.status == "published":
        return {
            "status": "published",
            "post_id": existing.id,
            "external_post_id": existing.external_post_id,
        }
    if existing.status in ("scheduled", "queued", "retrying"):
        return {
            "status": "scheduled",
            "post_id": existing.id,
            "run_at": existing.scheduled_at,
        }
    if existing.status == "failed":
        raise HTTPException(
            status_code=502,
            detail=existing.error_message or "Previous publish attempt failed",
        )
    raise HTTPException(status_code=409, detail=f"Post already exists with status '{existing.status}'")


@router.post("/connect/linkedin/init", dependencies=[Depends(rate_limit_publish)])
def init_linkedin_connect(user=Depends(get_current_user)):
    state = create_linkedin_oauth_state(user.id)
    auth_url = get_linkedin_auth_url(state)
    return {"auth_url": auth_url}


@router.get("/callback/linkedin")
def linkedin_callback(
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
    error_description: Optional[str] = None,
    db: Session = Depends(get_db),
):
    if error:
        encoded_err = urllib.parse.quote(error_description or error)
        return RedirectResponse(
            f"{settings.FRONTEND_URL}/settings?error={encoded_err}",
            status_code=303,
        )
    if not code or not state:
        raise HTTPException(status_code=400, detail="Authorization code or state missing")

    user_id = consume_linkedin_oauth_state(state)
    if not user_id:
        raise HTTPException(status_code=400, detail="Invalid or expired OAuth state")

    try:
        token_data = exchange_code_for_token(code)
    except Exception:
        raise HTTPException(status_code=400, detail="LinkedIn token exchange failed")

    raw_access_token = token_data["access_token"]
    raw_refresh_token = token_data.get("refresh_token")
    expires_in = token_data.get("expires_in")
    expires_at = (
        datetime.now(timezone.utc) + timedelta(seconds=int(expires_in))
        if expires_in is not None
        else None
    )

    linkedin_id = get_linkedin_profile_id(raw_access_token)

    account = (
        db.query(SocialAccount)
        .filter(
            SocialAccount.user_id == user_id,
            SocialAccount.platform == "linkedin",
        )
        .first()
    )

    encrypted_access = encrypt_token(raw_access_token)
    encrypted_refresh = encrypt_token(raw_refresh_token) if raw_refresh_token else None

    if not account:
        account = SocialAccount(
            user_id=user_id,
            platform="linkedin",
            access_token=encrypted_access,
            refresh_token=encrypted_refresh,
            expires_at=expires_at,
            platform_user_id=linkedin_id,
        )
        db.add(account)
    else:
        account.access_token = encrypted_access
        if encrypted_refresh is not None:
            account.refresh_token = encrypted_refresh
        account.expires_at = expires_at
        account.platform_user_id = linkedin_id

    db.commit()
    return RedirectResponse(f"{settings.FRONTEND_URL}/settings", status_code=303)


@router.get("/status")
def social_status(
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    linkedin_account = (
        db.query(SocialAccount)
        .filter(
            SocialAccount.user_id == user.id,
            SocialAccount.platform == "linkedin",
        )
        .first()
    )

    instagram_account = (
        db.query(SocialAccount)
        .filter(
            SocialAccount.user_id == user.id,
            SocialAccount.platform == "instagram",
        )
        .first()
    )
    return {
        "linkedin_connected": bool(linkedin_account),
        "instagram_connected": bool(instagram_account),
    }


@router.post("/publish", dependencies=[Depends(rate_limit_publish)])
def publish_post(
    content: str = Form(...),
    image: UploadFile | None = File(None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    cached = _check_idempotency(db, user.id, idempotency_key)
    if cached is not None:
        return cached

    account = (
        db.query(SocialAccount)
        .filter(
            SocialAccount.user_id == user.id,
            SocialAccount.platform == "linkedin",
        )
        .first()
    )
    if not account:
        raise HTTPException(status_code=400, detail="LinkedIn not connected")

    try:
        access_token = ensure_valid_token(account, db)
    except ReauthRequiredError as exc:
        raise HTTPException(status_code=401, detail=str(exc))

    image_url = save_image_and_get_url(image) if image else None
    now = datetime.now(timezone.utc)
    post = Post(
        user_id=user.id,
        platform="linkedin",
        content=content,
        media_url=image_url,
        status="publishing",
        locked_at=now,
        idempotency_key=idempotency_key,
    )
    db.add(post)
    db.commit()
    db.refresh(post)

    try:
        external_post_id = publish_linkedin_with_image(
            access_token, account.platform_user_id, content, image_url
        )
        post.status = "published"
        post.published_at = datetime.now(timezone.utc)
        post.external_post_id = external_post_id
        post.locked_at = None
        post.error_message = None
        db.commit()
        return {
            "status": "published",
            "post_id": post.id,
            "external_post_id": external_post_id,
        }
    except PermanentPublishError as exc:
        post.status = "failed"
        post.error_message = str(exc)
        post.locked_at = None
        db.commit()
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        post.status = "failed"
        post.error_message = str(exc)
        post.locked_at = None
        db.commit()
        raise HTTPException(status_code=502, detail=str(exc))


@router.post("/schedule/linkedin", dependencies=[Depends(rate_limit_publish)])
def schedule_linkedin_post(
    content: str = Form(...),
    scheduled_at: datetime = Form(...),
    image: UploadFile | None = File(None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    cached = _check_idempotency(db, user.id, idempotency_key)
    if cached is not None:
        return cached

    eta = scheduled_at.astimezone(timezone.utc)
    image_url = save_image_and_get_url(image) if image else None

    post = Post(
        user_id=user.id,
        platform="linkedin",
        content=content,
        media_url=image_url,
        scheduled_at=eta,
        status="scheduled",
        celery_task_id=None,
        idempotency_key=idempotency_key,
    )
    db.add(post)
    db.commit()
    db.refresh(post)

    return {"status": "scheduled", "post_id": post.id}


@router.post("/connect/instagram", dependencies=[Depends(rate_limit_publish)])
def connect_instagram(
    data: InstagramConnectRequest,
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        validate_instagram_credentials(data.access_token, data.ig_user_id)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid Instagram credentials")

    encrypted_token = encrypt_token(data.access_token)

    account = (
        db.query(SocialAccount)
        .filter(
            SocialAccount.user_id == user.id,
            SocialAccount.platform == "instagram",
        )
        .first()
    )

    if account:
        account.access_token = encrypted_token
        account.platform_user_id = data.ig_user_id
    else:
        account = SocialAccount(
            user_id=user.id,
            platform="instagram",
            access_token=encrypted_token,
            platform_user_id=data.ig_user_id,
        )
        db.add(account)

    db.commit()
    return {"status": "instagram connected"}


@router.post("/publish/instagram", dependencies=[Depends(rate_limit_publish)])
def publish_instagram(
    caption: str = Form(...),
    image: UploadFile = File(...),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    cached = _check_idempotency(db, user.id, idempotency_key)
    if cached is not None:
        return cached

    account = (
        db.query(SocialAccount)
        .filter(
            SocialAccount.user_id == user.id,
            SocialAccount.platform == "instagram",
        )
        .first()
    )
    if not account:
        raise HTTPException(status_code=400, detail="Instagram not connected")

    access_token = decrypt_token(account.access_token)
    image_url = save_image_and_get_url(image)
    now = datetime.now(timezone.utc)

    post = Post(
        user_id=user.id,
        platform="instagram",
        content=caption,
        media_url=image_url,
        status="publishing",
        locked_at=now,
        idempotency_key=idempotency_key,
    )
    db.add(post)
    db.commit()
    db.refresh(post)

    try:
        creation_id = create_media_container(
            access_token=access_token,
            ig_user_id=account.platform_user_id,
            image_url=image_url,
            caption=caption,
        )
        post.ig_container_id = creation_id
        db.commit()

        wait_for_container(access_token, creation_id)

        external_post_id = publish_media(
            access_token=access_token,
            ig_user_id=account.platform_user_id,
            creation_id=creation_id,
        )

        post.status = "published"
        post.published_at = datetime.now(timezone.utc)
        post.external_post_id = external_post_id
        post.locked_at = None
        post.error_message = None
        db.commit()
        return {
            "status": "published",
            "post_id": post.id,
            "external_post_id": external_post_id,
        }
    except PermanentPublishError as exc:
        post.status = "failed"
        post.error_message = str(exc)
        post.locked_at = None
        db.commit()
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        post.status = "failed"
        post.error_message = str(exc)
        post.locked_at = None
        db.commit()
        raise HTTPException(status_code=502, detail=str(exc))


@router.post("/schedule/instagram", dependencies=[Depends(rate_limit_publish)])
def schedule_instagram_post(
    caption: str = Form(...),
    scheduled_at: datetime = Form(...),
    image: UploadFile = File(...),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    cached = _check_idempotency(db, user.id, idempotency_key)
    if cached is not None:
        return cached

    account = (
        db.query(SocialAccount)
        .filter(
            SocialAccount.user_id == user.id,
            SocialAccount.platform == "instagram",
        )
        .first()
    )
    if not account:
        raise HTTPException(status_code=400, detail="Instagram not connected")

    image_url = save_image_and_get_url(image)
    eta = scheduled_at.astimezone(timezone.utc)

    post = Post(
        user_id=user.id,
        platform="instagram",
        content=caption,
        media_url=image_url,
        scheduled_at=eta,
        status="scheduled",
        celery_task_id=None,
        idempotency_key=idempotency_key,
    )
    db.add(post)
    db.commit()
    db.refresh(post)

    return {"status": "scheduled", "post_id": post.id, "run_at": eta}


@router.put("/{post_id}", dependencies=[Depends(rate_limit_publish)])
def edit_scheduled_post(
    post_id: int,
    content: str = Form(...),
    scheduled_at: datetime = Form(...),
    image: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    post = (
        db.query(Post)
        .filter(
            Post.id == post_id,
            Post.user_id == user.id,
        )
        .first()
    )

    if not post:
        raise HTTPException(status_code=404, detail="Post not found")

    if post.status in ("publishing", "published"):
        raise HTTPException(
            status_code=409,
            detail=f"Cannot edit post in '{post.status}' state",
        )

    if post.status not in ("scheduled", "retrying"):
        raise HTTPException(
            status_code=400,
            detail="Only scheduled or retrying posts can be edited",
        )

    if post.platform not in ("linkedin", "instagram"):
        raise HTTPException(status_code=400, detail="Unsupported platform")

    new_media_url = save_image_and_get_url(image) if image else post.media_url
    eta = scheduled_at.astimezone(timezone.utc)

    updated = (
        db.query(Post)
        .filter(
            Post.id == post_id,
            Post.user_id == user.id,
            Post.status.in_(["scheduled", "retrying"]),
        )
        .update(
            {
                "content": content,
                "media_url": new_media_url,
                "scheduled_at": eta,
                "status": "scheduled",
                "retry_count": 0,
                "next_retry_at": None,
                "locked_at": None,
                "error_message": None,
            },
            synchronize_session=False,
        )
    )
    db.commit()

    if updated == 0:
        raise HTTPException(status_code=409, detail="Post state changed concurrently")

    return {
        "status": "rescheduled",
        "post_id": post.id,
        "new_media_url": new_media_url,
    }


@router.delete("/account/{platform}")
def delete_social_account(
    platform: str,
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    account = (
        db.query(SocialAccount)
        .filter(
            SocialAccount.user_id == user.id,
            SocialAccount.platform == platform,
        )
        .first()
    )

    if not account:
        raise HTTPException(status_code=404, detail=f"{platform} account not found")

    db.delete(account)
    db.commit()

    return {"status": f"{platform} disconnected"}
