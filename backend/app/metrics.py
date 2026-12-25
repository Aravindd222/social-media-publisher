from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models.post import Post

HTTP_REQUESTS_TOTAL = Counter(
    "http_requests_total",
    "Total HTTP requests",
    ["method", "path", "status_code"],
)

HTTP_REQUEST_DURATION_SECONDS = Histogram(
    "http_request_duration_seconds",
    "HTTP request duration in seconds",
    ["method", "path"],
)

# NOTE: Celery workers run in separate processes/containers from FastAPI, so
# in-memory PUBLISH_OUTCOMES_TOTAL increments inside workers are local to each
# worker process unless PROMETHEUS_MULTIPROC_DIR or a dedicated worker exporter
# is configured. Use posts_by_status (DB-backed below) for cross-process totals.
PUBLISH_OUTCOMES_TOTAL = Counter(
    "publish_outcomes_total",
    "Social publish job outcomes",
    ["platform", "outcome"],
)

STALE_PUBLISHING_POSTS = Gauge(
    "stale_publishing_posts",
    "Posts stuck in publishing state beyond STALE_PUBLISHING_MINUTES",
)

POSTS_BY_STATUS = Gauge(
    "posts_by_status",
    "Number of posts in the database by status",
    ["status"],
)

_KNOWN_POST_STATUSES = (
    "pending",
    "scheduled",
    "queued",
    "publishing",
    "retrying",
    "published",
    "failed",
    "cancelled",
)

metrics_router = APIRouter(tags=["Observability"])


def get_route_template(request: Request) -> str:
    route = request.scope.get("route")
    if route is not None and getattr(route, "path", None):
        return route.path
    return "unmatched"


def count_stale_publishing_posts(db: Session) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=settings.STALE_PUBLISHING_MINUTES)
    return (
        db.query(Post)
        .filter(Post.status == "publishing", Post.locked_at < cutoff)
        .count()
    )


def update_db_post_gauges(db: Session) -> None:
    STALE_PUBLISHING_POSTS.set(count_stale_publishing_posts(db))
    counts = dict(
        db.query(Post.status, func.count(Post.id)).group_by(Post.status).all()
    )
    for status_name in _KNOWN_POST_STATUSES:
        POSTS_BY_STATUS.labels(status=status_name).set(counts.get(status_name, 0))


# NOTE: In production, restrict /metrics to internal scraping / reverse-proxy allowlist.
@metrics_router.get("/metrics")
def prometheus_metrics(db: Session = Depends(get_db)):
    update_db_post_gauges(db)
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
