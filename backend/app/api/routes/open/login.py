from fastapi import APIRouter, Cookie, Depends, HTTPException, Response, Request, status
from fastapi.security import OAuth2PasswordRequestForm

from typing import Annotated
from datetime import timedelta
from uuid import UUID

from app.core.services.role_scope import RoleScopeSevice
from app.api.deps import SessionDep
from app.crud.user import authenticate, get_user_by_id
from app.schemas.token import Token
from app.core import security
from app.core.config import settings


router = APIRouter(tags=['auth'], prefix='/auth')

def set_refresh_token_cookie(response: Response, refresh_token: str) -> None:
    response.set_cookie(
        key="refresh_token", 
        value=refresh_token,
        httponly=True,
        secure=False,
        samesite="lax", 
        max_age=settings.REFRESH_TOKEN_EXPIRE_SECONDS,
        path="/auth"
    )

@router.post("/login/access-token", response_model=Token)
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
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, 
            detail="Inccorernt email or password"
        )

    if not User.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, 
            detail="Account is inactive"
        )

    access_token_expires = timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    refresh_token_expires = timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    scopes = [s.value for s in RoleScopeSevice.get_scopes(User.role.value)]
   
    access_token = security.create_access_token(subject=User.id, expires_delta=access_token_expires, scopes=scopes, role=User.role.value)

    user_id = User.id

    await security.delete_refresh_token(session, user_id)
    refresh_token = await security.create_refresh_token(subject=user_id, expires_delta=refresh_token_expires, user_id=user_id, session=session)

    set_refresh_token_cookie(response, refresh_token)

    return Token(
        access_token=access_token,
        token_type="bearer"
    )

@router.post("/refresh")
async def refresh_access_token(response: Response, request: Request, session: SessionDep):
    """Rotate refresh token: revoke the presented one and issue a new pair."""
    refresh_token = request.cookies.get("refresh_token")
    if not refresh_token:
        raise HTTPException(status_code=401, detail="Refresh token missing")

    try:
        payload = security.decode_token(refresh_token, expected_type="refresh")
    except ValueError:
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token")

    try:
        user_id = UUID(payload["sub"])
    except (KeyError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid refresh token")

    user = await get_user_by_id(session, user_id)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid refresh token")
    
    stored_hashes = await security.get_stored_token_hashes(session, user.id)
    if refresh_token not in stored_hashes:
        raise HTTPException(status_code=401, detail="Invalid refresh token")

    user_id = user.id
    role_value = user.role.value

    await security.delete_refresh_token(session, user_id)

    access_token_expires = timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    refresh_token_expires = timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    scopes = [s.value for s in RoleScopeSevice.get_scopes(role_value)]

    access_token=security.create_access_token(subject=user_id, expires_delta=access_token_expires, scopes=scopes, role=role_value)
    refresh_token= await security.create_refresh_token(subject=user_id, expires_delta=refresh_token_expires, user_id=user_id, session=session)

    set_refresh_token_cookie(response, refresh_token)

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
    """Revoke the user's refresh token(s) in DB and clear the cookie.

    The access token stays valid until it expires (the client removes it
    from localStorage). An invalid/expired cookie is not an error:
    we simply clear it.
    """
    if refresh_token:
        try:
            payload = security.decode_token(refresh_token, expected_type="refresh")
        except ValueError:
            payload = None
        if payload and (user_id := payload.get("sub")):
            await security.delete_refresh_token(session, user_id)
    
    response.delete_cookie(key="refresh_token", path="/auth")
    return {"detail": "Successfully logged out"}