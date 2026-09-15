from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Response, Security, UploadFile

from app.core.security import verify_password, get_password_hash
from app.schemas.user import UpdatePassword, UploadAvatar, UserPublic, UserUpdateMe
from app.schemas.token import Message
from app.api.deps import CurrentUser, SessionDep
from app.crud import user

router = APIRouter(prefix="/user", tags=["users"])


#Profile.
@router.get("/me/profile", response_model=UserPublic)
async def get_profile_me(
    current_user: CurrentUser
):
    return UserPublic(
        username=current_user.username,
        email=current_user.email,
        role=current_user.role,
        id=current_user.id,
    )

@router.patch("/me/password", response_model=Message)
async def update_password_me(
    *, session: SessionDep, body: UpdatePassword, current_user: CurrentUser
) -> Any:
    """
    Update own password.
    """
    if not verify_password(body.current_password, current_user.hashed_password):
        raise HTTPException(status_code=400, detail="Incorrect password")
    if body.current_password == body.new_password:
        raise HTTPException(
            status_code=400, detail="New password cannot be the same as the current one"
        )
    hashed_password = get_password_hash(body.new_password)
    current_user.hashed_password = hashed_password
    session.add(current_user)
    await session.commit()
    return Message(message="Password updated successfully")

@router.patch("/me/update", response_model=UserPublic)
async def update_info(
    *, session: SessionDep, user_in: UserUpdateMe, current_user: CurrentUser
) -> Any: 
    """
    Update email and name
    """
    if user_in.email: 
        existing_user = await user.get_user_by_email(session=session, email=user_in.email)
        if existing_user and existing_user.id != current_user.id: 
            raise HTTPException(
                status_code=409, detail="User with this email already extists"
            )
    
    user_data = user_in.model_dump(exclude_unset=True)
    current_user.sqlmodel_update(user_data)
    session.add(current_user)
    await session.commit()
    await session.refresh(current_user)
    return current_user

@router.put("/me/avatar", response_model=Message)
async def upload_avatar(session: SessionDep, current_user: CurrentUser, avatar: UploadFile): 
    """
    Upload avatar
    """
    content = await avatar.read()
    avatar_data = UploadAvatar(
        avatar=content,
        avatar_type=avatar.content_type,
    )
    
    await user.upload_user_avatar(session, current_user, avatar_data)
    return Message(message="Avatar have been updated")

@router.get("/me/avatar")
async def get_my_avatar(current_user: CurrentUser):
    """
    Get current user avatar image
    """
    if current_user.avatar is None:
        raise HTTPException(status_code=404, detail="Avatar not found")
    return Response(
        content=current_user.avatar,
        media_type=current_user.avatar_type or "image/png",
        headers={"Cache-Control": "no-store"},
    )

@router.delete("/me/delete")
async def delete_me(
    *, session: SessionDep, current_user: CurrentUser
) -> Any: 
    """
    delete my account
    """
    await session.delete(current_user)
    await session.commit()
    return Message(message="Your acc was deleted")

#Settings
@router.get("me/settings")
async def get_current_settings(session: SessionDep, current_user: CurrentUser): 
    return current_user

@router.patch("me/settings/update")
async def update_settings(session: SessionDep, current_user: CurrentUser): 
    return current_user


