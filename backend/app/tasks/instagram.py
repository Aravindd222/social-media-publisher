from datetime import datetime, timedelta, timezone
import logging

from app.celery_app import celery_app
from app.database import SessionLocal
from app.logging_config import bind_log_context, reset_log_context
from app.metrics import PUBLISH_OUTCOMES_TOTAL
from app.models.post import Post
from app.models.social_account import SocialAccount
from app.services.crypto import decrypt_token
from app.services.publish_service import (
    AmbiguousPublishError,
    PermanentPublishError,
    RetryablePublishError,
    check_media_container_status,
    create_media_container,
    publish_media,
    wait_for_container,
)
from app.tasks.linkedin import _compute_backoff_seconds

logger = logging.getLogger(__name__)


@celery_app.task(name="app.tasks.instagram.publish_instagram_task", bind=True)
def publish_instagram_task(self, post_id: int) -> None:
    tokens = bind_log_context(
        task_id=getattr(self.request, "id", None),
        post_id=post_id,
        platform="instagram",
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
                SocialAccount.platform == "instagram",
            )
            .first()
        )
        if not account:
            raise PermanentPublishError("Instagram not connected")
        if not post.media_url:
            raise PermanentPublishError("Instagram post requires media_url")

        access_token = decrypt_token(account.access_token)

        creation_id = post.ig_container_id
        if creation_id:
            status = check_media_container_status(access_token, creation_id)
            if status in ("ERROR", "EXPIRED"):
                creation_id = None
            elif status != "FINISHED":
                wait_for_container(access_token, creation_id)

        if not creation_id:
            creation_id = create_media_container(
                access_token=access_token,
                ig_user_id=account.platform_user_id,
                image_url=post.media_url,
                caption=post.content,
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
        PUBLISH_OUTCOMES_TOTAL.labels(platform="instagram", outcome="published").inc()
        logger.info("Published Instagram post", extra={"event": "publish_succeeded"})

    except AmbiguousPublishError as exc:
        db.rollback()
        post = db.query(Post).filter(Post.id == post_id).first()
        if post is not None:
            post.status = "failed"
            post.locked_at = None
            post.error_message = str(exc)
            db.commit()
        PUBLISH_OUTCOMES_TOTAL.labels(platform="instagram", outcome="ambiguous").inc()
        logger.error("Ambiguous Instagram publish outcome: %s", exc, extra={"event": "publish_ambiguous"})

    except PermanentPublishError as exc:
        db.rollback()
        post = db.query(Post).filter(Post.id == post_id).first()
        if post is not None:
            post.status = "failed"
            post.locked_at = None
            post.error_message = str(exc)
            db.commit()
        PUBLISH_OUTCOMES_TOTAL.labels(platform="instagram", outcome="failed").inc()
        logger.warning("Permanent Instagram publish failure: %s", exc, extra={"event": "publish_failed"})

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
                PUBLISH_OUTCOMES_TOTAL.labels(platform="instagram", outcome="retrying").inc()
                logger.warning("Retryable Instagram publish failure; scheduled retry: %s", exc, extra={"event": "publish_retrying"})
            else:
                post.status = "failed"
                post.locked_at = None
                post.error_message = str(exc)
                PUBLISH_OUTCOMES_TOTAL.labels(platform="instagram", outcome="failed").inc()
                logger.error("Instagram publish retries exhausted: %s", exc, extra={"event": "publish_failed"})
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
                PUBLISH_OUTCOMES_TOTAL.labels(platform="instagram", outcome="retrying").inc()
            else:
                post.status = "failed"
                post.locked_at = None
                post.error_message = str(exc)
                PUBLISH_OUTCOMES_TOTAL.labels(platform="instagram", outcome="failed").inc()
            db.commit()
        logger.exception("Unexpected Instagram publish error", extra={"event": "publish_error"})

    finally:
        db.close()
        reset_log_context(tokens)
