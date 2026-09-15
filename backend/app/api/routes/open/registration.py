from typing import Any

from fastapi import APIRouter, HTTPException, UploadFile, status, File

from app.crud import user
from app.schemas.user import UserRegister, UserCreate
from app.schemas.token import Message
from app.api.deps import SessionDep
from app.models.users import UserRole

router = APIRouter()

@router.post('/signup', status_code=status.HTTP_201_CREATED)
async def register_user(session: SessionDep, user_in: UserRegister) -> Any:
    User = await user.get_user_by_email(session=session, email=user_in.email)
    if User: 
        raise HTTPException(
            status_code=400, 
            detail="The user with this email already exists in the system",
        )    

    user_create = UserCreate(
        email=user_in.email,
        password=user_in.password,
        username=user_in.username,
        role=UserRole.USER
    )
    User = await user.create_user(session=session, user_create=user_create)
    
    return Message(message="User created, success!")