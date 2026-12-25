from datetime import datetime, timedelta, timezone

from app.models.post import Post
from app.models.user import User


def test_posts_summary_and_listing(client, auth_headers, db_session):
    user = db_session.query(User).filter(User.email == "testuser@example.com").first()
    db_session.add_all(
        [
            Post(
                user_id=user.id,
                platform="linkedin",
                content="Scheduled post",
                status="scheduled",
                scheduled_at=datetime.now(timezone.utc) + timedelta(hours=1),
            ),
            Post(
                user_id=user.id,
                platform="instagram",
                content="Published post",
                status="published",
                published_at=datetime.now(timezone.utc),
            ),
            Post(
                user_id=user.id,
                platform="linkedin",
                content="Failed post",
                status="failed",
                error_message="boom",
            ),
        ]
    )
    db_session.commit()

    summary_res = client.get("/posts/summary", headers=auth_headers)
    assert summary_res.status_code == 200
    summary = summary_res.json()
    assert summary["total"] == 3
    assert summary["scheduled"] == 1
    assert summary["published"] == 1
    assert summary["failed"] == 1
    assert len(summary["recent"]) == 3

    scheduled_res = client.get("/posts/me?status=scheduled", headers=auth_headers)
    assert scheduled_res.status_code == 200
    assert len(scheduled_res.json()) == 1
    assert scheduled_res.json()[0]["content"] == "Scheduled post"


def test_get_post_and_cancel_scheduled_post(client, auth_headers, db_session, mock_celery):
    user = db_session.query(User).filter(User.email == "testuser@example.com").first()
    scheduled_post = Post(
        user_id=user.id,
        platform="linkedin",
        content="To cancel",
        status="scheduled",
        celery_task_id="task-123",
        scheduled_at=datetime.now(timezone.utc) + timedelta(hours=2),
    )
    published_post = Post(
        user_id=user.id,
        platform="linkedin",
        content="Already published",
        status="published",
    )
    db_session.add_all([scheduled_post, published_post])
    db_session.commit()
    db_session.refresh(scheduled_post)
    db_session.refresh(published_post)

    get_res = client.get(f"/posts/{scheduled_post.id}", headers=auth_headers)
    assert get_res.status_code == 200
    assert get_res.json()["content"] == "To cancel"

    not_found = client.get("/posts/999999", headers=auth_headers)
    assert not_found.status_code == 404

    cancel_res = client.delete(f"/posts/{scheduled_post.id}", headers=auth_headers)
    assert cancel_res.status_code == 200
    assert cancel_res.json() == {"status": "cancelled"}
    mock_celery["revoke"].assert_called_once_with("task-123", terminate=False)

    bad_cancel = client.delete(f"/posts/{published_post.id}", headers=auth_headers)
    assert bad_cancel.status_code == 400
