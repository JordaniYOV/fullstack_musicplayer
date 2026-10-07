
from datetime import date, datetime, timedelta, timezone
from typing import Optional
from sqlmodel import Session

from app.celery_app import celery_app
from app.core.services.aggregation import AggregationService
from app.core.services.aggregation.base import AggregationValidationError
from app.core.services.aggregation.charts import PLAY_EVENT_RETENTION_DAYS
from app.core.services.charts import ChartServiceSync
from app.core.redis.redis import get_sync_redis
from app.core.redis.cache_chart import ChartCacheServiceSync
from app.core.db import sync_engine
from app.logging_config import get_logger
# @celery_app.task()
# def update_list_task(period: str, limit: int): 

    # async def update_list(): 

    #     async with AsyncSession(async_engine) as session: 
            
    #         redis = await redis_client.get_client()
    #         track_manager = TrackRedisManager(redis)

    #         if period == 'day': 
    #             statement = select(Track).order_by(asc(Track.daily_plays)).limit(limit)
    #         elif period == 'week':
    #             statement = select(Track).order_by(asc(Track.weekly_plays)).limit(limit)
    #         elif period == 'month': 
    #             statement = select(Track).order_by(asc(Track.monthly_plays)).limit(limit)

    #         track_obj = await session.execute(statement)
    #         tracks = track_obj.scalars().all()
            
    #         for track in tracks:
    #             track_dict = await asyncio.to_thread(track.model_dump)
                
    #             statement = select(Album).where(Album.id == track.album_id)
    #             album_obj = await session.execute(statement)
    #             album = album_obj.scalar_one_or_none()
    #             album_dict = await asyncio.to_thread(album.model_dump)
                
    #             await track_manager.add_track(track_dict, album_dict)
            
    # asyncio.run(update_list())

logger = get_logger("celery_tasks")


def _refresh_charts(periods: list[tuple[str, date | str]], as_of: datetime) -> dict:
    results = {}
    with Session(sync_engine) as session:
        aggregation = AggregationService(session)
        charts = ChartServiceSync(session)
        cache = ChartCacheServiceSync(get_sync_redis())
        for kind, period in periods:
            if kind == "daily":
                count = aggregation.aggregate_daily(period, as_of=as_of)
            else:
                count = getattr(aggregation, f"aggregate_{kind}")(period, as_of=as_of)
            chart = getattr(charts, f"get_{kind}")(period)
            cached = getattr(cache, f"save_{kind}_chart")(
                period, chart["entries"], chart["total_plays"],
            )
            if not cached:
                raise RuntimeError(f"Failed to cache {kind} chart for {period}")
            results[kind] = {
                "period": period.isoformat() if isinstance(period, date) else period,
                "tracks_processed": count,
                "status": "skipped_stale" if aggregation.last_skipped else "refreshed",
                "cached": True,
            }
    return {"status": "success", "charts": results}


@celery_app.task(name="refresh_current_charts_task", bind=True, max_retries=3,
                 default_retry_delay=60, queue="aggregation")
def refresh_current_charts_task(self):
    """Refresh today's daily chart before the current weekly and monthly charts."""
    try:
        now = datetime.now(timezone.utc)
        today = now.date()
        periods = [
            ("daily", today),
            ("weekly", AggregationService.resolve_week(today=today)),
            ("monthly", AggregationService.resolve_month(today=today)),
        ]
        return _refresh_charts(periods, now)
    except AggregationValidationError:
        raise
    except Exception as exc:
        logger.exception("Current chart refresh failed")
        raise self.retry(exc=exc)


@celery_app.task(name="finalize_completed_charts_task", bind=True, max_retries=3,
                 default_retry_delay=60, queue="aggregation")
def finalize_completed_charts_task(self):
    """Archive yesterday, plus the completed week/month at UTC boundaries."""
    try:
        now = datetime.now(timezone.utc)
        today = now.date()
        periods = [("daily", today - timedelta(days=1))]
        if today.weekday() == 0:
            periods.append(("weekly", AggregationService.resolve_week(completed=True, today=today)))
        if today.day == 1:
            periods.append(("monthly", AggregationService.resolve_month(completed=True, today=today)))
        return _refresh_charts(periods, now)
    except AggregationValidationError:
        raise
    except Exception as exc:
        logger.exception("Completed chart aggregation failed")
        raise self.retry(exc=exc)


@celery_app.task(
        name="aggregate_daily_task",
        bind=True,
        max_retries=3, 
        default_retry_delay=60, 
        retry_backoff=True, 
        retry_backoff_max=600, 
        retry_jitter=True, 
        queue='aggregation',)
