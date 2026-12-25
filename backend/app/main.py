import logging
import re
import time
import urllib.parse
import uuid

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import settings
from app.logging_config import bind_log_context, configure_logging, request_id_var, reset_log_context
from app.metrics import (
    HTTP_REQUESTS_TOTAL,
    HTTP_REQUEST_DURATION_SECONDS,
    get_route_template,
    metrics_router,
)
from app.routers import auth, health, post, social

configure_logging()
logger = logging.getLogger(__name__)

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")

app = FastAPI(title="Social Media Publisher Demo")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Total-Count", "X-Request-ID"],
)


def _resolve_request_id(raw: str | None) -> str:
    if raw:
        cleaned = raw.strip()
        if _REQUEST_ID_RE.match(cleaned):
            return cleaned
    return uuid.uuid4().hex


@app.middleware("http")
async def csrf_origin_check_middleware(request: Request, call_next):
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        has_auth_cookie = bool(
            request.cookies.get("access_token") or request.cookies.get("refresh_token")
        )
        has_bearer = request.headers.get("Authorization", "").startswith("Bearer ")
        if has_auth_cookie and not has_bearer:
            origin = request.headers.get("Origin")
            referer = request.headers.get("Referer")
            source = origin
            if not source and referer:
                parsed = urllib.parse.urlparse(referer)
                if parsed.scheme and parsed.netloc:
                    source = f"{parsed.scheme}://{parsed.netloc}"
            if source and source not in settings.cors_origins_list:
                return JSONResponse(
                    status_code=403,
                    content={"detail": "CSRF origin check failed"},
                )
    return await call_next(request)


@app.middleware("http")
async def request_tracing_and_metrics_middleware(request: Request, call_next):
    req_id = _resolve_request_id(request.headers.get("X-Request-ID"))
    tokens = bind_log_context(request_id=req_id)
    start = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        response.headers["X-Request-ID"] = req_id
        return response
    finally:
        elapsed_seconds = time.perf_counter() - start
        duration_ms = round(elapsed_seconds * 1000, 2)
        route_template = get_route_template(request)

        HTTP_REQUESTS_TOTAL.labels(
            method=request.method,
            path=route_template,
            status_code=str(status_code),
        ).inc()
        HTTP_REQUEST_DURATION_SECONDS.labels(
            method=request.method,
            path=route_template,
        ).observe(elapsed_seconds)

        logger.info(
            "HTTP %s %s -> %s (%.2fms)",
            request.method,
            request.url.path,
            status_code,
            duration_ms,
            extra={
                "event": "http_request",
                "method": request.method,
                "path": request.url.path,
                "status_code": status_code,
                "duration_ms": duration_ms,
            },
        )
        reset_log_context(tokens)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    req_id = request_id_var.get() or _resolve_request_id(request.headers.get("X-Request-ID"))
    logger.exception(
        "Unhandled server error on %s %s",
        request.method,
        request.url.path,
        extra={"event": "unhandled_exception", "method": request.method, "path": request.url.path},
    )
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error", "request_id": req_id},
        headers={"X-Request-ID": req_id},
    )


app.include_router(health.router)
app.include_router(auth.router)
app.include_router(post.router)
app.include_router(social.router)

if settings.METRICS_ENABLED:
    app.include_router(metrics_router)
