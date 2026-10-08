import jwt
import redis.asyncio as aioredis

from typing import Annotated, AsyncGenerator
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy import select

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import SecurityScopes

from app.core.db import async_engine
from app.core.services.play_event import PlayEventService
from app.core.services.album import AlbumService
from app.core.services.creator import CreatorService
from app.core.services.charts import ChartServiceAsync
from app.core.services.playlist import PlaylistService
from app.models.users import User
from app.schemas.token import TokenPayload
from fastapi.security import OAuth2PasswordBearer
from app.core.config import settings
from jwt.exceptions import InvalidTokenError
from pydantic import ValidationError

from app.models.users import UserRole
from app.core.services.like import LikeService



reusable_oauth2 = OAuth2PasswordBearer(
    tokenUrl="/auth/login/access-token",
    scopes={
        "user:profile:read": "Read own profile",
        "user:profile:update": "Update own profile",
        "user:library:read": "Read library",
        "user:library:write": "Modify library",
        "creator:profile:read": "Read creator profile",
        "creator:albums:create": "Create albums",
        "creator:tracks:create": "Create tracks",
        "creator:analytics:read": "Read creator analytics",
        "admin:users:read": "Read all users",
        "admin:users:delete": "Delete users",
        "admin:creators:verify": "Verify creators",
        "system:config": "System configuration",
        "catalog:read": "Read catalog",
        "stream:read": "Stream music",
    },
)

async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSession(async_engine) as session: 
        try:
            yield session
        finally:
            await session.rollback()

async def get_redis() -> AsyncGenerator[aioredis.Redis, None]: 
    """
    Dependency to get redis client
    Use to inject into endpoints
    """
    from app.core.redis.redis import get_async_redis
    redis = await get_async_redis()
    return redis

SessionDep = Annotated[AsyncSession, Depends(get_db)]
TokenDep = Annotated[str, Depends(reusable_oauth2)]
RedisDep = Annotated[aioredis.Redis, Depends(get_redis)]


async def get_current_user(session: SessionDep, token: TokenDep, security_scopes: SecurityScopes) -> User:
    try:
        payload = jwt.decode(
            token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM]
        )
        token_data = TokenPayload(**payload)
        user_id = UUID(token_data.sub)
    except (InvalidTokenError, ValidationError):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Could not validate credentials",
        )
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Invalid UUID format in token subject"
    )
    
    # token_scopes = set(token_data.scopes if token_data.scopes else [])
    # required_scopes = set(security_scopes.scopes)

    # if required_scopes and not required_scopes.issubset(token_scopes):
    #     raise HTTPException(
    #         status_code=status.HTTP_403_FORBIDDEN,
    #         detail=f"Not enough permissions. Required: {required_scopes}"
    #     )
    
    statement = (
        select(User)
        .where(User.id == user_id)
        .options(
            selectinload(User.creator_profile), 
            selectinload(User.admin_profile),
        )
    )
    user_obj = await session.execute(statement)
    user = user_obj.scalar_one_or_none()
    
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if not user.is_active:
        raise HTTPException(status_code=400, detail="Inactive user")

    return user


CurrentUser = Annotated[User, Depends(get_current_user)]  

optional_oauth2 = OAuth2PasswordBearer(tokenUrl="/auth/login/access-token", auto_error=False)


async def get_optional_current_user(
    session: SessionDep,
    security_scopes: SecurityScopes,
    token: Annotated[str | None, Depends(optional_oauth2)],
) -> User | None:
    if token is None:
        return None
    return await get_current_user(session, token, security_scopes)


OptionalCurrentUser = Annotated[User | None, Depends(get_optional_current_user)]

async def require_admin(
        current_user: CurrentUser
) -> User:
    """Ensure user is admin"""
    if current_user.role != UserRole.ADMIN  or not current_user.admin_profile:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required"
        )
    return current_user
    
async def require_creator(
    current_user: CurrentUser,
) -> User:
    """Ensure user is artist or admin."""
    if current_user.role != UserRole.CREATOR or not current_user.creator_profile:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Creator access required",
        )
    return current_user

async def require_verified_creator(
    current_user: CurrentUser,
) -> User:
    """Ensure user is verified artist."""
    if current_user.role != UserRole.CREATOR or not current_user.creator_profile or not current_user.creator_profile.verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Verified creator access required",
        )
    return current_user

AdminUser = Annotated[User, Depends(require_admin)]
CreatorUser = Annotated[User, Depends(require_creator)]
VerifiedCreatorUser = Annotated[User, Depends(require_verified_creator)]

async def get_play_event_service(
        request: Request,
        session: SessionDep,
) -> PlayEventService:
    """
    Inject PlayEventService with its dependencies
    """

    return PlayEventService(
        session=session,
        kafka_producer=getattr(request.app.state, "kafka_producer", None),
    )

async def get_album_service(
        session: SessionDep,
) -> AlbumService:
    """
    Inject album service with session dependencies
    """

    return AlbumService(session=session)

async def get_like_service(
        session: SessionDep
) -> LikeService:
    """
    Inject Like service with session dep
    """

    return LikeService(session=session)


async def get_chart_service(session: SessionDep, redis: RedisDep) -> ChartServiceAsync:
    return ChartServiceAsync(session=session, redis=redis)


async def get_creator_service(session: SessionDep) -> CreatorService:
    return CreatorService(session=session)


async def get_playlist_service(session: SessionDep) -> PlaylistService:
    return PlaylistService(session=session)

LikeServiceDep = Annotated[LikeService, Depends(get_like_service)]
AlbumServiceDep = Annotated[AlbumService, Depends(get_album_service)]
PlayEventServiceDep = Annotated[PlayEventService, Depends(get_play_event_service)]
ChartServiceDep = Annotated[ChartServiceAsync, Depends(get_chart_service)]
CreatorServiceDep = Annotated[CreatorService, Depends(get_creator_service)]
PlaylistServiceDep = Annotated[PlaylistService, Depends(get_playlist_service)]
