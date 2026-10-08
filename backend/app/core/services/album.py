from datetime import date
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.albums import Album, AlbumsCover
from app.models.activity_charts import AlbumChart, ChartPeriod
from app.models.tracks import Track
from app.core.errors import NotFoundError
from app.core.services.utils.cursor_pagination import cursor_paginate
from app.core.services.aggregation.base import AggregationBase, AggregationValidationError
from app.schemas.charts import AlbumChartEntry

class AlbumService:
    def __init__(self, session: AsyncSession):
        self.session = session
    
    async def get_album_cover(self, album_id):
        """
        Recieve album cover by album_id
        """
        album_obj = await self.session.execute(
            select(Album)
            .where(Album.id == album_id)
        )

        album = album_obj.scalar_one_or_none()

        cover_id = album.cover_id

        cover_obj = await self.session.execute(
            select(AlbumsCover)
            .where(AlbumsCover.id == cover_id)
        )

        cover = cover_obj.scalar_one_or_none()

        return cover
    
    async def get_chart(
        self, limit: int = 20, *, period: ChartPeriod = ChartPeriod.DAILY,
        chart_date: date | None = None,
    ) -> list[AlbumChartEntry]:
        rows = await self._chart_rows(limit=limit, period=period, chart_date=chart_date)
        return [AlbumChartEntry(
            **album.model_dump(), **chart.model_dump(exclude={"id", "album_id"}),
        ) for chart, album in rows]

    async def _chart_rows(self, *, limit: int, period: ChartPeriod, chart_date: date | None):
        if not 1 <= limit <= 100:
            raise AggregationValidationError("limit must be between 1 and 100")
        now = AggregationBase.utc_now()
        window = AggregationBase.period_window(period, chart_date or now.date(), now)
        result = await self.session.execute(
            select(AlbumChart, Album)
            .join(AlbumChart, AlbumChart.album_id == Album.id)
            .where(AlbumChart.period_type == window.period.value,
                   AlbumChart.period_start == window.period_start)
            .order_by(AlbumChart.rank_position.asc())
            .limit(limit)
        )
        return result.all()
    
    async def get_new_releases(
            self, limit: int
    ):
        result = await self.session.execute(
        select(Album)
        .order_by(Album.year_release.desc())
        .limit(limit)
        )
        albums = result.scalars().all()

        return albums
    
    async def get_album_metadata(
            self,
            album_id: UUID
    ):
        result = await self.session.execute(
            select(Album)
            .where(Album.id == album_id)
            .options(selectinload(Album.tracks))
        )
        album = result.scalar_one_or_none()
        if album is None:
            raise NotFoundError(resource="Album", identifier=album_id)
    
        return album 
    
    async def get_album_tracks(
            self,
            album_id: UUID,
            limit: int,
            cursor: str | None = None
    ):
        album_result = await self.session.execute(
            select(Album).where(Album.id == album_id)
        )
        if album_result.scalar_one_or_none() is None:
            raise NotFoundError(resource="Album", identifier=album_id)
        
        stmt = select(Track).where(Track.album_id == album_id)

        page = await cursor_paginate(
            session=self.session,
            stmt=stmt,
            order_by=[(Track.created_at, "asc")],
            limit=limit,
            cursor=cursor,
        )

        return {
            "items": [{"track": item, "added_at": item.created_at} for item in page["items"]],
            "next_cursor": page["next_cursor"],
            "has_more": page["has_more"]
        }
