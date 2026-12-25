from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

from app.models.post import Post
from app.models.social_account import SocialAccount
from app.models.user import User
from app.services.crypto import encrypt_token
from app.services.publish_service import (
    AmbiguousPublishError,
    PermanentPublishError,
    RetryablePublishError,
)
from app.tasks.dispatcher import dispatch_due_posts
from app.tasks.instagram import publish_instagram_task
from app.tasks.linkedin import _compute_backoff_seconds, publish_linkedin_task


def _create_user_and_accounts(db_session):
    user = User(email="worker@example.com", password_hash="hash")
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    li = SocialAccount(
        user_id=user.id,
        platform="linkedin",
        platform_user_id="li-worker-1",
        access_token=encrypt_token("li-secret"),
    )
    ig = SocialAccount(
        user_id=user.id,
        platform="instagram",
        platform_user_id="ig-worker-1",
        access_token=encrypt_token("ig-secret"),
    )
    db_session.add_all([li, ig])
    db_session.commit()
    return user


def test_dispatcher_enqueues_due_posts_and_recovers_stale_leases(
    db_session, mock_celery
):
    user = _create_user_and_accounts(db_session)
    now = datetime.now(timezone.utc)

    due_li = Post(
        user_id=user.id,
        platform="linkedin",
        content="Due now",
        status="scheduled",
        scheduled_at=now - timedelta(minutes=1),
    )
    future_li = Post(
        user_id=user.id,
        platform="linkedin",
        content="Future",
        status="scheduled",
        scheduled_at=now + timedelta(hours=1),
    )
    due_retry_ig = Post(
        user_id=user.id,
        platform="instagram",
        content="Retry now",
        media_url="https://example.com/img.jpg",
        status="retrying",
        next_retry_at=now - timedelta(seconds=5),
    )
    stale_queued = Post(
        user_id=user.id,
        platform="linkedin",
        content="Stale lease",
        status="queued",
        scheduled_at=now - timedelta(minutes=20),
        locked_at=now - timedelta(minutes=10),
    )
    db_session.add_all([due_li, future_li, due_retry_ig, stale_queued])
    db_session.commit()

    count = dispatch_due_posts()
    assert count == 3
    assert mock_celery["linkedin_delay"].call_count == 2
    assert mock_celery["instagram_delay"].call_count == 1

    db_session.refresh(due_li)
    db_session.refresh(future_li)
    assert due_li.status == "queued"
    assert due_li.locked_at is not None
    assert future_li.status == "scheduled"


def test_linkedin_task_atomic_claim_and_missing_post_guard(db_session, monkeypatch):
    user = _create_user_and_accounts(db_session)

    # Missing post does not crash
    publish_linkedin_task(999999)

    # Already published post is not re-published
    published_post = Post(
        user_id=user.id,
        platform="linkedin",
        content="Done",
        status="published",
    )
    db_session.add(published_post)
    db_session.commit()
    db_session.refresh(published_post)

    pub_mock = MagicMock()
    monkeypatch.setattr("app.tasks.linkedin.publish_linkedin_with_image", pub_mock)
    publish_linkedin_task(published_post.id)
    pub_mock.assert_not_called()


def test_linkedin_task_retryable_429_and_permanent_4xx(db_session, monkeypatch):
    user = _create_user_and_accounts(db_session)

    post_429 = Post(
        user_id=user.id,
        platform="linkedin",
        content="Rate limited",
        status="queued",
        max_retries=2,
    )
    post_4xx = Post(
        user_id=user.id,
        platform="linkedin",
        content="Bad payload",
        status="queued",
        max_retries=2,
    )
    db_session.add_all([post_429, post_4xx])
    db_session.commit()
    db_session.refresh(post_429)
    db_session.refresh(post_4xx)

    monkeypatch.setattr(
        "app.tasks.linkedin.publish_linkedin_with_image",
        MagicMock(side_effect=RetryablePublishError("429", retry_after_seconds=120)),
    )
    publish_linkedin_task(post_429.id)
    db_session.refresh(post_429)
    assert post_429.status == "retrying"
    assert post_429.retry_count == 1
    assert post_429.next_retry_at is not None
    assert post_429.locked_at is None

    monkeypatch.setattr(
        "app.tasks.linkedin.publish_linkedin_with_image",
        MagicMock(side_effect=PermanentPublishError("400 bad request")),
    )
    publish_linkedin_task(post_4xx.id)
    db_session.refresh(post_4xx)
    assert post_4xx.status == "failed"
    assert post_4xx.retry_count == 0
    assert "400 bad request" in post_4xx.error_message


