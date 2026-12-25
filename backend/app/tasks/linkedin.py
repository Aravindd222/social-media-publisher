from datetime import datetime, timedelta, timezone
import logging
import random

from app.celery_app import celery_app
from app.config import settings
from app.database import SessionLocal
from app.logging_config import bind_log_context, reset_log_context
from app.metrics import PUBLISH_OUTCOMES_TOTAL
from app.models.post import Post
from app.models.social_account import SocialAccount
from app.services.oauth_service import ReauthRequiredError, ensure_valid_token
from app.services.publish_service import (
    AmbiguousPublishError,
    PermanentPublishError,
    RetryablePublishError,
    publish_linkedin_with_image,
)

logger = logging.getLogger(__name__)


def _compute_backoff_seconds(retry_count: int, retry_after_seconds: int | None = None) -> int:
    if retry_after_seconds is not None:
        return max(1, min(retry_after_seconds, settings.RETRY_BACKOFF_MAX_SECONDS))
    base = settings.RETRY_BACKOFF_BASE_SECONDS * (2 ** max(0, retry_count - 1))
    capped = min(base, settings.RETRY_BACKOFF_MAX_SECONDS)
    jitter = int(random.uniform(0, 5))
    return capped + jitter


@celery_app.task(name="app.tasks.linkedin.publish_linkedin_task", bind=True)
def publish_linkedin_task(self, post_id: int) -> None:
    tokens = bind_log_context(
        task_id=getattr(self.request, "id", None),
        post_id=post_id,
        platform="linkedin",
    )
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
        PUBLISH_OUTCOMES_TOTAL.labels(platform="linkedin", outcome="published").inc()
        logger.info("Published LinkedIn post", extra={"event": "publish_succeeded"})

    except AmbiguousPublishError as exc:
        db.rollback()
        post = db.query(Post).filter(Post.id == post_id).first()
        if post is not None:
            post.status = "failed"
            post.locked_at = None
            post.error_message = str(exc)
            db.commit()
        PUBLISH_OUTCOMES_TOTAL.labels(platform="linkedin", outcome="ambiguous").inc()
        logger.error("Ambiguous LinkedIn publish outcome: %s", exc, extra={"event": "publish_ambiguous"})

    except (PermanentPublishError, ReauthRequiredError) as exc:
        db.rollback()
        post = db.query(Post).filter(Post.id == post_id).first()
        if post is not None:
            post.status = "failed"
            post.locked_at = None
            post.error_message = str(exc)
            db.commit()
        PUBLISH_OUTCOMES_TOTAL.labels(platform="linkedin", outcome="failed").inc()
        logger.warning("Permanent LinkedIn publish failure: %s", exc, extra={"event": "publish_failed"})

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
                PUBLISH_OUTCOMES_TOTAL.labels(platform="linkedin", outcome="retrying").inc()
                logger.warning("Retryable LinkedIn publish failure; scheduled retry: %s", exc, extra={"event": "publish_retrying"})
            else:
                post.status = "failed"
                post.locked_at = None
                post.error_message = str(exc)
                PUBLISH_OUTCOMES_TOTAL.labels(platform="linkedin", outcome="failed").inc()
                logger.error("LinkedIn publish retries exhausted: %s", exc, extra={"event": "publish_failed"})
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
                PUBLISH_OUTCOMES_TOTAL.labels(platform="linkedin", outcome="retrying").inc()
            else:
                post.status = "failed"
                post.locked_at = None
                post.error_message = str(exc)
                PUBLISH_OUTCOMES_TOTAL.labels(platform="linkedin", outcome="failed").inc()
            db.commit()
        logger.exception("Unexpected LinkedIn publish error", extra={"event": "publish_error"})

    finally:
        db.close()
        reset_log_context(tokens)
