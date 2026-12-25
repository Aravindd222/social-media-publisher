from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock


def test_social_status_and_instagram_connect_disconnect(client, auth_headers):
    status_res = client.get("/social/status", headers=auth_headers)
    assert status_res.status_code == 200
    assert status_res.json() == {
        "linkedin_connected": False,
        "instagram_connected": False,
    }

    conn_res = client.post(
        "/social/connect/instagram",
        headers=auth_headers,
        json={"access_token": "ig-token", "ig_user_id": "17841400000000"},
    )
    assert conn_res.status_code == 200
    assert conn_res.json() == {"status": "instagram connected"}

    status_after = client.get("/social/status", headers=auth_headers)
    assert status_after.json()["instagram_connected"] is True

    del_res = client.delete("/social/account/instagram", headers=auth_headers)
    assert del_res.status_code == 200
    assert del_res.json() == {"status": "instagram disconnected"}


def test_linkedin_oauth_connect_and_callback(client, auth_headers, monkeypatch):
    token = auth_headers["Authorization"].split(" ")[1]

    connect_res = client.get(
        f"/social/connect/linkedin?token={token}",
        follow_redirects=False,
    )
    assert connect_res.status_code in (302, 307)
    assert "linkedin.com/oauth/v2/authorization" in connect_res.headers["location"]

    monkeypatch.setattr("app.routers.social.exchange_code_for_token", lambda code: "li-access-token")
    monkeypatch.setattr("app.routers.social.get_linkedin_profile_id", lambda tok: "li-user-123")

    cb_res = client.get(
        f"/social/callback/linkedin?code=auth-code&state={token}",
        follow_redirects=False,
    )
    assert cb_res.status_code == 303
    assert cb_res.headers["location"] == "http://localhost:5173/settings"

    status_res = client.get("/social/status", headers=auth_headers)
    assert status_res.json()["linkedin_connected"] is True


def test_linkedin_publish_schedule_and_reschedule(client, auth_headers, monkeypatch, mock_celery):
    monkeypatch.setattr("app.routers.social.exchange_code_for_token", lambda code: "li-access-token")
    monkeypatch.setattr("app.routers.social.get_linkedin_profile_id", lambda tok: "li-user-123")
    token = auth_headers["Authorization"].split(" ")[1]
    client.get(f"/social/callback/linkedin?code=ok&state={token}", follow_redirects=False)

    publish_mock = MagicMock()
    monkeypatch.setattr("app.routers.social.publish_linkedin_with_image", publish_mock)

    pub_res = client.post(
        "/social/publish",
        headers=auth_headers,
        data={"content": "Hello LinkedIn!"},
    )
    assert pub_res.status_code == 200
    assert pub_res.json() == {"status": "published"}
    publish_mock.assert_called_once_with("li-access-token", "li-user-123", "Hello LinkedIn!", None)

    eta = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    sched_res = client.post(
        "/social/schedule/linkedin",
        headers=auth_headers,
        data={"content": "Scheduled LinkedIn", "scheduled_at": eta},
    )
    assert sched_res.status_code == 200
    assert sched_res.json() == {"status": "scheduled"}
    mock_celery["linkedin_apply_async"].assert_called_once()

    scheduled_posts = client.get("/posts/me?status=scheduled", headers=auth_headers).json()
    assert len(scheduled_posts) == 1
    post_id = scheduled_posts[0]["id"]

    new_eta = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    edit_res = client.put(
        f"/social/{post_id}",
        headers=auth_headers,
        data={"content": "Updated LinkedIn", "scheduled_at": new_eta},
    )
    assert edit_res.status_code == 200
    assert edit_res.json()["status"] == "rescheduled"
    mock_celery["revoke"].assert_called_once_with("mock-celery-task-id")


def test_instagram_publish_and_schedule(client, auth_headers, monkeypatch, mock_celery):
    client.post(
        "/social/connect/instagram",
        headers=auth_headers,
        json={"access_token": "ig-token", "ig_user_id": "ig-123"},
    )

    monkeypatch.setattr(
        "app.routers.social.save_image_and_get_url",
        lambda file: "https://res.cloudinary.com/test/image/upload/sample.jpg",
    )
    monkeypatch.setattr("app.routers.social.create_media_container", lambda **kwargs: "container-1")
    monkeypatch.setattr("app.routers.social.wait_for_container", lambda token, cid: None)
    monkeypatch.setattr("app.routers.social.publish_media", lambda **kwargs: {"id": "ig-post-1"})

    pub_res = client.post(
        "/social/publish/instagram",
        headers=auth_headers,
        data={"caption": "Hello IG!"},
        files={"image": ("photo.jpg", b"fake-image-bytes", "image/jpeg")},
    )
    assert pub_res.status_code == 200
    assert pub_res.json() == {"status": "published"}

    eta = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    sched_res = client.post(
        "/social/schedule/instagram",
        headers=auth_headers,
        data={"caption": "Scheduled IG", "scheduled_at": eta},
        files={"image": ("photo.jpg", b"fake-image-bytes", "image/jpeg")},
    )
    assert sched_res.status_code == 200
    assert sched_res.json()["status"] == "scheduled"
    mock_celery["instagram_apply_async"].assert_called_once()
