from uuid import UUID

from fastapi import APIRouter, Query

from ...deps import SessionDep, AdminUser
from app.schemas.creator import (
    AdminCreatorRequestResponse,
    CreatorProfileRequestStatus,
    CreatorProfileResponse,
)
from app.core.services.creator import create_creator_from_request
from app.core.services.creator_request import creator_request_service

router = APIRouter(prefix="/creators", tags=["admin"])


@router.get("/requests", response_model=list[AdminCreatorRequestResponse])
async def list_creator_requests(
    session: SessionDep,
    admin: AdminUser,
    status: CreatorProfileRequestStatus = CreatorProfileRequestStatus.PENDING,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    """List applications from the database, oldest first. Defaults to pending."""
    return await creator_request_service.list_requests(
        session=session, status=status, limit=limit, offset=offset,
    )


@router.get("/requests/{request_id}", response_model=AdminCreatorRequestResponse)
async def read_creator_request(
    session: SessionDep,
    request_id: UUID,
    admin: AdminUser,
):
    return await creator_request_service.get_request(session=session, request_id=request_id)


@router.post("/approve/{request_id}", response_model=CreatorProfileResponse)
async def approve_creator_request(
    session: SessionDep,
    request_id: UUID,
    admin: AdminUser,
):
    """Approve a pending application and create a creator profile."""
    return await create_creator_from_request(
        session=session, request_id=request_id, admin_user=admin,
    )


@router.post("/reject/{request_id}", response_model=AdminCreatorRequestResponse)
async def reject_creator_request(
    session: SessionDep,
    request_id: UUID,
    admin: AdminUser,
    rejection_reason: str = Query(min_length=1, max_length=2000),
):
    """Reject a pending application; rejection_reason remains a query parameter."""
    return await creator_request_service.reject_request(
        session=session, request_id=request_id, admin_user=admin,
        rejection_reason=rejection_reason,
    )
