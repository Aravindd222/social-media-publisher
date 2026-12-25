from contextvars import ContextVar, Token
from datetime import datetime, timezone
import json
import logging
from typing import Any

from app.config import settings

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
task_id_var: ContextVar[str | None] = ContextVar("task_id", default=None)
post_id_var: ContextVar[int | None] = ContextVar("post_id", default=None)
user_id_var: ContextVar[int | None] = ContextVar("user_id", default=None)
platform_var: ContextVar[str | None] = ContextVar("platform", default=None)

_CONTEXT_VARS: dict[str, ContextVar[Any]] = {
    "request_id": request_id_var,
    "task_id": task_id_var,
    "post_id": post_id_var,
    "user_id": user_id_var,
    "platform": platform_var,
}

SENSITIVE_KEYS = {
    "authorization",
    "access_token",
    "refresh_token",
    "password",
    "secret_key",
    "code",
    "state",
    "token_encryption_key",
}

_STANDARD_RECORD_ATTRS = frozenset(
    {
        "name",
        "msg",
        "args",
        "levelname",
        "levelno",
        "pathname",
        "filename",
        "module",
        "exc_info",
        "exc_text",
        "stack_info",
        "lineno",
        "funcName",
        "created",
        "msecs",
        "relativeCreated",
        "thread",
        "threadName",
        "processName",
        "process",
        "message",
        "asctime",
    }
)


def bind_log_context(**kwargs: Any) -> dict[str, Token]:
    tokens: dict[str, Token] = {}
    for key, value in kwargs.items():
        if key in _CONTEXT_VARS:
            tokens[key] = _CONTEXT_VARS[key].set(value)
    return tokens


def reset_log_context(tokens: dict[str, Token]) -> None:
    for key, token in tokens.items():
        if key in _CONTEXT_VARS:
            _CONTEXT_VARS[key].reset(token)


def redact_value(key: str, value: Any) -> Any:
    if key.lower() in SENSITIVE_KEYS:
        return "[REDACTED]"
    if isinstance(value, dict):
        return {k: redact_value(str(k), v) for k, v in value.items()}
    return value


class JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", None) or request_id_var.get(),
            "task_id": getattr(record, "task_id", None) or task_id_var.get(),
            "post_id": getattr(record, "post_id", None) or post_id_var.get(),
            "user_id": getattr(record, "user_id", None) or user_id_var.get(),
            "platform": getattr(record, "platform", None) or platform_var.get(),
            "event": getattr(record, "event", None),
        }

        for key, value in record.__dict__.items():
            if key in _STANDARD_RECORD_ATTRS or key in payload or key.startswith("_"):
                continue
            payload[key] = redact_value(key, value)

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, default=str)


def configure_logging() -> None:
    level = getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO)
    root = logging.getLogger()
    root.setLevel(level)

    handler = logging.StreamHandler()
    if settings.LOG_FORMAT.lower() == "json":
        handler.setFormatter(JsonLogFormatter())
    else:
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
        )

    root.handlers.clear()
    root.addHandler(handler)
