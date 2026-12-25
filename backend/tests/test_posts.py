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
                platform="linkedin",
                content="Retrying post",
                status="retrying",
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
    assert summary["total"] == 4
    assert summary["scheduled"] == 2
    assert summary["published"] == 1
    assert summary["failed"] == 1
    assert len(summary["recent"]) == 4

    scheduled_res = client.get("/posts/me?status=scheduled", headers=auth_headers)
    assert scheduled_res.status_code == 200
    contents = {p["content"] for p in scheduled_res.json()}
    assert contents == {"Scheduled post", "Retrying post"}


def test_get_post_and_cancel_conflicts(client, auth_headers, db_session):
    user = db_session.query(User).filter(User.email == "testuser@example.com").first()
    scheduled_post = Post(
        user_id=user.id,
        platform="linkedin",
        content="To cancel",
        status="scheduled",
        scheduled_at=datetime.now(timezone.utc) + timedelta(hours=2),
    )
    publishing_post = Post(
        user_id=user.id,
        platform="linkedin",
        content="Currently publishing",
        status="publishing",
    )
    published_post = Post(
        user_id=user.id,
        platform="linkedin",
        content="Already published",
        status="published",
    )
    db_session.add_all([scheduled_post, publishing_post, published_post])
    db_session.commit()
    db_session.refresh(scheduled_post)
    db_session.refresh(publishing_post)
    db_session.refresh(published_post)

    get_res = client.get(f"/posts/{scheduled_post.id}", headers=auth_headers)
    assert get_res.status_code == 200
    assert get_res.json()["content"] == "To cancel"

    not_found = client.get("/posts/999999", headers=auth_headers)
    assert not_found.status_code == 404

    cancel_res = client.delete(f"/posts/{scheduled_post.id}", headers=auth_headers)
    assert cancel_res.status_code == 200
    assert cancel_res.json() == {"status": "cancelled"}

    publishing_cancel = client.delete(f"/posts/{publishing_post.id}", headers=auth_headers)
    assert publishing_cancel.status_code == 409

    published_cancel = client.delete(f"/posts/{published_post.id}", headers=auth_headers)
    assert published_cancel.status_code == 409


def test_posts_pagination_and_retry_resolve_endpoints(client, auth_headers, db_session, monkeypatch):
    from unittest.mock import MagicMock

    user = db_session.query(User).filter(User.email == "testuser@example.com").first()
    posts = [
        Post(user_id=user.id, platform="linkedin", content=f"p{i}", status="published")
        for i in range(5)
    ]
    failed_post = Post(
        user_id=user.id,
        platform="linkedin",
        content="Failed normal",
        status="failed",
        error_message="500 upstream",
    )
    ambiguous_post = Post(
        user_id=user.id,
        platform="linkedin",
        content="Failed ambiguous",
        status="failed",
        error_message="LinkedIn read timeout during publish; outcome unknown",
    )
    stale_publishing = Post(
        user_id=user.id,
        platform="linkedin",
        content="Stale publishing",
        status="publishing",
    )
    db_session.add_all([*posts, failed_post, ambiguous_post, stale_publishing])
    db_session.commit()
    for p in (failed_post, ambiguous_post, stale_publishing):
        db_session.refresh(p)

    # Pagination + X-Total-Count
    page1 = client.get("/posts/me?limit=2&offset=0", headers=auth_headers)
    assert page1.status_code == 200
    assert page1.headers["X-Total-Count"] == "8"
    assert len(page1.json()) == 2

    # Retry normal failed post
    li_delay = MagicMock()
    monkeypatch.setattr("app.routers.post.publish_linkedin_task.delay", li_delay)
    r_ok = client.post(f"/posts/{failed_post.id}/retry", headers=auth_headers)
    assert r_ok.status_code == 200
    assert r_ok.json() == {"id": failed_post.id, "status": "queued"}
    li_delay.assert_called_once_with(failed_post.id)

    # Retry queued post -> 409
    r_conflict = client.post(f"/posts/{failed_post.id}/retry", headers=auth_headers)
    assert r_conflict.status_code == 409

    # Retry ambiguous without confirmation -> 409; with confirmation -> 200
    r_ambig_block = client.post(f"/posts/{ambiguous_post.id}/retry", headers=auth_headers)
    assert r_ambig_block.status_code == 409
    r_ambig_ok = client.post(
        f"/posts/{ambiguous_post.id}/retry",
        headers=auth_headers,
        json={"confirm_not_published": True},
    )
    assert r_ambig_ok.status_code == 200

    # Resolve stale publishing post
    res_pub = client.post(
        f"/posts/{stale_publishing.id}/resolve",
        headers=auth_headers,
        json={"action": "mark_published", "external_post_id": "urn:li:share:manual"},
    )
    assert res_pub.status_code == 200
    assert res_pub.json() == {"id": stale_publishing.id, "status": "published"}
