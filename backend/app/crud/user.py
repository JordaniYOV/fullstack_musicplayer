from typing import Any

from uuid import UUID
from sqlmodel import select

from sqlalchemy.ext.asyncio.session import AsyncSession

from app.core.security import get_password_hash, verify_password

from app.models.users import User
from app.schemas.user import UploadAvatar, UserCreate, UserUpdate

async def create_user(*, session: AsyncSession, user_create: UserCreate) -> User:
    user_dict = user_create.model_dump(exclude_none=True)
    db_obj = User.model_validate(
        user_dict, update={"hashed_password": get_password_hash(user_create.password), "is_active": True}
    )

    session.add(db_obj)
    await session.commit()
    await session.refresh(db_obj)

    return db_obj

async def update_user(*, session: AsyncSession, db_user: User, user_in: UserUpdate) -> Any: 
    user_data = user_in.model_dump(exclude_unset=True)
    extra_data = {}
    if "password" in user_data: 
        password = user_data["password"]
        hashed_password = get_password_hash(password)
        extra_data["hashed_password"] = hashed_password
    db_user.sqlmodel_update(user_data, update=extra_data)
    session.add(db_user)
    await session.commit()
    session.refresh(db_user)
    return db_user

async def get_user_by_email(*, session: AsyncSession, email: str) -> User | None: 
    statement = (
        select(User)
        .where(User.email == email)
        )
    
    session_user_obj = await session.execute(statement)
    session_user = session_user_obj.scalar_one_or_none()
    return session_user

async def get_user_by_id(session: AsyncSession, user_id: UUID):
    statement = select(User).where(User.id == user_id)
    session_user_obj = await session.execute(statement)
    session_user = session_user_obj.scalar_one_or_none()
    return session_user

async def authenticate(*, session: AsyncSession, email: str, password: str) -> User | None: 
    db_user = await get_user_by_email(session=session, email=email)
    if not db_user: 
        return None
    if not verify_password(password, db_user.hashed_password):
        return None
    return db_user

async def upload_user_avatar(session: AsyncSession, user: User, avatar_data: UploadAvatar):
    user.avatar = avatar_data.avatar
    user.avatar_type = avatar_data.avatar_type

    await session.commit()
    await session.refresh(user)   



