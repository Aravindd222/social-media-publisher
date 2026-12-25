from datetime import datetime, timedelta, timezone
import logging

from sqlalchemy import and_, or_

from app.celery_app import celery_app
from app.config import settings
from app.database import SessionLocal
from app.logging_config import bind_log_context, reset_log_context
from app.models.post import Post
from app.tasks.instagram import publish_instagram_task
from app.tasks.linkedin import publish_linkedin_task

logger = logging.getLogger(__name__)


@celery_app.task(name="app.tasks.dispatcher.dispatch_due_posts", bind=True)
def dispatch_due_posts(self) -> int:
    """Poll DB for due scheduled/retrying posts or stale queued leases and enqueue them."""
    tokens = bind_log_context(task_id=getattr(self.request, "id", None))
    db = SessionLocal()
    now = datetime.now(timezone.utc)
    lease_cutoff = now - timedelta(seconds=settings.DISPATCH_LEASE_TIMEOUT_SECONDS)

    try:
        due_filter = or_(
            and_(Post.status == "scheduled", Post.scheduled_at <= now),
            and_(Post.status == "retrying", Post.next_retry_at <= now),
            and_(Post.status == "queued", Post.locked_at < lease_cutoff),
        )
        query = (
            db.query(Post)
            .filter(due_filter)
            .order_by(Post.scheduled_at.asc(), Post.id.asc())
            .limit(settings.DISPATCH_BATCH_SIZE)
        )
        if db.bind is not None and db.bind.dialect.name != "sqlite":
            query = query.with_for_update(skip_locked=True)

        due_posts = query.all()
        if not due_posts:
            return 0

        dispatched_items: list[tuple[int, str]] = []
        for post in due_posts:
            post.status = "queued"
            post.locked_at = now
            dispatched_items.append((post.id, post.platform))

        # Commit status='queued' BEFORE enqueuing so workers never race ahead of DB state.
        db.commit()

        dispatched_count = 0
        for post_id, platform in dispatched_items:
            if platform == "linkedin":
                publish_linkedin_task.delay(post_id)
                dispatched_count += 1
            elif platform == "instagram":
                publish_instagram_task.delay(post_id)
                dispatched_count += 1

        if dispatched_count:
            logger.info(
                "Dispatched %d due posts",
                dispatched_count,
                extra={"event": "posts_dispatched", "count": dispatched_count},
            )
        return dispatched_count
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
        reset_log_context(tokens)
