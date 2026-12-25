from celery import Celery
from celery.signals import setup_logging

from app.config import settings
from app.logging_config import configure_logging


@setup_logging.connect
def _configure_celery_logging(**kwargs):
    configure_logging()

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
