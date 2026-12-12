from fastapi import APIRouter, Depends, HTTPException, Request, Response
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from app.core import deps
from app.core.rate_limit import ClientRateLimiter
from app.schemas.feedback import FeedbackCreate
from app.services.feedback import create_feedback
from app.models.user import User
from app.schemas.response import ApiResponse

router = APIRouter()
guest_feedback_limiter = ClientRateLimiter(times=5, minutes=1)


async def limit_guest_feedback(
    request: Request,
    response: Response,
    current_user: User | None = Depends(deps.get_optional_current_user),
):
    if current_user is None:
        try:
            await guest_feedback_limiter(request, response)
        except RedisError as exc:
            raise HTTPException(status_code=503, detail="Rate limiting service is unavailable") from exc


@router.post(
    "/",
    response_model=ApiResponse,
    dependencies=[Depends(limit_guest_feedback)],
    openapi_extra={"security": [{}]},
)
def submit_feedback(
    request: Request,
    feedback: FeedbackCreate,
    db: Session = Depends(deps.get_db),
    current_user: User | None = Depends(deps.get_optional_current_user)
):
    """Submit feedback as a guest or a signed-in user."""
    client_ip = request.client.host if request.client else None
    try:
        create_feedback(
            db=db,
            feedback=feedback,
            ip_address=client_ip,
            user_id=current_user.id if current_user else None,
        )
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail="Failed to submit feedback") from exc
    return ApiResponse()
