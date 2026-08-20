from uuid import UUID
from datetime import datetime
from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.crud.creator_request import create_request, get_request_by_id
from app.schemas.creator import (
    CreatorProfileRegister,
    CreatorProfileRequestResponse,
    CreatorProfileRequestStatus,
)

import  app.core.kafka.producer as _kafka # Твой Kafka producer
from app.core.security import get_password_hash
from app.logging_config import get_logger
from app.models.users import CreatorType

logger = get_logger(
    "app.core.services.creator_request",
    service="CreatorRequestService",
    engine="psycopg3",
)

class CreatorRequestServiceError(Exception):
    pass


class DuplicateRequestError(CreatorRequestServiceError):
    pass


class CreatorRequestService:
    
    @staticmethod
    async def submit_creator_request(
        session: AsyncSession,
        creator_in: CreatorProfileRegister,
    ) -> CreatorProfileRequestResponse:
        """
        User send request to register creatorprofile.
        1. Save request into bd (pending)
        2. Send event to Kafka
        3. Return request id
        """

        logger.info(
            "creator_request_submit_started",
            extra={
                "name": creator_in.name,
                "email": creator_in.email,
                "type": creator_in.type,
            },
        )

        hashed_password = get_password_hash(creator_in.password)
        
        try:
            request = await create_request(
                session=session,
                name=creator_in.name,
                email=creator_in.email,
                hashed_password=hashed_password,
                bio=creator_in.bio,
                type=CreatorType(creator_in.type)
            )
        except Exception as e:
            logger.error(
                "creator_request_persist_failed",
                extra={
                    "email": creator_in.email,
                    "error_type": type(e).__name__,
                    "error_message": str(e),
                },
                exc_info=True,
            )
            raise

        request_id = request.id
        
        try:
            await _kafka.kafka_producer.send(
                topic="creator-profile.requests",
                key=request_id,
                value={
                    "request_id": request_id,
                    "name": creator_in.name,
                    "email": creator_in.email,
                    "bio": creator_in.bio,
                    "timestamp": datetime.now().isoformat(),
                },
            )
            
            # Уведомление админу (можно через отдельный топик или WebSocket)
            await _kafka.kafka_producer.send(
                topic="admin.notifications",
                key="new_creator_request",
                value={
                    "type": "new_creator_request",
                    "request_id": request_id,
                    "email": creator_in.email,
                    "message": f"New creator profile request from {creator_in.email}",
                },
            )
        except Exception as e:
            logger.error(
                "creator_request_kafka_publish_failed",
                extra={
                    "request_id": str(request_id),
                    "error_type": type(e).__name__,
                    "error_message": str(e),
                },
                exc_info=True,
            )
            raise

        logger.info(
            "creator_request_submitted",
            extra={
                "request_id": str(request_id),
                "email": creator_in.email,
                "name": creator_in.name,
            },
        )
        
        return CreatorProfileRequestResponse(
            request_id=request_id,
            status=CreatorProfileRequestStatus.PENDING,
            message="Your request has been submitted and is pending admin approval.",
        )
    
    @staticmethod
    async def get_request_status(
        session: AsyncSession,
        request_id: UUID,
    ) -> CreatorProfileRequestResponse:
        """Пользователь проверяет статус своей заявки."""
        logger.debug(
            "creator_request_status_read",
            extra={"request_id": str(request_id)},
        )
        request = await get_request_by_id(session=session, request_id=request_id)
        
        if not request:
            logger.warning(
                "creator_request_not_found",
                extra={"request_id": str(request_id)},
            )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Request not found",
            )
        
        message = {
            CreatorProfileRequestStatus.PENDING: "Pending admin approval.",
            CreatorProfileRequestStatus.APPROVED: "Approved! Profile created.",
            CreatorProfileRequestStatus.REJECTED: f"Rejected: {request.rejection_reason}",
        }.get(request.status, "Unknown status")
        
        return CreatorProfileRequestResponse(
            request_id=request_id,
            status=request.status,
            message=message,
        )


creator_request_service = CreatorRequestService()