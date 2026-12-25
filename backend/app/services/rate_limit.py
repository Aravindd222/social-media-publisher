import logging
import redis
from fastapi import HTTPException, Request, Response

from app.config import settings
from app.services.oauth_service import get_redis_client

logger = logging.getLogger(__name__)


def get_client_ip(request: Request) -> str:
    if settings.TRUST_PROXY_HEADERS:
        forwarded_for = request.headers.get("X-Forwarded-For")
        if forwarded_for:
            first_ip = forwarded_for.split(",")[0].strip()
            if first_ip:
                return first_ip
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _apply_rate_limit(key: str, limit: int, window_seconds: int, response: Response) -> None:
    if not settings.RATE_LIMIT_ENABLED:
        return

    try:
        client = get_redis_client()
        pipe = client.pipeline()
        pipe.incr(key)
        pipe.ttl(key)
        count, ttl = pipe.execute()

        if ttl is None or ttl < 0:
            client.expire(key, window_seconds)
            ttl = window_seconds
    except (redis.RedisError, OSError) as exc:
        logger.warning("Rate limiter Redis error (fail-open) for key=%s: %s", key, exc)
        return

    remaining = max(0, limit - int(count))
    headers = {
        "X-RateLimit-Limit": str(limit),
        "X-RateLimit-Remaining": str(remaining),
        "X-RateLimit-Reset": str(ttl),
    }
    for k, v in headers.items():
        response.headers[k] = v

    if int(count) > limit:
        headers["Retry-After"] = str(max(1, int(ttl)))
        raise HTTPException(
            status_code=429,
            detail="Too many requests. Please try again later.",
            headers=headers,
        )


def rate_limit_auth(request: Request, response: Response) -> None:
    ip = get_client_ip(request)
    key = f"rl:auth:{ip}:{request.url.path}"
    _apply_rate_limit(
        key=key,
        limit=settings.RATE_LIMIT_AUTH_LIMIT,
        window_seconds=settings.RATE_LIMIT_WINDOW_SECONDS,
        response=response,
    )


def enforce_publish_rate_limit(user_id: int, response: Response) -> None:
    key = f"rl:social:{user_id}"
    _apply_rate_limit(
        key=key,
        limit=settings.RATE_LIMIT_PUBLISH_LIMIT,
        window_seconds=settings.RATE_LIMIT_WINDOW_SECONDS,
        response=response,
    )
