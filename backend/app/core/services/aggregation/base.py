"""Transaction lifecycle shared by all chart aggregators."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from hashlib import blake2b

from sqlalchemy import text
from sqlmodel import Session

from app.logging_config import get_logger
from app.models.activity_charts import ActivityChartSnapshot, ChartPeriod


class AggregationError(RuntimeError):
    """Common aggregation failure."""


class AggregationValidationError(AggregationError, ValueError):
    """Invalid period or cutoff; retrying the same arguments cannot fix it."""


class AggregationExecutionError(AggregationError):
    """The transaction failed; the original exception is retained as its cause."""


@dataclass(frozen=True)
class AggregationWindow:
    period: ChartPeriod
    period_start: date
    start: datetime
    end: datetime
    calendar_end: datetime
    as_of: datetime


class AggregationBase(ABC):
    chart_kind: str

    def __init__(self, session: Session):
        self.session = session
        self.last_skipped = False
        self.logger = get_logger(
            type(self).__module__, service=type(self).__name__, chart_kind=self.chart_kind,
        )

    @staticmethod
    def utc_now(as_of: datetime | None = None) -> datetime:
        instant = as_of or datetime.now(timezone.utc)
        if instant.utcoffset() is None:
            raise AggregationValidationError("as_of must include timezone information")
        return instant.astimezone(timezone.utc)

    @classmethod
    def period_window(cls, period: ChartPeriod | str, target_date: date,
                      as_of: datetime) -> AggregationWindow:
        instant = cls.utc_now(as_of)
        try:
            period = ChartPeriod(period)
            if period == ChartPeriod.DAILY:
                start = target_date
                end = start + timedelta(days=1)
            elif period == ChartPeriod.WEEKLY:
                start = target_date - timedelta(days=target_date.weekday())
                end = start + timedelta(days=7)
            else:
                start = target_date.replace(day=1)
                end = date(start.year + 1, 1, 1) if start.month == 12 else date(start.year, start.month + 1, 1)
            start_dt = datetime.combine(start, time.min, tzinfo=timezone.utc)
            end_dt = datetime.combine(end, time.min, tzinfo=timezone.utc)
        except (ValueError, OverflowError) as exc:
            raise AggregationValidationError(f"Invalid aggregation period: {exc}") from exc
        if start_dt > instant:
            raise AggregationValidationError("Cannot aggregate a future period")
        return AggregationWindow(period, start, start_dt, min(end_dt, instant), end_dt, instant)

    def aggregate_daily(self, target_date: date | None = None, *, as_of: datetime | None = None) -> int:
        return self.aggregate(ChartPeriod.DAILY, target_date, as_of=as_of)

    def aggregate_weekly(self, target_date: date | None = None, *, as_of: datetime | None = None) -> int:
        return self.aggregate(ChartPeriod.WEEKLY, target_date, as_of=as_of)

    def aggregate_monthly(self, target_date: date | None = None, *, as_of: datetime | None = None) -> int:
        return self.aggregate(ChartPeriod.MONTHLY, target_date, as_of=as_of)

    def _lock_period(self, window: AggregationWindow) -> None:
        if self.session.get_bind().dialect.name == "postgresql":
            lock_key = int.from_bytes(blake2b(
                f"activity_chart:{self.chart_kind}:{window.period.value}:{window.period_start}".encode(),
                digest_size=8,
            ).digest(), "big", signed=True)
            self.session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock_key})

    @staticmethod
    def _snapshot_is_newer(snapshot: ActivityChartSnapshot, window: AggregationWindow) -> bool:
        stored_at = snapshot.calculated_at
        if stored_at.utcoffset() is None:
            stored_at = stored_at.replace(tzinfo=timezone.utc)
        return stored_at > window.as_of

    def aggregate(self, period: ChartPeriod | str, target_date: date | None = None,
                  *, as_of: datetime | None = None) -> int:
        self.last_skipped = False
        instant = self.utc_now(as_of)
        window = self.period_window(period, target_date or instant.date(), instant)
        log = self.logger.bind(period=window.period.value, period_start=window.period_start.isoformat(),
                               as_of=window.as_of.isoformat())
        key = (self.chart_kind, window.period.value, window.period_start)
        try:
            log.info("aggregation_started")
            self._lock_period(window)
            snapshot = self.session.get(ActivityChartSnapshot, key, populate_existing=True)
            if snapshot is not None and self._snapshot_is_newer(snapshot, window):
                self.last_skipped = True
                self.session.commit()
                log.info("aggregation_skipped_stale")
                return 0

            count = self._aggregate_period(window)
            if snapshot is None:
                self.session.add(ActivityChartSnapshot(
                    chart_kind=self.chart_kind, period_type=window.period.value,
                    period_start=window.period_start, calculated_at=window.as_of,
                ))
            else:
                snapshot.calculated_at = window.as_of
            self.session.commit()
            log.info("aggregation_completed", entities_processed=count)
            return count
        except Exception as exc:
            self.session.rollback()
            log.exception("aggregation_failed")
            if isinstance(exc, AggregationError):
                raise
            raise AggregationExecutionError(f"{self.chart_kind} aggregation failed: {exc}") from exc

    @abstractmethod
    def _aggregate_period(self, window: AggregationWindow) -> int:
        """Read source rows and replace the top within this transaction; never commit."""
