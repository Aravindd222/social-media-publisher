import json
import logging
from pathlib import Path

from fastapi.testclient import TestClient

from app.logging_config import JsonLogFormatter, bind_log_context, reset_log_context
from app.main import app


def test_request_id_generation_and_passthrough(client):
    r1 = client.get("/health/live")
    assert r1.status_code == 200
    assert "X-Request-ID" in r1.headers
    assert len(r1.headers["X-Request-ID"]) > 0

    r2 = client.get("/health/live", headers={"X-Request-ID": "custom-req-123"})
    assert r2.status_code == 200
    assert r2.headers["X-Request-ID"] == "custom-req-123"


def test_health_live_and_ready_endpoints(client, monkeypatch):
    live = client.get("/health/live")
    assert live.status_code == 200
    assert live.json() == {"status": "ok"}

    ready = client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json() == {
        "status": "ok",
        "checks": {"database": "ok", "redis": "ok"},
    }

    class BrokenRedis:
        def ping(self):
            raise RuntimeError("secret-redis-url://internal:6379")

    monkeypatch.setattr("app.routers.health.get_redis_client", lambda: BrokenRedis())
    degraded = client.get("/health/ready")
    assert degraded.status_code == 503
    assert degraded.json() == {
        "status": "degraded",
        "checks": {"database": "ok", "redis": "error"},
    }
    assert "secret-redis-url" not in degraded.text


def test_unhandled_exception_handler_returns_generic_500_with_request_id():
    @app.get("/_test_boom")
    def _boom():
        raise RuntimeError("sensitive internal db details")

    try:
        with TestClient(app, raise_server_exceptions=False) as no_raise_client:
            res = no_raise_client.get("/_test_boom", headers={"X-Request-ID": "err-req-42"})
        assert res.status_code == 500
        assert res.headers["X-Request-ID"] == "err-req-42"
        assert res.json() == {"detail": "Internal server error", "request_id": "err-req-42"}
        assert "sensitive internal db details" not in res.text
    finally:
        app.router.routes = [r for r in app.router.routes if getattr(r, "path", None) != "/_test_boom"]


def test_json_log_formatter_includes_context_exception_and_redacts_secrets():
    formatter = JsonLogFormatter()
    tokens = bind_log_context(request_id="req-99", post_id=7, platform="linkedin")
    try:
        try:
            raise ValueError("bad value")
        except ValueError:
            import sys

            record = logging.LogRecord(
                name="app.test",
                level=logging.ERROR,
                pathname=__file__,
                lineno=1,
                msg="something failed",
                args=(),
                exc_info=sys.exc_info(),
            )
            record.access_token = "super-secret-token"
            record.event = "test_event"
            rendered = formatter.format(record)
    finally:
        reset_log_context(tokens)

    parsed = json.loads(rendered)
    assert parsed["request_id"] == "req-99"
    assert parsed["post_id"] == 7
    assert parsed["platform"] == "linkedin"
    assert parsed["event"] == "test_event"
    assert parsed["access_token"] == "[REDACTED]"
    assert "ValueError: bad value" in parsed["exception"]


def test_metrics_endpoint_exposes_normalized_prometheus_output(client):
    client.get("/posts/999999")
    res = client.get("/metrics")
    assert res.status_code == 200
    assert "text/plain" in res.headers["content-type"]
    body = res.text
    assert "http_requests_total" in body
    assert "stale_publishing_posts" in body
    assert "posts_by_status" in body
    assert "/posts/999999" not in body


def test_posts_by_status_gauge_resets_to_zero_when_rows_leave_state(client, db_session):
    from app.models.post import Post
    from app.models.user import User

    user = User(email="gauge@example.com", password_hash="hash")
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    post = Post(user_id=user.id, platform="linkedin", content="g", status="scheduled")
    db_session.add(post)
    db_session.commit()

    m1 = client.get("/metrics").text
    assert 'posts_by_status{status="scheduled"} 1.0' in m1

    post.status = "published"
    db_session.commit()

    m2 = client.get("/metrics").text
    assert 'posts_by_status{status="scheduled"} 0.0' in m2
    assert 'posts_by_status{status="published"} 1.0' in m2


def test_no_stray_print_calls_in_app_package():
    app_root = Path(__file__).resolve().parents[1] / "app"
    offenders = []
    for py_file in app_root.rglob("*.py"):
        if "scripts" in py_file.parts:
            continue
        text = py_file.read_text(encoding="utf-8")
        if "print(" in text:
            offenders.append(str(py_file))
    assert offenders == []
