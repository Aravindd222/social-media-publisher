from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from unittest.mock import MagicMock

import pytest
import requests

from app.services.publish_service import (
    REQUEST_TIMEOUT,
    AmbiguousPublishError,
    PermanentPublishError,
    RetryablePublishError,
    post_to_linkedin,
    publish_media,
)


def _mock_response(status_code: int, json_body=None, headers=None, text: str = ""):
    res = MagicMock(spec=requests.Response)
    res.status_code = status_code
    res.headers = headers or {}
    res.text = text
    res.content = b"{}" if json_body is not None else b""
    res.json.return_value = json_body if json_body is not None else {}
    return res


def test_publish_requests_pass_explicit_timeout_and_extract_external_ids(monkeypatch):
    li_res = _mock_response(
        201,
        json_body={"id": "json-id"},
        headers={"x-restli-id": "urn:li:share:12345"},
    )
    req_mock = MagicMock(return_value=li_res)
    monkeypatch.setattr("app.services.publish_service.requests.request", req_mock)

    li_id = post_to_linkedin("tok", "user-1", "hello")
    assert li_id == "urn:li:share:12345"
    assert req_mock.call_args.kwargs["timeout"] == REQUEST_TIMEOUT

    ig_res = _mock_response(200, json_body={"id": "ig-media-99"})
    req_mock2 = MagicMock(return_value=ig_res)
    monkeypatch.setattr("app.services.publish_service.requests.request", req_mock2)

    ig_id = publish_media("tok", "ig-1", "cont-1")
    assert ig_id == "ig-media-99"
    assert req_mock2.call_args.kwargs["timeout"] == REQUEST_TIMEOUT


@pytest.mark.parametrize("status_code", [400, 401, 403])
def test_4xx_classified_as_permanent_publish_error(monkeypatch, status_code):
    res = _mock_response(status_code, text="bad client")
    monkeypatch.setattr("app.services.publish_service.requests.request", MagicMock(return_value=res))

    with pytest.raises(PermanentPublishError):
        post_to_linkedin("tok", "user-1", "hello")


def test_429_numeric_and_http_date_retry_after(monkeypatch):
    res_num = _mock_response(429, headers={"Retry-After": "45"}, text="slow down")
    monkeypatch.setattr("app.services.publish_service.requests.request", MagicMock(return_value=res_num))

    with pytest.raises(RetryablePublishError) as exc_num:
        post_to_linkedin("tok", "user-1", "hello")
    assert exc_num.value.retry_after_seconds == 45

    future_dt = datetime.now(timezone.utc) + timedelta(seconds=30)
    res_date = _mock_response(429, headers={"Retry-After": format_datetime(future_dt)}, text="slow down")
    monkeypatch.setattr("app.services.publish_service.requests.request", MagicMock(return_value=res_date))

    with pytest.raises(RetryablePublishError) as exc_date:
        post_to_linkedin("tok", "user-1", "hello")
    assert exc_date.value.retry_after_seconds is not None
    assert 1 <= exc_date.value.retry_after_seconds <= 35


@pytest.mark.parametrize("status_code", [500, 502, 503])
def test_5xx_and_connect_timeout_classified_as_retryable(monkeypatch, status_code):
    res = _mock_response(status_code, text="upstream down")
    monkeypatch.setattr("app.services.publish_service.requests.request", MagicMock(return_value=res))
    with pytest.raises(RetryablePublishError):
        post_to_linkedin("tok", "user-1", "hello")

    monkeypatch.setattr(
        "app.services.publish_service.requests.request",
        MagicMock(side_effect=requests.ConnectTimeout("connect timed out")),
    )
    with pytest.raises(RetryablePublishError):
        post_to_linkedin("tok", "user-1", "hello")


def test_read_timeout_on_publish_post_raises_ambiguous_error(monkeypatch):
    monkeypatch.setattr(
        "app.services.publish_service.requests.request",
        MagicMock(side_effect=requests.ReadTimeout("read timed out")),
    )
    with pytest.raises(AmbiguousPublishError):
        post_to_linkedin("tok", "user-1", "hello")

    with pytest.raises(AmbiguousPublishError):
        publish_media("tok", "ig-1", "cont-1")
