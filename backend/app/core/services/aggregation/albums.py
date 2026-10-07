from app.models.activity import UserActivityType
from app.models.activity_charts import AlbumChart
from app.models.albums import Album
from .activity import ActivityAggregationService


class AlbumAggregationService(ActivityAggregationService):
    chart_kind = "albums"
    entity_model = Album
    chart_model = AlbumChart
    entity_field = "album_id"
    positive_event = UserActivityType.ALBUM_SAVED
    negative_event = UserActivityType.ALBUM_UNSAVED
