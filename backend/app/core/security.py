import asyncio

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio.session import AsyncSession

import jwt
from passlib.context import CryptContext

from app.core.config import settings
from app.models.token import RefreshToken

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

def create_access_token(subject: str | Any, scopes: list[str], role: str,  expires_delta: timedelta) -> str:
    "Create acccess token"
    expire = datetime.now(timezone.utc) + expires_delta
    to_encode = {"exp": expire, "type": "access", "scopes": scopes, "role": role,"sub": str(subject)}
    encoded_jwt = jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    return encoded_jwt

def generate_refresh_token(subject: str | Any, expires_delta: timedelta) -> tuple[str, datetime]: 
    """generate_refresh_token"""
    expire = datetime.now(timezone.utc) + expires_delta
    to_encode = {
        "ext":  int(expire.timestamp()),
        "type": "refresh",
        "sub": str(subject),
    }
    encoded_jwt = jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    return encoded_jwt, expire

async def save_token_in_db(session: AsyncSession, encoded_jwt: str, user_id: UUID, expire: datetime):
    """save refersh token in db"""
    token = RefreshToken(
        user_id=user_id, 
        token_hash=encoded_jwt,
        expires_at=expire,
    )
    session.add(token)
    await session.commit()
    
async def create_refresh_token(
        subject: str | Any,
        expires_delta: timedelta, 
        user_id: UUID, 
        session: AsyncSession,
) -> str:
    "Create jwt refresh token and save in db"

    encoded_jwt, expire = await asyncio.to_thread(generate_refresh_token, subject, expires_delta)

    await save_token_in_db(session, encoded_jwt, user_id, expire)

    return encoded_jwt

def _coerce_uuid(user_id: UUID | str) -> UUID:
    """Coerce JWT ``sub`` (str) or UUID into a UUID instance.

    asyncpg is strict about parameter types: a string will not match a UUID
    column without explicit conversion.
    """
    return user_id if isinstance(user_id, UUID) else UUID(user_id)

async def delete_refresh_token(session: AsyncSession, user_id: UUID | str) -> None:
    """Delete ALL refresh tokens of the user from DB.

    Args:
        session: Active async database session.
        user_id: User id (UUID or string from JWT ``sub`` claim).

    Missing rows are not an error. The DELETE is committed immediately,
    so token rotation cannot leave stale rows behind.
    """
    uid = _coerce_uuid(user_id)
    await session.execute(delete(RefreshToken).where(RefreshToken.user_id == uid))
    await session.commit()

async def get_stored_token_hashes(session: AsyncSession, user_id: UUID | str) -> list[str]:
    """Return stored refresh-token JWTs (``token_hash``) of the user.

    Used to detect replayed/revoked tokens before rotation: a JWT that
    decodes fine but is absent from DB has already been rotated or revoked.
    """
    uid = _coerce_uuid(user_id)
    result = await session.execute(
        select(RefreshToken.token_hash).where(RefreshToken.user_id == uid)
    )
    return list(result.scalars().all())

def decode_token(token: str, expected_type: str = "access") -> dict[str, Any]:
    "Decode and validate jwt"
    try:
        payload = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[settings.ALGORITHM]
        )
        if payload.get("type") != expected_type:
            raise jwt.InvalidTokenError("Wrong token type")

        return payload
    except jwt.ExpiredSignatureError:
        raise ValueError("Token expired")
    except jwt.InvalidTokenError as e:
        raise ValueError(f"Invalid token: {e}")
    
def get_token_ttl(token: str) -> int:
    """Get remaining token life in seconds"""
    payload = decode_token(token)
    exp = payload.get("exp", 0)
    now = datetime.now().timestamp()
    return max(0, int(exp - now))

def verify_password(plain_password: str, hashed_password: str) -> bool: 
    return pwd_context.verify(plain_password, hashed_password)

def get_password_hash(password: str) -> str:
    return pwd_context.hash(password)