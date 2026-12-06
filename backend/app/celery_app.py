import os
from celery import Celery

celery_app = Celery(
    "document_intelligence",
    broker=os.getenv("REDIS_URL", "redis://redis:6379/0"),
    backend=os.getenv("REDIS_URL", "redis://redis:6379/0"),
)
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    task_track_started=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    task_time_limit=int(os.getenv("TASK_TIME_LIMIT", "3600")),
    task_soft_time_limit=int(os.getenv("TASK_SOFT_TIME_LIMIT", "3300")),
    broker_connection_retry_on_startup=True,
)
celery_app.autodiscover_tasks(["app"])
