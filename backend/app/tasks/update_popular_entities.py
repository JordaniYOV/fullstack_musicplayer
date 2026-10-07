"""Refresh durable album and creator rankings from confirmed user actions."""

from datetime import date, datetime, timedelta, timezone

from sqlmodel import Session

from app.celery_app import celery_app
from app.core.db import sync_engine
from app.core.services.aggregation import AlbumAggregationService, CreatorAggregationService
from app.core.services.aggregation.base import AggregationValidationError
from app.logging_config import get_logger
from app.models.activity_charts import ChartPeriod

logger = get_logger("celery_tasks.activity_charts")


def _refresh_charts(periods: list[tuple[ChartPeriod, date]], as_of: datetime) -> dict:
    results = {"albums": {}, "creators": {}}
    with Session(sync_engine) as session:
        for service_type in (AlbumAggregationService, CreatorAggregationService):
            service = service_type(session)
            for period, target_date in periods:
                count = service.aggregate(period, target_date, as_of=as_of)
                results[service.chart_kind][period.value] = {
                    "target_date": target_date.isoformat(), "entities_processed": count,
                    "status": "skipped_stale" if service.last_skipped else "refreshed",
                }
    return {"status": "success", "charts": results}


@celery_app.task(name="refresh_current_activity_charts_task", bind=True, max_retries=3,
                 default_retry_delay=60, queue="aggregation")
def refresh_current_activity_charts_task(self):
    try:
        now = datetime.now(timezone.utc)
        return _refresh_charts([(period, now.date()) for period in ChartPeriod], now)
    except AggregationValidationError:
        raise
    except Exception as exc:
        logger.exception("Current album/creator chart refresh failed")
        raise self.retry(exc=exc)


@celery_app.task(name="finalize_completed_activity_charts_task", bind=True, max_retries=3,
                 default_retry_delay=60, queue="aggregation")
def finalize_completed_activity_charts_task(self):
    try:
        now = datetime.now(timezone.utc)
        today = now.date()
        periods = [(ChartPeriod.DAILY, today - timedelta(days=1))]
        if today.weekday() == 0:
            periods.append((ChartPeriod.WEEKLY, today - timedelta(days=1)))
        if today.day == 1:
            periods.append((ChartPeriod.MONTHLY, today - timedelta(days=1)))
        return _refresh_charts(periods, now)
    except AggregationValidationError:
        raise
    except Exception as exc:
        logger.exception("Completed album/creator chart refresh failed")
        raise self.retry(exc=exc)


@celery_app.task(name="aggregate_activity_charts_task", bind=True, max_retries=3,
                 default_retry_delay=60, queue="aggregation")
def aggregate_activity_charts_task(self, period: str, target_date_str: str):
    """Explicit recomputation of a historical period after late commits."""
    # Invalid task arguments are permanent errors, not a reason to retry.
    period_type = ChartPeriod(period)
    target_date = date.fromisoformat(target_date_str)
    try:
        return _refresh_charts([(period_type, target_date)], datetime.now(timezone.utc))
    except AggregationValidationError:
        raise
    except Exception as exc:
        logger.exception("Historical album/creator chart refresh failed")
        raise self.retry(exc=exc)
