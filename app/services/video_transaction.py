from sqlalchemy.orm import Session

from app.models.video import Video
from app.models.user import User
from app.schemas.video import VideoBase


def complete_video_transaction(
    db: Session,
    user: User,
    video_data: VideoBase,
    credits_cost: int = 0,
):
    """Persist a successful extraction for the authenticated user without charging credits.

    The credits_cost argument remains for call-site compatibility during rollout;
    free mode always records zero and never mutates the user's balance or ledger.
    """
    try:
        locked_user = (
            db.query(User)
            .filter(User.id == user.id)
            .populate_existing()
            .with_for_update()
            .one()
        )

        video = Video(
            original_url=video_data.url,
            title=video_data.title,
            description=video_data.description,
            thumbnail=video_data.thumbnail,
            duration=video_data.duration,
            video_id=video_data.video_id,
            platform=video_data.platform,
            author=video_data.author,
            formats=[{**f.model_dump(), 'download_headers': f.download_headers,
                      'direct_download': f.direct_download} for f in video_data.formats],
            credits_cost=0,
        )
        db.add(video)
        db.flush()
        video.users.append(locked_user)

        db.commit()
        db.refresh(video)
        return video
    except Exception:
        db.rollback()
        raise
