from fastapi import APIRouter, Cookie, Depends, HTTPException, Response, Request
from fastapi.security import OAuth2PasswordRequestForm

from typing import Annotated
from datetime import timedelta, datetime

from app.core.services.role_scope import RoleScopeSevice
from app.api.deps import SessionDep
from app.crud.user import authenticate, get_user_by_id
from app.schemas.token import Token
from app.core import security
from app.core.config import settings


router = APIRouter(tags=['auth'], prefix='/auth')

async def set_refresh_token_cookie(response: Response, refresh_token: str, expires: datetime):
    response.set_cookie(
        key="refresh__token", 
        value=refresh_token,
        httponly=True,
        secure=False,
        samesite="lax", 
        max_age=settings.REFRESH_TOKEN_EXPIRE_SECONDS,
        path="/auth"
    )

@router.post("/login/access-token")
async def login_access_token(
    response: Response, session: SessionDep, form_data: Annotated[OAuth2PasswordRequestForm, Depends()]
):
    """
    login with Oauth2, get an access token
    """

    User = await authenticate(
        session=session, email=form_data.username, password=form_data.password
    )
    if not User:
        raise HTTPException(status_code=400, detail="Inccorernt email or password")
    # elif not User.is_active:
    #     raise HTTPException(status_code=400, detail="Inactive user")
    
    access_token_expires = timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    refresh_token_expires = timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    scopes = [s.value for s in RoleScopeSevice.get_scopes(User.role.value)]
   
    access_token=security.create_access_token(subject=User.id, expires_delta=access_token_expires, scopes=scopes, role=User.role.value)
    refresh_token= await security.create_refresh_token(subject=User.id, expires_delta=refresh_token_expires, user_id=User.id, session=session)

    await set_refresh_token_cookie(response, refresh_token, refresh_token_expires)

    return Token(
        access_token=access_token,
        token_type="bearer", 
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60  
    )

@router.post("/refresh")
async def refresh_access_token(response: Response, request: Request, session: SessionDep):
    refresh_token = request.cookies.get("refresh_token")
    if not refresh_token:
        raise HTTPException(status_code=401, detail="Refresh token missing")
    
    payload = security.decode_token(refresh_token, expected_type="refresh")
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid refresh token")
    
    user_id = payload.get("sub")
    await security.delete_refresh_token(session, user_id)

    User = get_user_by_id(session, user_id)

    if not User:
        raise HTTPException(status_code=400, detail="Inccorernt email or password")
    
    access_token_expires = timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    refresh_token_expires = timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    scopes = [s.value for s in RoleScopeSevice.get_scopes(User.role.value)]
   
    access_token=security.create_access_token(subject=User.id, expires_delta=access_token_expires, scopes=scopes, role=User.role.value)
    refresh_token= await security.create_refresh_token(subject=User.id, expires_delta=refresh_token_expires, user_id=User.id, session=session)

    await set_refresh_token_cookie(response, refresh_token, refresh_token_expires)

    return Token(
        access_token=access_token,
        token_type="bearer",
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )

@router.post("/logout")
async def logout(
    response: Response,
    session: SessionDep,
    refresh_token: str | None = Cookie(None),
):
    """Выход: отзываем refresh на бэке, чистим cookie. Access token чистится на фронте в localStorage."""
    if refresh_token:
        payload = security.decode_token(refresh_token, expected_type="refresh")
        if payload and (user_id := payload.get("sub")):
            await security.delete_refresh_token(session, user_id)
    
    response.delete_cookie(key="refresh_token", path="/auth")
    return {"detail": "Successfully logged out"}