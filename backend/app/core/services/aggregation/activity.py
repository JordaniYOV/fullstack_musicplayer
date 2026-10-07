"""Shared transactional aggregation of confirmed library actions."""

from datetime import date, datetime, timezone
from hashlib import blake2b

from sqlalchemy import case, delete, func, select, text
from sqlmodel import Session

from app.logging_config import get_logger
from app.models.activity import UserActivityEvent
from app.models.activity_charts import ActivityChartSnapshot, ChartPeriod
from .periods import period_window, utc_now


logger = get_logger("app.core.services.aggregation.activity")


class ActivityAggregationService:
    # The two subclasses supply only their entity table, output table and actions.
    chart_kind = None
    entity_model = None
    chart_model = None
    entity_field = None
    positive_event = None
    negative_event = None

    def __init__(self, session: Session):
        self.session = session
        self.last_skipped = False

    def aggregate_daily(self, target_date: date | None = None, *, as_of: datetime | None = None) -> int:
        return self.aggregate(ChartPeriod.DAILY, target_date, as_of=as_of)

    def aggregate_weekly(self, target_date: date | None = None, *, as_of: datetime | None = None) -> int:
        """target_date can be any date inside the requested Monday-based week."""
        return self.aggregate(ChartPeriod.WEEKLY, target_date, as_of=as_of)

    def aggregate_monthly(self, target_date: date | None = None, *, as_of: datetime | None = None) -> int:
        return self.aggregate(ChartPeriod.MONTHLY, target_date, as_of=as_of)

    def aggregate(self, period: ChartPeriod | str, target_date: date | None = None, *, as_of: datetime | None = None) -> int:
        self.last_skipped = False
        instant = utc_now(as_of)
        period = ChartPeriod(period)
        start, start_dt, end_dt = period_window(period, target_date or instant.date(), instant)
        key = (self.chart_kind, period.value, start)
        filters = (self.chart_model.period_type == period.value, self.chart_model.period_start == start)
        try:
            if self.session.get_bind().dialect.name == "postgresql":
                # Lock before querying statistics, not just before replacing rows.
                # A transaction lock is released on either commit or rollback.
                lock_key = int.from_bytes(blake2b(
                    f"activity_chart:{self.chart_kind}:{period.value}:{start}".encode(), digest_size=8,
                ).digest(), "big", signed=True)
                self.session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock_key})

            snapshot = self.session.get(ActivityChartSnapshot, key, populate_existing=True)
            if snapshot is not None:
                stored_at = snapshot.calculated_at
                # SQLite drops offsets when reading DateTime; persisted values are UTC.
                if stored_at.utcoffset() is None:
                    stored_at = stored_at.replace(tzinfo=timezone.utc)
                if stored_at > instant:
                    self.last_skipped = True
                    self.session.commit()
                    return 0

            positive = func.sum(case((UserActivityEvent.event_type == self.positive_event, 1), else_=0))
            negative = func.sum(case((UserActivityEvent.event_type == self.negative_event, 1), else_=0))
            net = positive - negative
            rows = self.session.execute(
                select(UserActivityEvent.entity_id, positive.label("positive_count"),
                       negative.label("negative_count"), net.label("net_growth"))
                .join(self.entity_model, self.entity_model.id == UserActivityEvent.entity_id)
                .where(UserActivityEvent.event_type.in_([self.positive_event, self.negative_event]),
                       UserActivityEvent.occurred_at >= start_dt, UserActivityEvent.occurred_at < end_dt)
                .group_by(UserActivityEvent.entity_id)
                .having(net > 0)
                .order_by(net.desc(), UserActivityEvent.entity_id.asc())
                .limit(100)
            ).all()
            self.session.execute(delete(self.chart_model).where(*filters))
            for rank, row in enumerate(rows, 1):
                self.session.add(self.chart_model(
                    **{self.entity_field: row.entity_id}, period_type=period.value, period_start=start,
                    positive_count=row.positive_count, negative_count=row.negative_count,
                    net_growth=row.net_growth, rank_position=rank, calculated_at=instant,
                ))
            if snapshot is None:
                snapshot = ActivityChartSnapshot(chart_kind=self.chart_kind, period_type=period.value,
                                                 period_start=start, calculated_at=instant)
                self.session.add(snapshot)
            else:
                snapshot.calculated_at = instant
            self.session.commit()
            logger.info("activity_chart_aggregated", chart_kind=self.chart_kind, period=period.value,
                        period_start=start.isoformat(), entities_processed=len(rows))
            return len(rows)
        except Exception:
            self.session.rollback()
            logger.exception("activity_chart_aggregation_failed", chart_kind=self.chart_kind,
                             period=period.value, period_start=start.isoformat())
            raise
