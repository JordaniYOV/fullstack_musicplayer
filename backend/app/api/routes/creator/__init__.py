from fastapi import APIRouter

from .album import router as album_router
from .profile import router as profile_router

creator_routes = APIRouter(
    prefix="/creator", 
    tags=["creator"]
)

creator_routes.include_router(album_router)
creator_routes.include_router(profile_router)

__all__ = ["creator_routes"]