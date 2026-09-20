from typing import Optional
from datetime import date, timedelta, datetime, timezone

from sqlmodel import Session
from sqlalchemy import delete, select, func, and_, desc
from sqlalchemy.exc import SQLAlchemyError

from app.logging_config import get_logger
from app.models.tracks import PlayEvent, DailyTop, WeeklyTop, MonthlyTop

logger = get_logger(
    "app.core.services.aggregation",
    service="AggregationService",
    engine="psycopg3",
)


class AggregationService:
    def __init__(self, session: Session): 
        self.session = session

    def aggregate_daily(self, target_date: date | None  = None):
        """
        Daily top aggregation
        """

        if target_date is None: 
            target_date = date.today() - timedelta(days=1)

        logger.info(
            "daily_aggregation_started",
            extra={"target_date": target_date.isoformat()},
        )

        start_dt = datetime.combine(target_date, datetime.min.time())   
        end_dt = start_dt + timedelta(days=1)

        try:
            stats_query = (
                select(
                    PlayEvent.track_id, 
                    func.count().label('play_count'), 
                    func.count(func.distinct(PlayEvent.user_id)).label('unique_listeners'),
                    func.avg(PlayEvent.duration_listened).label('avg_duration')
                )   
                .where(
                        and_(
                            PlayEvent.played_at >= start_dt, 
                            PlayEvent.played_at < end_dt
                    ))
                .group_by(PlayEvent.track_id)
                .order_by(desc('play_count'))
                .limit(100)
                
            )     

            result = self.session.exec(stats_query)
            rows = result.all()

            self.session.execute(
                delete(DailyTop).where(DailyTop.chart_date == target_date)
            )

            yesterday = target_date - timedelta(days=1)
            yesterday_query = select(DailyTop).where(DailyTop.chart_date == yesterday)
            yesterday_result = self.session.exec(yesterday_query)
            yesterday_ranks = { 
                row.track_id: row.rank_position
                for row in yesterday_result.all()
            }

            for rank, row in enumerate(rows, 1): 
                trend = self.calculate_trend(row.track_id, rank, yesterday_ranks)

                daily_top = DailyTop(
                    chart_date=target_date, 
                    track_id=row.track_id, 
                    play_count=row.play_count,
                    unique_listeners=row.unique_listeners, 
                    avg_listen_duration=float(row.avg_duration or 0), 
                    rank_position=rank, 
                    trend=trend
                )

                self.session.add(daily_top)

            self.session.commit()
            logger.info(
                "daily_aggregated",
                extra={
                    "target_date": target_date.isoformat(),
                    "track_count": len(rows),
                },
            )
            return len(rows)
        except SQLAlchemyError as e:
            self.session.rollback()
            logger.error(
                "daily_aggregation_failed",
                extra={
                    "target_date": target_date.isoformat(),
                    "error_type": type(e).__name__,
                    "error_message": str(e),
                },
                exc_info=True,
            )
            raise
        
    def aggregate_weekly(self, target_week: date | None = None): 
        """
       Create weekly top
        """
        if target_week is None:
            today = date.today()
            target_week = today.strftime("%Y-W%W")

            if today.weekday() != 6:
                target_week = (today - timedelta(days=7)).strftime("%Y-W%W")

        logger.info(
            "weekly_aggregation_started",
            extra={"target_week": target_week},
        )

        try:
            year, week = map(int, target_week.split('-W'))
            week_start = datetime.strptime(f'{year}-W{week}-1', '%Y-W%W-%W').date()
            week_end = week_start + timedelta(days=6)

            stats_query = (
                select(
                    DailyTop.track_id, 
                    func.sum(DailyTop.play_count).label('total_plays'), 
                    func.sum(DailyTop.unique_listeners).label('total_listeners')
                )
                    .where(
                        and_(
                            DailyTop.chart_date >= week_start, 
                            DailyTop.chart_date <= week_end
                        )
                    )
                    .group_by(DailyTop.track_id)
                    .order_by(desc('total_plays'))
                    .limit(100)
            )

            result = self.session.exec(stats_query)
            rows = result.all()

            self.session.execute(delete(WeeklyTop).where(WeeklyTop.year_week == target_week))

            for rank, row in enumerate(rows, 1):
                weekly_top = WeeklyTop(
                    year_week=target_week, 
                    week_start=week_start,
                    week_end=week_end, 
                    track_id=row.track_id, 
                    play_count=row.total_plays, 
                    unique_listeners=row.total_listeners, 
                    rank_position=rank
                )

                self.session.add(weekly_top)

            self.session.commit()
            logger.info(
                "weekly_aggregated",
                extra={
                    "target_week": target_week,
                    "track_count": len(rows),
                },
            )
            return len(rows)
        except SQLAlchemyError as e:
            self.session.rollback()
            logger.error(
                "weekly_aggregation_failed",
                extra={
                    "target_week": target_week,
                    "error_type": type(e).__name__,
                    "error_message": str(e),
                },
                exc_info=True,
            )
            raise

    def aggregate_monthly(self, target_month: date | None = None):
        """
        Create monthly top 
        """

        if target_month is None:
            target_month = date.today().strftime('%Y-%m')

        logger.info(
            "monthly_aggregation_started",
            extra={"target_month": target_month},
        )

        try:
            year, month = map(int,target_month.split('-'))
            month_start = date(year, month, 1)
            
            if month == 12: 
                month_end = date(year + 1, month, 1) - timedelta(days=1)
            else: 
                month_end = date(year, month + 1, 1) - timedelta(days=1)

            stats_query = (
                select( 
                    DailyTop.track_id, 
                    func.sum(DailyTop.play_count).label('total_plays'),
                    func.sum(DailyTop.unique_listeners).label('total_listeners')
                )
                    .where(
                        and_(
                            DailyTop.chart_date >= month_start, 
                            DailyTop.chart_date <= month_end
                        )
                    )
                    .group_by(DailyTop.track_id)
                    .order_by(desc('total_plays'))
                    .limit(100)
            )

            result = self.session.exec(stats_query)
            rows = result.all()

            self.session.execute(
                delete(MonthlyTop).where(MonthlyTop.year_month == target_month)
            )

            for rank, row in enumerate(rows, 1): 
                monthly_top = MonthlyTop(
                    year_month=target_month, 
                    month_start=month_start, 
                    month_end=month_end, 
                    track_id=row.track_id, 
                    play_count=row.total_plays, 
                    unique_listeners=row.total_listeners, 
                    rank_position=rank
                )

                self.session.add(monthly_top)
            
            self.session.commit()
            logger.info(
                "monthly_aggregated",
                extra={
                    "target_month": target_month,
                    "track_count": len(rows),
                },
            )
            return len(rows)
        except SQLAlchemyError as e:
            self.session.rollback()
            logger.error(
                "monthly_aggregation_failed",
                extra={
                    "target_month": target_month,
                    "error_type": type(e).__name__,
                    "error_message": str(e),
                },
                exc_info=True,
            )
            raise

    def cleanup_old_events(self, days: int = 30): 
        """
        Cleanup old playevents
        """

        # Play events are stored as naive UTC. Match the ingestion replay
        # window so a local timezone cannot remove idempotency keys early.
        cutoff_date = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)

        logger.info(
            "events_cleanup_started",
            extra={"cutoff_date": cutoff_date.isoformat(), "days": days},
        )

        try:
            result = self.session.execute(
                delete(PlayEvent).where(PlayEvent.played_at < cutoff_date)
            )
            self.session.commit()
            logger.info(
                "events_cleaned",
                extra={"deleted": result.rowcount, "days": days},
            )
            return result.rowcount
        except SQLAlchemyError as e:
            self.session.rollback()
            logger.error(
                "events_cleanup_failed",
                extra={
                    "days": days,
                    "error_type": type(e).__name__,
                    "error_message": str(e),
                },
                exc_info=True,
            )
            raise

    def calculate_trend(self,
                              track_id: int, 
                              current_rank: int,
                              previous_ranks: dict) -> int: 
        """
        Calculate trend: 1 (up), -1 (down), 0(same), None (new)    
        """

        if track_id not in previous_ranks: 
            return None
        
        prev_rank = previous_ranks[track_id]
        if current_rank < prev_rank: 
            return 1
        elif current_rank > prev_rank: 
            return -1
        else:
            return 0
