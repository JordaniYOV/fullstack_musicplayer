"""Period rankings of net album saves and creator follows."""

from datetime import date, datetime
from enum import Enum
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, Index, UniqueConstraint
from sqlmodel import Field, SQLModel


class ChartPeriod(str, Enum):
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"


class ActivityChartBase(SQLModel):
    id: UUID = Field(default_factory=uuid4, primary_key=True)
    period_type: str = Field(max_length=7)
    period_start: date
    positive_count: int
    negative_count: int
    net_growth: int
    rank_position: int
    calculated_at: datetime = Field(sa_type=DateTime(timezone=True), nullable=False)


def chart_constraints(kind: str, entity_column: str) -> tuple:
    return (
        CheckConstraint("period_type IN ('daily', 'weekly', 'monthly')", name=f"ck_{kind}_chart_period"),
        CheckConstraint("positive_count >= 0 AND negative_count >= 0 AND "
                        "net_growth = positive_count - negative_count AND net_growth > 0",
                        name=f"ck_{kind}_chart_counts"),
        CheckConstraint("rank_position BETWEEN 1 AND 100", name=f"ck_{kind}_chart_rank"),
        UniqueConstraint("period_type", "period_start", entity_column, name=f"uq_{kind}_chart_entity"),
        UniqueConstraint("period_type", "period_start", "rank_position", name=f"uq_{kind}_chart_rank"),
        Index(f"idx_{kind}_chart_period_rank", "period_type", "period_start", "rank_position"),
    )


class AlbumChart(ActivityChartBase, table=True):
    album_id: UUID = Field(foreign_key="album.id", ondelete="CASCADE")
    __table_args__ = chart_constraints("album", "album_id")


class CreatorChart(ActivityChartBase, table=True):
    creator_id: UUID = Field(foreign_key="creatorprofile.id", ondelete="CASCADE")
    __table_args__ = chart_constraints("creator", "creator_id")


class ActivityChartSnapshot(SQLModel, table=True):
    """Remember the cutoff even for an empty top, to reject stale writers."""

    chart_kind: str = Field(primary_key=True, max_length=8)
    period_type: str = Field(primary_key=True, max_length=7)
    period_start: date = Field(primary_key=True)
    calculated_at: datetime = Field(sa_type=DateTime(timezone=True), nullable=False)
    __table_args__ = (
        CheckConstraint("chart_kind IN ('albums', 'creators', 'tracks')", name="ck_activity_snapshot_kind"),
        CheckConstraint("period_type IN ('daily', 'weekly', 'monthly')", name="ck_activity_snapshot_period"),
    )
