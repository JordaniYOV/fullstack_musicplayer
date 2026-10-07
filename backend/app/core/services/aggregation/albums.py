from sqlalchemy import case, delete, func, select

from app.models.activity import UserActivityEvent, UserActivityType
from app.models.activity_charts import AlbumChart
from app.models.albums import Album
from .base import AggregationBase, AggregationWindow


class AlbumAggregationService(AggregationBase):
    chart_kind = "albums"

    def _aggregate_period(self, window: AggregationWindow) -> int:
        saved = func.sum(case((UserActivityEvent.event_type == UserActivityType.ALBUM_SAVED, 1), else_=0))
        unsaved = func.sum(case((UserActivityEvent.event_type == UserActivityType.ALBUM_UNSAVED, 1), else_=0))
        net = saved - unsaved
        rows = self.session.execute(
            select(UserActivityEvent.entity_id, saved.label("positive_count"),
                   unsaved.label("negative_count"), net.label("net_growth"))
            .join(Album, Album.id == UserActivityEvent.entity_id)
            .where(UserActivityEvent.event_type.in_([UserActivityType.ALBUM_SAVED, UserActivityType.ALBUM_UNSAVED]),
                   UserActivityEvent.occurred_at >= window.start, UserActivityEvent.occurred_at < window.end)
            .group_by(UserActivityEvent.entity_id)
            .having(net > 0)
            .order_by(net.desc(), UserActivityEvent.entity_id.asc())
            .limit(100)
        ).all()
        self.session.execute(delete(AlbumChart).where(
            AlbumChart.period_type == window.period.value, AlbumChart.period_start == window.period_start,
        ))
        for rank, row in enumerate(rows, 1):
            self.session.add(AlbumChart(
                album_id=row.entity_id, period_type=window.period.value, period_start=window.period_start,
                positive_count=row.positive_count, negative_count=row.negative_count,
                net_growth=row.net_growth, rank_position=rank, calculated_at=window.as_of,
            ))
        return len(rows)
