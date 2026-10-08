from datetime import date
from uuid import UUID
from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.crud.creator import create_creator_profile, get_creator_by_user_id, update_creator_profile
from app.crud.creator_request import get_request_by_id, update_request_status
from app.schemas.creator import CreatorProfileRequestStatus, CreatorProfileCreate, CreatorProfileUpdate
from app.crud.user import get_user_by_email
from app.models.users import User, UserRole, CreatorProfile
from app.logging_config import get_logger
from app.models.activity_charts import CreatorChart, ChartPeriod
from app.core.services.aggregation.base import AggregationBase, AggregationValidationError
from app.schemas.charts import CreatorChartEntry

logger = get_logger(
    "app.core.services.creator",
    service="CreatorService",
    engine="psycopg3",
)


class CreatorService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_chart(
        self, limit: int = 20, *, period: ChartPeriod = ChartPeriod.DAILY,
        chart_date: date | None = None,
    ) -> list[CreatorChartEntry]:
        """Rank creators by the saved net-follow growth chart."""
        if not 1 <= limit <= 100:
            raise AggregationValidationError("limit must be between 1 and 100")
        now = AggregationBase.utc_now()
        window = AggregationBase.period_window(period, chart_date or now.date(), now)
        result = await self.session.execute(
            select(CreatorChart, CreatorProfile)
            .join(CreatorProfile, CreatorProfile.id == CreatorChart.creator_id)
            .where(CreatorChart.period_type == window.period.value,
                   CreatorChart.period_start == window.period_start)
            .order_by(CreatorChart.rank_position.asc())
            .limit(limit)
        )
        return [CreatorChartEntry(
            **creator.model_dump(exclude={"hashed_password"}),
            **chart.model_dump(exclude={"id", "creator_id"}),
        ) for chart, creator in result.all()]


class CreatorServiceError(Exception):
    """Базовое исключение сервиса."""
    pass


class CreatorProfileAlreadyExistsError(CreatorServiceError):
    pass


class UserCreationError(CreatorServiceError):
    pass


async def create_creator_from_request(
    session: AsyncSession,
    request_id: UUID,
    admin_user: User,
) -> CreatorProfile:
    """Create the user/profile and approve the locked application atomically."""
    try:
        request = await get_request_by_id(
            session=session, request_id=request_id, for_update=True,
        )
        if request is None:
            raise HTTPException(status_code=404, detail="Request not found")
        if request.status != CreatorProfileRequestStatus.PENDING:
            raise HTTPException(status_code=409, detail=f"Request already {request.status.value}")

        user = await get_user_by_email(session=session, email=request.email)
        if user is not None:
            existing_creator = await get_creator_by_user_id(session=session, user_id=user.id)
            if existing_creator is not None:
                raise HTTPException(status_code=409, detail="Creator profile already exists for this email")
            # An admin may also have a creator profile; preserve their privileges.
            if user.role != UserRole.ADMIN:
                user.role = UserRole.CREATOR
        else:
            # The application already contains a hash. Do not hash it again or
            # commit the new user separately from approval/profile creation.
            user = User(
                username=request.name, email=request.email,
                hashed_password=request.hashed_password,
                role=UserRole.CREATOR, is_active=True,
            )
        session.add(user)
        await session.flush()

        creator = await create_creator_profile(
            session=session,
            creator_in=CreatorProfileCreate(
                user_id=user.id, name=request.name, type=request.type,
                bio=request.bio, verified=False, monthly_listeners=0,
            ),
            hashed_password=request.hashed_password,
        )
        await update_request_status(
            session=session, request_id=request_id,
            status=CreatorProfileRequestStatus.APPROVED, processed_by=admin_user.id,
        )
        await session.commit()
        await session.refresh(creator)
        logger.info("creator_created", extra={
            "request_id": str(request_id), "creator_id": str(creator.id),
            "user_id": str(creator.user_id), "admin_id": str(admin_user.id),
        })
        return creator
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail="Creator account conflicts with an existing account") from exc
    except Exception:
        await session.rollback()
        raise

async def get_own_profile(
        session: AsyncSession,
        current_user: User,
    ) -> CreatorProfile:
        logger.debug(
            "creator_profile_read",
            extra={"user_id": str(current_user.id)},
        )
        creator = await get_creator_by_user_id(session=session, user_id=current_user.id)
        if not creator:
            logger.warning(
                "creator_profile_not_found",
                extra={"user_id": str(current_user.id)},
            )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Creator profile not found",
            )
        return creator
    
async def update_own_profile(
        session: AsyncSession,
        creator_id: UUID,
        update_data: CreatorProfileUpdate,
    ) -> CreatorProfile:
        logger.info(
            "creator_profile_update_started",
            extra={
                "creator_id": str(creator_id),
                "fields": list(update_data.model_dump(exclude_unset=True).keys()),
            },
        )
        try:
            creator = await update_creator_profile(
                session=session,
                creator_id=creator_id,
                update_data=update_data,
            )
            logger.info(
                "creator_profile_updated",
                extra={
                    "creator_id": str(creator_id),
                    "fields": list(update_data.model_dump(exclude_unset=True).keys()),
                },
            )
            return creator
        except Exception as e:
            logger.error(
                "creator_profile_update_failed",
                extra={
                    "creator_id": str(creator_id),
                    "error_type": type(e).__name__,
                    "error_message": str(e),
                },
                exc_info=True,
            )
            raise

async def get_analytics(current_user: User) -> dict:
        logger.debug(
            "creator_analytics_read",
            extra={"user_id": str(current_user.id)},
        )
        if not current_user.creator_profile:
            logger.warning(
                "creator_analytics_not_found",
                extra={"user_id": str(current_user.id)},
            )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Creator profile not found",
            )
        return {
            "total_plays": current_user.creator_profile.total_plays,
            "monthly_listeners": current_user.creator_profile.monthly_listeners,
        }
