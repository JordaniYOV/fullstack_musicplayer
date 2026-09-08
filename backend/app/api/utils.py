from fastapi import Response

from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core import security
from app.core.services.role_scope import RoleScopeSevice
from app.models.users import User

async def create_and_set_tokens(session: AsyncSession, user: User, response: Response):
    
    access_token_expires = timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    refresh_token_expires = timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    scopes = [s.value for s in RoleScopeSevice.get_scopes(user.role.value)]
   
    access_token = security.create_access_token(subject=user.id, expires_delta=access_token_expires, scopes=scopes, role=user.role.value)

    user_id = user.id

    await security.delete_refresh_token(session, user_id)

    refresh_token = await security.create_refresh_token(subject=user_id, expires_delta=refresh_token_expires, user_id=user_id, session=session)

    response.set_cookie(
        key="refresh_token", 
        value=refresh_token,
        httponly=True,
        secure=False,
        samesite="lax", 
        max_age=settings.REFRESH_TOKEN_EXPIRE_SECONDS,
        path="/auth"
    )

    return access_token