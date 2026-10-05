from uuid import UUID
from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.crud.creator_request import create_request, get_request_by_id, get_requests, update_request_status
from app.schemas.creator import (
    CreatorProfileRegister,
    CreatorProfileRequestResponse,
    CreatorProfileRequestStatus,
)

import app.core.kafka.producer as _kafka
from app.core.kafka.producer import KafkaProducerService
from app.core.kafka.schemas import CreatorProfileRequestMessage, AdminNotificationMessage
from app.core.kafka.topics import TOPIC_CREATOR_PROFILE_REQUESTS, TOPIC_ADMIN_NOTIFICATIONS
from app.core.security import get_password_hash
from app.logging_config import get_logger
from app.models.users import CreatorProfileRequest, CreatorType, User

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
    async def list_requests(
        session: AsyncSession,
        status: CreatorProfileRequestStatus = CreatorProfileRequestStatus.PENDING,
        limit: int = 50,
        offset: int = 0,
    ) -> list[CreatorProfileRequest]:
        return await get_requests(session=session, status=status, limit=limit, offset=offset)

    @staticmethod
    async def get_request(
        session: AsyncSession, request_id: UUID, *, for_update: bool = False,
    ) -> CreatorProfileRequest:
        request = await get_request_by_id(
            session=session, request_id=request_id, for_update=for_update,
        )
        if request is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Request not found")
        return request

    @staticmethod
    async def reject_request(
        session: AsyncSession,
        request_id: UUID,
        admin_user: User,
        rejection_reason: str,
    ) -> CreatorProfileRequest:
        reason = rejection_reason.strip()
        if not reason or len(reason) > 2000:
            raise HTTPException(status_code=422, detail="Rejection reason must contain 1 to 2000 characters")
        try:
            request = await CreatorRequestService.get_request(
                session=session, request_id=request_id, for_update=True,
            )
            if request.status != CreatorProfileRequestStatus.PENDING:
                raise HTTPException(status_code=409, detail=f"Request already {request.status.value}")
            request = await update_request_status(
                session=session, request_id=request_id,
                status=CreatorProfileRequestStatus.REJECTED,
                processed_by=admin_user.id, rejection_reason=reason,
            )
            await session.commit()
            await session.refresh(request)
            return request
        except Exception:
            await session.rollback()
            raise
    
    @staticmethod
    async def submit_creator_request(
        session: AsyncSession,
        creator_in: CreatorProfileRegister,
        kafka_producer: KafkaProducerService | None = None,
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
        
        producer = kafka_producer or _kafka.kafka_producer
        events = (
            (TOPIC_CREATOR_PROFILE_REQUESTS, CreatorProfileRequestMessage(
                request_id=request_id, name=request.name, email=request.email,
                bio=request.bio, type=request.type, timestamp=request.created_at,
            )),
            (TOPIC_ADMIN_NOTIFICATIONS, AdminNotificationMessage(
                request_id=request_id, email=request.email,
                message=f"New creator profile request from {request.email}",
            )),
        )
        # PostgreSQL is already committed. A notification outage must not turn
        # an accepted application into an API failure and encourage resubmission.
        for topic, event in events:
            try:
                delivered = producer is not None and await producer.send(
                    topic=topic, key=str(request_id).encode("utf-8"), value=event.to_bytes(),
                )
                if not delivered:
                    logger.warning("creator_request_kafka_delivery_unconfirmed", extra={
                        "request_id": str(request_id), "topic": topic,
                    })
            except Exception:
                logger.exception("creator_request_kafka_publish_failed", extra={
                    "request_id": str(request_id), "topic": topic,
                })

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
