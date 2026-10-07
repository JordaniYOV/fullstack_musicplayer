"""UTC calendar boundaries shared by album and creator rankings."""

from datetime import date, datetime, timedelta, timezone

from app.models.activity_charts import ChartPeriod


def utc_now(as_of: datetime | None = None) -> datetime:
    instant = as_of or datetime.now(timezone.utc)
    if instant.utcoffset() is None:
        raise ValueError("as_of must include timezone information")
    return instant.astimezone(timezone.utc)


def period_window(period: ChartPeriod | str, target_date: date, as_of: datetime) -> tuple[date, datetime, datetime]:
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
    start_dt = datetime.combine(start, datetime.min.time(), tzinfo=timezone.utc)
    end_dt = datetime.combine(end, datetime.min.time(), tzinfo=timezone.utc)
    if start_dt > as_of:
        raise ValueError("Cannot aggregate a future period")
    return start, start_dt, min(end_dt, as_of)
