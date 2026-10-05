from fastapi import APIRouter, Request, Response, status
from fastapi.exceptions import HTTPException

from app.api.utils import create_and_set_tokens

from ...deps import SessionDep, CurrentUser, CreatorUser
from app.schemas.creator import (
    CreatorProfileRegister,
    CreatorProfileUpdate,
)
from app.core.services.creator_request import creator_request_service
from app.core.services.creator import get_own_profile, update_own_profile, get_analytics
from app.core.errors import ForbiddenError
from app.crud.creator import authenticate_creator_profile
from app.schemas.user import UserRole
from app.schemas.token import Token

router = APIRouter()

@router.post("/login", status_code=status.HTTP_200_OK)
async def creator_profile_login(
    response: Response,
    session: SessionDep,
    current_user: CurrentUser,
    password: str
):
   
    if current_user.role != UserRole.CREATOR:
        raise ForbiddenError(resource="creatorprofile", action="login")

    creator_profile = authenticate_creator_profile(session=session, user_id=current_user.id, password=password)

    if not creator_profile:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, 
            detail="Inccorernt email or password"
        )
    
    access_token = await create_and_set_tokens(session=session, user=current_user, response=response)

    return Token(
        access_token=access_token,
        token_type="bearer"
    )

@router.post("/request", status_code=status.HTTP_202_ACCEPTED)
async def request_creator_profile(
    request: Request,
    session: SessionDep,
    current_user: CurrentUser, 
    creator_in: CreatorProfileRegister,
):
    """
    User send request to create creator profile.
    Request goes to kafka and admin recieve notification
    """
    if current_user.creator_profile:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You already have a creator profile",
    )

    return await creator_request_service.submit_creator_request(
        session=session,
        creator_in=creator_in,
        kafka_producer=getattr(request.app.state, "kafka_producer", None),
    )


@router.get("/request/{request_id}")
async def check_request_status(
    session: SessionDep,
    current_user: CurrentUser, 
    request_id: str,
):
    """Check request status"""
    return await creator_request_service.get_request_status(
        session=session,
        request_id=request_id,
    )


@router.get("/me")
async def read_creator_me(
    session: SessionDep,
    current_user: CreatorUser,
):
    """Get own creator profile"""
    return await get_own_profile(
        session=session,
        current_user=current_user,
    )


@router.patch("/me")
async def update_creator_profile(
    session: SessionDep,
    current_user: CreatorUser,
    update_data: CreatorProfileUpdate,
):
    """Update own creator profile"""
    creator_id=current_user.id
    return await update_own_profile(
        session=session,
        creator_id=creator_id,
        update_data=update_data,
    )


@router.get("/me/analytics")
async def read_analytics(
    current_user: CreatorUser,
):
    """Get creator analytics"""
    return await get_analytics(current_user=current_user)

