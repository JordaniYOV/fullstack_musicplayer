from uuid import UUID
from datetime import datetime
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update

from app.schemas.creator import CreatorProfileRequestStatus
from app.models.users import CreatorProfileRequest
from app.models.users import CreatorType


async def create_request(
    session: AsyncSession,
    name: str,
    email: str,
    hashed_password: str,  
    type: CreatorType,
    bio: str | None = None,
) -> CreatorProfileRequest:
    """Создать заявку в БД."""
    request = CreatorProfileRequest(
        name=name,
        email=email,
        hashed_password=hashed_password,
        bio=bio,
        type=type,
        status=CreatorProfileRequestStatus.PENDING,
    )
    session.add(request)
    await session.commit()
    await session.refresh(request)
    return request


async def get_request_by_id(
    session: AsyncSession,
    request_id: UUID,
    *,
    for_update: bool = False,
) -> CreatorProfileRequest | None:
    """Получить заявку по ID."""
    statement = select(CreatorProfileRequest).where(CreatorProfileRequest.id == request_id)
    if for_update:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    result = await session.execute(statement)
    return result.scalar_one_or_none()


async def get_requests(
    session: AsyncSession,
    limit: int = 50,
    offset: int = 0,
    status: CreatorProfileRequestStatus = CreatorProfileRequestStatus.PENDING,
) -> list[CreatorProfileRequest]:
    """List applications in stable submission order, filtered by status."""
    result = await session.execute(
        select(CreatorProfileRequest)
        .where(CreatorProfileRequest.status == status)
        .order_by(CreatorProfileRequest.created_at, CreatorProfileRequest.id)
        .limit(limit)
        .offset(offset)
    )
    return result.scalars().all()


async def get_pending_requests(
    session: AsyncSession,
    limit: int = 50,
    offset: int = 0,
) -> list[CreatorProfileRequest]:
    return await get_requests(session=session, limit=limit, offset=offset)


async def update_request_status(
    session: AsyncSession,
    request_id: UUID,
    status: CreatorProfileRequestStatus,
    processed_by: UUID,
    rejection_reason: str | None = None,
) -> CreatorProfileRequest | None:
    """Обновить статус заявки."""
    result = await session.execute(
        update(CreatorProfileRequest)
        .where(CreatorProfileRequest.id == request_id)
        .values(
            status=status,
            processed_at=datetime.now(),
            processed_by=processed_by,
            rejection_reason=rejection_reason,
        )
        .returning(CreatorProfileRequest)
    )
    await session.flush()
    return result.scalar_one_or_none()
