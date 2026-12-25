from datetime import datetime, timedelta, timezone
import random

from app.celery_app import celery_app
from app.config import settings
from app.database import SessionLocal
from app.models.post import Post
from app.models.social_account import SocialAccount
from app.services.oauth_service import ReauthRequiredError, ensure_valid_token
from app.services.publish_service import (
    AmbiguousPublishError,
    PermanentPublishError,
    RetryablePublishError,
    publish_linkedin_with_image,
)


def _compute_backoff_seconds(retry_count: int, retry_after_seconds: int | None = None) -> int:
    if retry_after_seconds is not None:
        return max(1, min(retry_after_seconds, settings.RETRY_BACKOFF_MAX_SECONDS))
    base = settings.RETRY_BACKOFF_BASE_SECONDS * (2 ** max(0, retry_count - 1))
    capped = min(base, settings.RETRY_BACKOFF_MAX_SECONDS)
    jitter = int(random.uniform(0, 5))
    return capped + jitter


@celery_app.task(name="app.tasks.linkedin.publish_linkedin_task")
def publish_linkedin_task(post_id: int) -> None:
    db = SessionLocal()
    now = datetime.now(timezone.utc)

    try:
        claimed = (
            db.query(Post)
            .filter(
                Post.id == post_id,
                Post.status.in_(["queued", "retrying", "scheduled"]),
            )
            .update(
                {"status": "publishing", "locked_at": now},
                synchronize_session=False,
            )
        )
        db.commit()
        if claimed == 0:
            return

        post = db.query(Post).filter(Post.id == post_id).first()
        if not post:
            return

        account = (
            db.query(SocialAccount)
            .filter(
                SocialAccount.user_id == post.user_id,
                SocialAccount.platform == "linkedin",
            )
            .first()
        )
        if not account:
            raise PermanentPublishError("LinkedIn not connected")

        access_token = ensure_valid_token(account, db)

        external_post_id = publish_linkedin_with_image(
            token=access_token,
            linkedin_user_id=account.platform_user_id,
            text=post.content,
            image_url=post.media_url,
        )

        post.status = "published"
        post.published_at = datetime.now(timezone.utc)
        post.external_post_id = external_post_id
        post.locked_at = None
        post.error_message = None
        db.commit()

    except (PermanentPublishError, ReauthRequiredError, AmbiguousPublishError) as exc:
        db.rollback()
        post = db.query(Post).filter(Post.id == post_id).first()
        if post is not None:
            post.status = "failed"
            post.locked_at = None
            post.error_message = str(exc)
            db.commit()

    except RetryablePublishError as exc:
        db.rollback()
        post = db.query(Post).filter(Post.id == post_id).first()
        if post is not None:
            if post.retry_count < post.max_retries:
                post.retry_count += 1
                delay = _compute_backoff_seconds(post.retry_count, exc.retry_after_seconds)
                post.status = "retrying"
                post.next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=delay)
                post.locked_at = None
                post.error_message = str(exc)
            else:
                post.status = "failed"
                post.locked_at = None
                post.error_message = str(exc)
            db.commit()

    except Exception as exc:
        db.rollback()
        post = db.query(Post).filter(Post.id == post_id).first()
        if post is not None:
            if post.retry_count < post.max_retries:
                post.retry_count += 1
                delay = _compute_backoff_seconds(post.retry_count)
                post.status = "retrying"
                post.next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=delay)
                post.locked_at = None
                post.error_message = str(exc)
            else:
                post.status = "failed"
                post.locked_at = None
                post.error_message = str(exc)
            db.commit()

    finally:
        db.close()
