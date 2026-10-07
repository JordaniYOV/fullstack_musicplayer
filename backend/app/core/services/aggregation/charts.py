from datetime import date, datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, func, select

from app.models.activity_charts import ChartPeriod
from app.models.tracks import PlayEvent, DailyTop, WeeklyTop, MonthlyTop, Track
from .base import AggregationBase, AggregationExecutionError, AggregationValidationError, AggregationWindow


PLAY_EVENT_RETENTION_DAYS = 64


class AggregationService(AggregationBase):
    chart_kind = "tracks"

    @staticmethod
    def resolve_week(target_week: str | None = None, *, completed: bool = False, today: date | None = None) -> str:
        if target_week is not None:
            return target_week
        today = today or AggregationBase.utc_now().date()
        monday = today - timedelta(days=today.weekday())
        if completed:
            monday -= timedelta(days=7)
        # Preserve the repository's Monday-based %W keys, rather than ISO %V.
        return monday.strftime("%Y-W%W")

    @staticmethod
    def resolve_month(target_month: str | None = None, *, completed: bool = False, today: date | None = None) -> str:
        if target_month is not None:
            return target_month
        today = today or AggregationBase.utc_now().date()
        if completed:
            today = today.replace(day=1) - timedelta(days=1)
        return today.strftime("%Y-%m")

    def aggregate_weekly(self, target_week: str | None = None, *, as_of: datetime | None = None) -> int:
        instant = self.utc_now(as_of)
        key = self.resolve_week(target_week, today=instant.date())
        try:
            target = datetime.strptime(f"{key}-1", "%Y-W%W-%w").date()
        except ValueError as exc:
            raise AggregationValidationError(f"Invalid week: {key}") from exc
        if self.resolve_week(today=target) != key:
            raise AggregationValidationError(f"Week must use its Monday's canonical %Y-W%W key: {key}")
        return self.aggregate(ChartPeriod.WEEKLY, target, as_of=instant)

    def aggregate_monthly(self, target_month: str | None = None, *, as_of: datetime | None = None) -> int:
        instant = self.utc_now(as_of)
        key = self.resolve_month(target_month, today=instant.date())
        try:
            target = datetime.strptime(key, "%Y-%m").date()
        except ValueError as exc:
            raise AggregationValidationError(f"Invalid month: {key}") from exc
        if target.strftime("%Y-%m") != key:
            raise AggregationValidationError(f"Month must use YYYY-MM: {key}")
        return self.aggregate(ChartPeriod.MONTHLY, target, as_of=instant)

    def _aggregate_period(self, window: AggregationWindow) -> int:
        play_count = func.count()
        rows = self.session.execute(
            select(PlayEvent.track_id, play_count.label("play_count"),
                   func.count(func.distinct(PlayEvent.user_id)).label("unique_listeners"),
                   func.avg(PlayEvent.duration_listened).label("avg_duration"))
            .join(Track, Track.id == PlayEvent.track_id)
            .where(PlayEvent.played_at >= window.start, PlayEvent.played_at < window.end)
            .group_by(PlayEvent.track_id)
            .order_by(play_count.desc(), PlayEvent.track_id.asc())
            .limit(100)
        ).all()

        if window.period == ChartPeriod.DAILY:
            self.session.execute(delete(DailyTop).where(DailyTop.chart_date == window.period_start))
            previous = self.session.execute(select(DailyTop).where(
                DailyTop.chart_date == window.period_start - timedelta(days=1),
            )).scalars().all()
            previous_ranks = {row.track_id: row.rank_position for row in previous}
            for rank, row in enumerate(rows, 1):
                self.session.add(DailyTop(
                    chart_date=window.period_start, track_id=row.track_id,
                    play_count=row.play_count, unique_listeners=row.unique_listeners,
                    avg_listen_duration=float(row.avg_duration or 0), rank_position=rank,
                    trend=self.calculate_trend(row.track_id, rank, previous_ranks) or 0,
                ))
        else:
            model = WeeklyTop if window.period == ChartPeriod.WEEKLY else MonthlyTop
            key_field = model.year_week if window.period == ChartPeriod.WEEKLY else model.year_month
            key = (self.resolve_week(today=window.period_start) if window.period == ChartPeriod.WEEKLY
                   else self.resolve_month(today=window.period_start))
            self.session.execute(delete(model).where(key_field == key))
            # Existing response fields use midnight of the last calendar day.
            dates = ({"year_week": key, "week_start": window.start,
                      "week_end": window.calendar_end - timedelta(days=1)}
                     if window.period == ChartPeriod.WEEKLY else
                     {"year_month": key, "month_start": window.start,
                      "month_end": window.calendar_end - timedelta(days=1)})
            for rank, row in enumerate(rows, 1):
                self.session.add(model(**dates, track_id=row.track_id, play_count=row.play_count,
                                       unique_listeners=row.unique_listeners, rank_position=rank))
        return len(rows)

    def cleanup_old_events(self, days: int = PLAY_EVENT_RETENTION_DAYS) -> int:
        if days <= 0:
            raise AggregationValidationError("Retention days must be positive")
        cutoff = self.utc_now() - timedelta(days=days)
        try:
            result = self.session.execute(delete(PlayEvent).where(PlayEvent.played_at < cutoff))
            self.session.commit()
            self.logger.info("events_cleaned", deleted=result.rowcount, days=days)
            return result.rowcount
        except Exception as exc:
            self.session.rollback()
            self.logger.exception("events_cleanup_failed", days=days)
            raise AggregationExecutionError(f"Play event cleanup failed: {exc}") from exc

    @staticmethod
    def calculate_trend(track_id: UUID, current_rank: int, previous_ranks: dict[UUID, int]) -> int | None:
        if track_id not in previous_ranks:
            return None
        previous = previous_ranks[track_id]
        return 1 if current_rank < previous else -1 if current_rank > previous else 0
