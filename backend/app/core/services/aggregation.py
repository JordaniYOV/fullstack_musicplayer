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

    def aggregate_daily(self, target_date: date | None = None, *, as_of: datetime | None = None):
        """
        Aggregate a UTC day. For the current day, as_of is the exclusive cutoff.
        """

        now = as_of or datetime.now(timezone.utc)
        if now.utcoffset() is None:
            raise ValueError("as_of must include timezone information")
        now = now.astimezone(timezone.utc)
        if target_date is None:
            target_date = now.date()

        logger.info(
            "daily_aggregation_started",
            extra={"target_date": target_date.isoformat()},
        )

        start_dt = datetime.combine(target_date, datetime.min.time(), tzinfo=timezone.utc)
        end_dt = start_dt + timedelta(days=1)
        if target_date == now.date():
            end_dt = now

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
                for row in yesterday_result.scalars().all()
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
                    trend=trend if trend is not None else 0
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
        
    @staticmethod
    def resolve_week(target_week: str | None = None, *, completed: bool = False, today: date | None = None) -> str:
        if target_week is not None:
            return target_week
        today = today or datetime.now(timezone.utc).date()
        monday = today - timedelta(days=today.weekday())
        if completed:
            monday -= timedelta(days=7)
        return monday.strftime("%Y-W%W")

    @staticmethod
    def resolve_month(target_month: str | None = None, *, completed: bool = False, today: date | None = None) -> str:
        if target_month is not None:
            return target_month
        today = today or datetime.now(timezone.utc).date()
        if completed:
            today = today.replace(day=1) - timedelta(days=1)
        return today.strftime("%Y-%m")

    def aggregate_weekly(self, target_week: str | None = None):
        """
        Create weekly top. None selects the current week in UTC.
        """
        target_week = self.resolve_week(target_week)

        logger.info(
            "weekly_aggregation_started",
            extra={"target_week": target_week},
        )

        try:
            year, week = map(int, target_week.split('-W'))
            # %W is the repository's Monday-based week number; %w is weekday.
            week_start = datetime.strptime(f'{year}-W{week}-1', '%Y-W%W-%w').date()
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
                    week_start=datetime.combine(week_start, datetime.min.time(), tzinfo=timezone.utc),
                    week_end=datetime.combine(week_end, datetime.min.time(), tzinfo=timezone.utc),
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

    def aggregate_monthly(self, target_month: str | None = None):
        """
        Create monthly top. None selects the current month in UTC.
        """

        target_month = self.resolve_month(target_month)

        logger.info(
            "monthly_aggregation_started",
            extra={"target_month": target_month},
        )

        try:
            year, month = map(int,target_month.split('-'))
            month_start = date(year, month, 1)
            
            if month == 12: 
                month_end = date(year + 1, 1, 1) - timedelta(days=1)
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
                    month_start=datetime.combine(month_start, datetime.min.time(), tzinfo=timezone.utc),
                    month_end=datetime.combine(month_end, datetime.min.time(), tzinfo=timezone.utc),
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

        # Keep the cutoff timezone-aware for the PlayEvent timestamp column.
        cutoff_date = datetime.now(timezone.utc) - timedelta(days=days)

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
