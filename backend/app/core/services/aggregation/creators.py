from app.models.activity import UserActivityType
from app.models.activity_charts import CreatorChart
from app.models.creator import CreatorProfile
from .activity import ActivityAggregationService


class CreatorAggregationService(ActivityAggregationService):
    chart_kind = "creators"
    entity_model = CreatorProfile
    chart_model = CreatorChart
    entity_field = "creator_id"
    positive_event = UserActivityType.CREATOR_FOLLOWED
    negative_event = UserActivityType.CREATOR_UNFOLLOWED
