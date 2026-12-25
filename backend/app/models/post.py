from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.sql import func

from app.database import Base


class Post(Base):
    __tablename__ = "posts"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)

    platform = Column(String, nullable=False)
    content = Column(String, nullable=False)
    media_url = Column(String, nullable=True)

    scheduled_at = Column(DateTime(timezone=True), nullable=True)
    celery_task_id = Column(String, nullable=True)
    status = Column(String, nullable=False, default="pending")

    idempotency_key = Column(String, nullable=True)
    retry_count = Column(Integer, nullable=False, default=0, server_default="0")
    max_retries = Column(Integer, nullable=False, default=3, server_default="3")
    next_retry_at = Column(DateTime(timezone=True), nullable=True)
    locked_at = Column(DateTime(timezone=True), nullable=True)
    external_post_id = Column(String, nullable=True)
    ig_container_id = Column(String, nullable=True)

    published_at = Column(DateTime(timezone=True), nullable=True)
    error_message = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key", name="uq_posts_user_idempotency_key"),
        Index("idx_posts_status", "status"),
        Index("idx_posts_scheduled_at", "scheduled_at"),
        Index("idx_posts_platform", "platform"),
        Index("idx_posts_dispatch_due", "status", "scheduled_at", "next_retry_at"),
    )
