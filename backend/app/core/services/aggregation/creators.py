from sqlalchemy import case, delete, func, select

from app.models.activity import UserActivityEvent, UserActivityType
from app.models.activity_charts import CreatorChart
from app.models.creator import CreatorProfile
from .base import AggregationBase, AggregationWindow


class CreatorAggregationService(AggregationBase):
    chart_kind = "creators"

    def _aggregate_period(self, window: AggregationWindow) -> int:
        followed = func.sum(case((UserActivityEvent.event_type == UserActivityType.CREATOR_FOLLOWED, 1), else_=0))
        unfollowed = func.sum(case((UserActivityEvent.event_type == UserActivityType.CREATOR_UNFOLLOWED, 1), else_=0))
        net = followed - unfollowed
        rows = self.session.execute(
            select(UserActivityEvent.entity_id, followed.label("positive_count"),
                   unfollowed.label("negative_count"), net.label("net_growth"))
            .join(CreatorProfile, CreatorProfile.id == UserActivityEvent.entity_id)
            .where(UserActivityEvent.event_type.in_([
                UserActivityType.CREATOR_FOLLOWED, UserActivityType.CREATOR_UNFOLLOWED,
            ]), UserActivityEvent.occurred_at >= window.start, UserActivityEvent.occurred_at < window.end)
            .group_by(UserActivityEvent.entity_id)
            .having(net > 0)
            .order_by(net.desc(), UserActivityEvent.entity_id.asc())
            .limit(100)
        ).all()
        self.session.execute(delete(CreatorChart).where(
            CreatorChart.period_type == window.period.value, CreatorChart.period_start == window.period_start,
        ))
        for rank, row in enumerate(rows, 1):
            self.session.add(CreatorChart(
                creator_id=row.entity_id, period_type=window.period.value, period_start=window.period_start,
                positive_count=row.positive_count, negative_count=row.negative_count,
                net_growth=row.net_growth, rank_position=rank, calculated_at=window.as_of,
            ))
        return len(rows)
