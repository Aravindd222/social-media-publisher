from datetime import datetime, timedelta, timezone

from app.celery_app import celery_app
from app.database import SessionLocal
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


@celery_app.task(name="app.tasks.instagram.publish_instagram_task")
def publish_instagram_task(post_id: int) -> None:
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

    except (PermanentPublishError, AmbiguousPublishError) as exc:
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
