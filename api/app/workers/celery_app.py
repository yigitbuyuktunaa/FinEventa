"""Celery application instance for FinEventa background workers.

Import this module to get the shared celery_app instance.
Workers are declared in separate task modules listed in 'include'.

Usage (starting a worker):
    celery -A app.workers.celery_app worker -l info
"""

from celery import Celery
from celery.schedules import crontab

from app.config import get_settings

_settings = get_settings()

celery_app = Celery(
    "fineventa",
    broker=_settings.REDIS_URL,
    backend=_settings.REDIS_URL,
    include=[
        "app.workers.ai_worker",
        "app.workers.sec_edgar_worker",
        "app.workers.tcmb_evds_worker",
        "app.workers.reaction_worker",
    ],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    beat_schedule={
        "enqueue-pending-enrichments-every-minute": {
            "task": "enqueue_pending_enrichments",
            "schedule": 60.0,
            "kwargs": {"limit": 50},
        },
        "rescue-orphan-processing-every-five-minutes": {
            "task": "rescue_orphan_processing",
            "schedule": 300.0,
            "kwargs": {"timeout_minutes": 10, "limit": 200},
        },
        "refresh-sec-companies-weekly": {
            "task": "app.workers.sec_edgar_worker.refresh_sec_companies",
            "schedule": crontab(day_of_week="sunday", hour=4, minute=0),
        },
        "poll-tcmb-evds-hourly": {
            "task": "app.workers.tcmb_evds_worker.poll_tcmb_evds",
            # Hourly. TCMB data is mostly daily (USD/TRY) or slower; the UPSERT
            # overwrites unchanged values harmlessly and catches USD/TRY revisions
            # the same day instead of waiting for the next morning.
            "schedule": crontab(minute=0),
        },
        "poll-sec-filings-every-minute": {
            "task": "app.workers.sec_edgar_worker.poll_sec_filings",
            # Every minute. The SEC current 8-K atom feed is a single request, so
            # 1 req/min stays far inside SEC's 10 req/s fair-access policy. Minute
            # granularity keeps the event-driven feed fresh during US market hours.
            "schedule": crontab(),
        },
        "compute-pending-reactions": {
            "task": "app.workers.reaction_worker.compute_pending_reactions",
            # Hourly at :15 -- offset from the top-of-hour TCMB job to spread
            # yfinance network load and avoid concurrent heavy-IO tasks.
            "schedule": crontab(minute=15),
        },
    },
    # Acknowledge the task only after it finishes (not on receipt).
    # Combined with task_reject_on_worker_lost this guarantees at-least-once
    # delivery: if the worker dies mid-task the message goes back to the queue.
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    # AI tasks can spend 10s+ in provider calls; avoid hoarding queued jobs.
    worker_prefetch_multiplier=1,
)
