"""Ranked entity metadata returned by chart endpoints."""

from datetime import date, datetime, timezone

from pydantic import BaseModel, Field, field_validator

from app.models.activity_charts import ChartPeriod
from app.schemas.search import AlbumSearchResult, CreatorSearchResult


class GrowthChartFields(BaseModel):
    rank_position: int = Field(ge=1, le=100)
    positive_count: int = Field(ge=0)
    negative_count: int = Field(ge=0)
    net_growth: int = Field(gt=0)
    period_type: ChartPeriod
    period_start: date
    calculated_at: datetime

    @field_validator("calculated_at")
    @classmethod
    def utc_calculation_time(cls, value: datetime) -> datetime:
        # SQLite reads UTC DateTime values without their offsets.
        if value.utcoffset() is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


class AlbumChartEntry(AlbumSearchResult, GrowthChartFields):
    pass


class CreatorChartEntry(CreatorSearchResult, GrowthChartFields):
    pass
