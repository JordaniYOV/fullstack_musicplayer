"""
Public chart and play-event routes.
 
Endpoints
---------
POST   /charts/play                  Record a play event (auth required)
GET    /charts/play/history          Authenticated user's listen history
GET    /charts/tracks                Track chart for a UTC day/week/month
GET    /charts/albums                Album growth chart
GET    /charts/creators              Creator growth chart
GET    /charts/trending              Fastest-rising tracks in the last N hours
"""

from datetime import date
from typing import Optional
from fastapi import APIRouter, HTTPException, Query, status

from app.api.deps import CurrentUser, PlayEventServiceDep, ChartServiceDep, AlbumServiceDep, CreatorServiceDep
from app.core.services.aggregation.base import AggregationValidationError
from app.core.services.user_activity import ActivityJournalUnavailableError
from app.core.services.play_event import (
    PlayEventNotFoundError,
    PlayEventUnavailableError,
    PlayEventValidationUnavailableError,
)
from app.schemas.play import PlayBatchRequest, PlayBatchResponse, PlayEventPublic, PlayRequest, PlayResponse
from app.models.tracks import ChartResponse, TrendingTrack
from app.models.activity_charts import ChartPeriod
from app.schemas.charts import AlbumChartEntry, CreatorChartEntry
from app.schemas.search import AlbumSearchResult

router = APIRouter(prefix="/charts", tags=["charts"])

@router.get("/tracks", response_model=ChartResponse, summary="Track chart")
async def get_track_chart(
    service: ChartServiceDep,
    period: ChartPeriod = Query(default=ChartPeriod.DAILY),
    chart_date: date | None = Query(default=None, description="Any date in the requested UTC period; defaults to today"),
    limit: int = Query(default=100, ge=1, le=100),
):
    try:
        return await service.get_chart(period=period, chart_date=chart_date, limit=limit)
    except AggregationValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/albums", response_model=list[AlbumChartEntry], summary="Albums ranked by net saves")
async def get_album_chart(
    service: AlbumServiceDep,
    period: ChartPeriod = Query(default=ChartPeriod.DAILY),
    chart_date: date | None = Query(default=None, description="Any date in the requested UTC period; defaults to today"),
    limit: int = Query(default=20, ge=1, le=100),
):
    try:
        return await service.get_chart(period=period, chart_date=chart_date, limit=limit)
    except AggregationValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/creators", response_model=list[CreatorChartEntry], summary="Creators ranked by net follows")
async def get_creator_chart(
    service: CreatorServiceDep,
    period: ChartPeriod = Query(default=ChartPeriod.DAILY),
    chart_date: date | None = Query(default=None, description="Any date in the requested UTC period; defaults to today"),
    limit: int = Query(default=20, ge=1, le=100),
):
    try:
        return await service.get_chart(period=period, chart_date=chart_date, limit=limit)
    except AggregationValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

@router.put(
    "/playevent",
    response_model=PlayBatchResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Submit a batch of play events",
    description=(
        "Queues acknowledged events for asynchronous persistence. Events that "
        "cannot be broker-acknowledged are synchronously persisted as an "
        "idempotent fallback."
    ),
)
async def process_play_events(
    payload: PlayBatchRequest,
    current_user: CurrentUser,
    play_service: PlayEventServiceDep,
) -> PlayBatchResponse:
    try:
        return await play_service.record_batch(user_id=current_user.id, payload=payload)
    except (PlayEventValidationUnavailableError, ActivityJournalUnavailableError) as exc:
        # Durable submission recording and catalog validation precede dispatch.
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc

@router.post(
    "/play", 
    response_model=PlayResponse,
    summary="Record a play event", 
    description="Create a new play event for a track. Requires authentication."
)
async def record_play(
    payload: PlayRequest,
    current_user: CurrentUser, 
    play_service: PlayEventServiceDep,
):
    try:
        return await play_service.record(
            user_id=current_user.id,
            payload=payload,
        )
    except PlayEventNotFoundError as ve:
        raise HTTPException(status_code=404, detail=str(ve))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except PlayEventUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except PlayEventValidationUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    
@router.get(
    "/play/history", 
    response_model=list[PlayEventPublic], 
    summary="Get user's listen history", 
    description="Retrieve the authenticated user's listen history, ordered by most recent plays."
)
async def get_listen_history(
    current_user: CurrentUser, 
    play_service: PlayEventServiceDep,
    limit: int = Query(default=100, ge=1, le=1000, description="Max number of play events to return"),
    offset: int = Query(default=0, ge=0, description="Number of play events to skip for pagination"),
): 
    events = await play_service.get_user_history(user_id=current_user.id, limit=limit, offset=offset)
    return events

@router.get(
    "/daily", 
    deprecated=True, include_in_schema=False,
    response_model=ChartResponse,
    summary="Daily top chart", 
    description="Returns the top tracks for the given date (default: today)"

)
async def get_daily_chart(
    service: ChartServiceDep,
    chart_date: Optional[date] = Query(
        default=None,
        description="ISO date (YYYY-MM-DD). Defaults to today", 
        examples="2026-05-01"
    ), 
    limit: int = Query(default=100, ge=1, le=100),
):
    return await service.get_daily_chart(chart_date=chart_date,limit=limit)

@router.get(
    "/weekly", 
    deprecated=True, include_in_schema=False,
    response_model=ChartResponse,
    summary="Weekly top chart", 
    description="Returns the top tracks for the given ISO week (default: current week)"
)
async def get_weekly_chart(
    service: ChartServiceDep,
    year_week: Optional[str] = Query(
        default=None, 
        description="ISO year and week (YYYY-Www). Defaults to current week", 
        examples="2026-W18"
    ),
    limit: int = Query(default=100, ge=1, le=100),
):
    if year_week is not None:
        import re 
        if not re.match(r"^\d{4}-W\d{2}$", year_week):
            raise HTTPException(status_code=422, detail="Invalid year_week format. Expected YYYY-Www")
    
    return await service.get_weekly_chart(year_week=year_week, limit=limit) 

@router.get(
    "/monthly", 
    deprecated=True, include_in_schema=False,
    response_model=ChartResponse,
    summary="Monthly top chart", 
    description="Returns the top tracks for the given month (default: current month)"
)
async def get_monthly_chart(
    service: ChartServiceDep,
    year_month: Optional[str] = Query(
        default=None, 
        description="Year and month (YYYY-MM). Defaults to current month", 
        examples="2026-05"
    ),
    limit: int = Query(default=100, ge=1, le=100),
):
    if year_month is not None:
        import re 
        if not re.fullmatch(r"^\d{4}-\d{2}$", year_month):
            raise HTTPException(status_code=422, detail="Invalid year_month format. Expected YYYY-MM")
    
    return await service.get_monthly_chart(year_month=year_month, limit=limit)

@router.get(
    "/trending",
    response_model=list[TrendingTrack], 
    summary="Trending tracks",
    description="Returns the fastest-rising tracks."
)
async def get_trending(
    service: ChartServiceDep,
    hours: int = Query(default=24, ge=1, le=168, description="Time window in hours to consider for trending calculation"),
    limit: int = Query(default=20, ge=1, le=50),
):
    trends = await service.get_trending(hours=hours, limit=limit)
    if trends:
        return trends
    tracks = await service.get_tracks(limit=10)
    return tracks