def test_instagram_task_reuses_ig_container_id_on_retry(db_session, monkeypatch):
    user = _create_user_and_accounts(db_session)

    post = Post(
        user_id=user.id,
        platform="instagram",
        content="IG retry",
        media_url="https://example.com/pic.jpg",
        status="queued",
        max_retries=3,
    )
    db_session.add(post)
    db_session.commit()
    db_session.refresh(post)

    # First attempt: container created & persisted, then publish fails transiently
    create_mock = MagicMock(return_value="container-abc")
    monkeypatch.setattr("app.tasks.instagram.create_media_container", create_mock)
    monkeypatch.setattr("app.tasks.instagram.wait_for_container", lambda tok, cid: None)
    monkeypatch.setattr(
        "app.tasks.instagram.publish_media",
        MagicMock(side_effect=RetryablePublishError("503 unavailable")),
    )

    publish_instagram_task(post.id)
    db_session.refresh(post)
    assert post.status == "retrying"
    assert post.ig_container_id == "container-abc"
    assert create_mock.call_count == 1

    # Second attempt: existing container is checked and reused (create_media_container NOT called again)
    monkeypatch.setattr(
        "app.tasks.instagram.check_media_container_status",
        lambda tok, cid: "FINISHED",
    )
    monkeypatch.setattr(
        "app.tasks.instagram.publish_media",
        MagicMock(return_value="ig-published-999"),
    )

    publish_instagram_task(post.id)
    db_session.refresh(post)
    assert post.status == "published"
    assert post.external_post_id == "ig-published-999"
    assert post.published_at is not None
    assert create_mock.call_count == 1


def test_dispatcher_ignores_publishing_cancelled_published_and_future_retrying(
    db_session, mock_celery
):
    user = _create_user_and_accounts(db_session)
    now = datetime.now(timezone.utc)

    db_session.add_all(
        [
            Post(
                user_id=user.id,
                platform="linkedin",
                content="Stale publishing",
                status="publishing",
                locked_at=now - timedelta(hours=1),
            ),
            Post(
                user_id=user.id,
                platform="linkedin",
                content="Future retry",
                status="retrying",
                next_retry_at=now + timedelta(minutes=10),
            ),
            Post(
                user_id=user.id,
                platform="linkedin",
                content="Cancelled",
                status="cancelled",
                scheduled_at=now - timedelta(minutes=5),
            ),
            Post(
                user_id=user.id,
                platform="linkedin",
                content="Published",
                status="published",
                scheduled_at=now - timedelta(minutes=5),
            ),
        ]
    )
    db_session.commit()

    assert dispatch_due_posts() == 0
    mock_celery["linkedin_delay"].assert_not_called()


def test_worker_skips_publishing_and_cancelled_and_exhausts_retries_and_ambiguous(
    db_session, monkeypatch
):
    user = _create_user_and_accounts(db_session)
    pub_mock = MagicMock()
    monkeypatch.setattr("app.tasks.linkedin.publish_linkedin_with_image", pub_mock)

    for status in ("publishing", "cancelled"):
        p = Post(user_id=user.id, platform="linkedin", content=status, status=status)
        db_session.add(p)
        db_session.commit()
        db_session.refresh(p)
        publish_linkedin_task(p.id)
    pub_mock.assert_not_called()

    # Retry exhaustion -> failed
    exhausted = Post(
        user_id=user.id,
        platform="linkedin",
        content="Exhausted",
        status="queued",
        retry_count=3,
        max_retries=3,
    )
    ambiguous = Post(
        user_id=user.id,
        platform="linkedin",
        content="Ambiguous",
        status="queued",
        max_retries=3,
    )
    db_session.add_all([exhausted, ambiguous])
    db_session.commit()
    db_session.refresh(exhausted)
    db_session.refresh(ambiguous)

    monkeypatch.setattr(
        "app.tasks.linkedin.publish_linkedin_with_image",
        MagicMock(side_effect=RetryablePublishError("503 down")),
    )
    publish_linkedin_task(exhausted.id)
    db_session.refresh(exhausted)
    assert exhausted.status == "failed"
    assert exhausted.locked_at is None

    monkeypatch.setattr(
        "app.tasks.linkedin.publish_linkedin_with_image",
        MagicMock(side_effect=AmbiguousPublishError("read timeout")),
    )
    publish_linkedin_task(ambiguous.id)
    db_session.refresh(ambiguous)
    assert ambiguous.status == "failed"
    assert ambiguous.retry_count == 0
    assert "read timeout" in ambiguous.error_message

    # Backoff bounds & Retry-After cap
    delay = _compute_backoff_seconds(1)
    assert 30 <= delay <= 35
    capped = _compute_backoff_seconds(1, retry_after_seconds=999999)
    assert capped == 900
