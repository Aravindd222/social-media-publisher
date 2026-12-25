import logging
import os

from celery import Celery
from celery.signals import setup_logging, worker_process_shutdown, worker_ready
from prometheus_client import CollectorRegistry, REGISTRY, multiprocess, start_http_server

from app.config import settings
from app.logging_config import configure_logging

logger = logging.getLogger(__name__)
_metrics_server_started = False


@setup_logging.connect
def _configure_celery_logging(**kwargs):
    configure_logging()


@worker_ready.connect
def _start_worker_metrics_server(**kwargs):
    global _metrics_server_started
    if _metrics_server_started or not settings.METRICS_ENABLED or settings.WORKER_METRICS_PORT <= 0:
        return
    try:
        if os.environ.get("PROMETHEUS_MULTIPROC_DIR"):
            registry = CollectorRegistry()
            multiprocess.MultiProcessCollector(registry)
        else:
            registry = REGISTRY
        start_http_server(settings.WORKER_METRICS_PORT, addr="0.0.0.0", registry=registry)
        _metrics_server_started = True
        logger.info(
            "Worker Prometheus metrics server listening on 0.0.0.0:%s",
            settings.WORKER_METRICS_PORT,
        )
    except Exception:
        logger.exception("Failed to start worker Prometheus metrics server")


@worker_process_shutdown.connect
def _cleanup_worker_metrics(pid=None, **kwargs):
    if os.environ.get("PROMETHEUS_MULTIPROC_DIR") and pid is not None:
        multiprocess.mark_process_dead(pid)


celery_app = Celery(
    "social_publisher",
    broker=settings.REDIS_BROKER_URL,
    backend=settings.REDIS_BROKER_URL,
    include=[
        "app.tasks.instagram",
        "app.tasks.linkedin",
        "app.tasks.dispatcher",
    ],
)

celery_app.autodiscover_tasks(["app.tasks"])

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    result_expires=3600,
    beat_schedule={
        "dispatch-due-posts": {
            "task": "app.tasks.dispatcher.dispatch_due_posts",
            "schedule": float(settings.DISPATCH_POLL_INTERVAL_SECONDS),
        },
    },
)
