from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.post import Post
from app.routers.auth import get_current_user
from app.schemas.post import PublishRequest
from app.services.media_service import save_media

router = APIRouter(prefix="/posts", tags=["Posts"])

ACTIVE_SCHEDULED_STATUSES = ("scheduled", "queued", "publishing", "retrying")


@router.post("/")
def create_post(
    data: PublishRequest,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    post = Post(
        user_id=user.id,
        platform=data.platform,
        content=data.content,
        scheduled_at=data.scheduled_at,
        media_url=data.media_url,
    )

    post.status = "scheduled" if data.scheduled_at else "published"
    db.add(post)
    db.commit()
    return {"message": "Post created", "post_id": post.id}


@router.delete("/{post_id}")
def cancel_scheduled_post(
    post_id: int,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    post = (
        db.query(Post)
        .filter(
            Post.id == post_id,
            Post.user_id == user.id,
        )
        .first()
    )

    if not post:
        raise HTTPException(status_code=404, detail="Post not found")

    if post.status in ("publishing", "published"):
        raise HTTPException(
            status_code=409,
            detail=f"Cannot cancel post in '{post.status}' state",
        )

    if post.status not in ("scheduled", "retrying"):
        raise HTTPException(
            status_code=400,
            detail="Only scheduled or retrying posts can be cancelled",
        )

    updated = (
        db.query(Post)
        .filter(
            Post.id == post_id,
            Post.user_id == user.id,
            Post.status.in_(["scheduled", "retrying"]),
        )
        .update({"status": "cancelled", "locked_at": None}, synchronize_session=False)
    )
    db.commit()

    if updated == 0:
        raise HTTPException(status_code=409, detail="Post state changed concurrently")

    return {"status": "cancelled"}


@router.post("/upload")
def upload_media(
    file: UploadFile = File(...),
    user=Depends(get_current_user),
):
    url = save_media(file)
    return {"media_url": url}


@router.get("/summary")
def get_dashboard_summary(
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    base_query = db.query(Post).filter(Post.user_id == user.id)

    total = base_query.count()
    scheduled = base_query.filter(Post.status.in_(ACTIVE_SCHEDULED_STATUSES)).count()
    published = base_query.filter(Post.status == "published").count()
    failed = base_query.filter(Post.status == "failed").count()

    recent = base_query.order_by(Post.created_at.desc()).limit(5).all()

    return {
        "total": total,
        "scheduled": scheduled,
        "published": published,
        "failed": failed,
        "recent": recent,
    }


@router.get("/me")
def get_my_posts(
    status: str | None = Query(None),
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    query = db.query(Post).filter(Post.user_id == user.id)

    if status:
        if status == "scheduled":
            query = query.filter(Post.status.in_(ACTIVE_SCHEDULED_STATUSES))
        else:
            query = query.filter(Post.status == status)

    return query.order_by(Post.created_at.desc()).all()


@router.get("/{post_id}")
def get_post(
    post_id: int,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    post = (
        db.query(Post)
        .filter(
            Post.id == post_id,
            Post.user_id == user.id,
        )
        .first()
    )

    if not post:
        raise HTTPException(status_code=404, detail="Post not found")

    return {
        "id": post.id,
        "content": post.content,
        "media_url": post.media_url,
        "scheduled_at": post.scheduled_at,
        "platform": post.platform,
        "status": post.status,
    }


@router.get("/")
def list_all_posts(
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    return (
        db.query(Post)
        .filter(Post.user_id == user.id)
        .order_by(Post.created_at.desc())
        .all()
    )