def aggregate_daily_task(self, 
                         target_date_str: Optional[str] = None): 
    """
    Aggregation of daily chart
    target_date_str: format '2024-03-09'
    None = today in UTC
    """

    try: 
        today = datetime.now(timezone.utc).date()
        if target_date_str: 
            target_date = date.fromisoformat(target_date_str)
        else: 
            target_date = today

        logger.info(f"Starting daily aggregation for {target_date or 'yesterday'}")

        with Session(sync_engine) as session: 

            agg_service = AggregationService(session)
            tracks_count = agg_service.aggregate_daily(target_date)
            
            actual_date = target_date
            
            logger.info(f"daily aggregation completed: {tracks_count} tracks")

            chart_service = ChartServiceSync(session)
            pop_tracks = chart_service.get_daily(actual_date)

            redis = get_sync_redis()
            cache_service = ChartCacheServiceSync(redis)
            cached = cache_service.save_daily_chart(actual_date, pop_tracks["entries"], pop_tracks["total_plays"])

            if not cached:
                raise RuntimeError(f"Failed to cache daily chart for {actual_date}")

            if cached: 
                return {
                    "status": "success", 
                    "date": actual_date.isoformat(), 
                    "tracks_processed": tracks_count, 
                    "task_id": self.request.id,
                    "cached": cached
                }

    except AggregationValidationError:
        raise
    except Exception as exc: 
        logger.exception("Daily aggregation failed")
        raise self.retry(exc=exc)

@celery_app.task(name="aggregate_weekly_task", bind=True, max_retries=3, default_retry_delay=300, queue="aggregation")
def aggregate_weekly_task(self, target_week_str: Optional[str] = None): 
    """
    Aggregate weekly chart; None selects the current week in UTC.
    """

    try: 

        target_week = AggregationService.resolve_week(target_week_str)

        logger.info(f"Starting Aggregation weekly aggregation for {target_week or 'last_week'}")

        with Session(sync_engine) as session:
            agg_service = AggregationService(session)
            count = agg_service.aggregate_weekly(target_week)

            chart_service = ChartServiceSync(session)
            pop_tracks = chart_service.get_weekly(target_week)

            redis = get_sync_redis()
            cache_service = ChartCacheServiceSync(redis)
            cached = cache_service.save_weekly_chart(target_week, pop_tracks["entries"], pop_tracks["total_plays"])

            if not cached:
                raise RuntimeError(f"Failed to cache weekly chart for {target_week}")

            if cached:
                return {
                    "status": "success", 
                    "week": target_week, 
                    "tracks_processed": count,
                    "cached": cached
                }
        
    except AggregationValidationError:
        raise
    except Exception as exc: 
        logger.exception("Weekly aggregation failed")
        raise self.retry(exc=exc)
    
@celery_app.task(
    name="aggregate_monthly_task",
    bind=True, 
    max_retries=3, 
    default_retry_delay=300, 
    queue='aggregation'
)
def aggregate_monthly_task(self, target_month_str: Optional[str] = None): 
    """
    Aggregate monthly chart; None selects the current month in UTC.
    """

    try:
        target_month = AggregationService.resolve_month(target_month_str)

        logger.info(f"Starting monthly aggregation for {target_month or 'last_month'}")

        with Session(sync_engine) as session: 
            agg_service = AggregationService(session)
            count = agg_service.aggregate_monthly(target_month)

            chart_service = ChartServiceSync(session)
            pop_tracks = chart_service.get_monthly(target_month)

            redis = get_sync_redis()
            cache_service = ChartCacheServiceSync(redis)
            cached = cache_service.save_monthly_chart(target_month, pop_tracks["entries"], pop_tracks["total_plays"])

            if not cached:
                raise RuntimeError(f"Failed to cache monthly chart for {target_month}")

            if cached:
                return {
                    "status": "success", 
                    "month": target_month, 
                    "track_processed": count,
                    "cached": cached
                }
        
    except AggregationValidationError:
        raise
    except Exception as exc: 
        logger.exception("Monthly aggregation failed")
        raise self.retry(exc=exc)
    
@celery_app.task(name="clean_up_task", queue="default")
def clean_up_task(days: int = PLAY_EVENT_RETENTION_DAYS):
    with Session(sync_engine) as session: 
        agg_service = AggregationService(session)
        cleaned = agg_service.cleanup_old_events(days)
        return {"cleaned": cleaned, "days": days}
