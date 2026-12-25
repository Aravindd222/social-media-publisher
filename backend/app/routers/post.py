from datetime import datetime, timezone

from fastapi import APIRouter, Body, Depends, File, HTTPException, Query, Response, UploadFile
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.post import Post
from app.routers.auth import get_current_user
from app.schemas.post import PublishRequest, ResolvePostRequest, RetryPostRequest
from app.services.media_service import save_media
from app.tasks.instagram import publish_instagram_task
from app.tasks.linkedin import publish_linkedin_task

router = APIRouter(prefix="/posts", tags=["Posts"])

ACTIVE_SCHEDULED_STATUSES = ("scheduled", "queued", "publishing", "retrying")


@router.post("/", deprecated=True)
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


@router.post("/upload", deprecated=True)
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
    response: Response,
    status: str | None = Query(None),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    query = db.query(Post).filter(Post.user_id == user.id)

    if status:
        if status == "scheduled":
            query = query.filter(Post.status.in_(ACTIVE_SCHEDULED_STATUSES))
        else:
            query = query.filter(Post.status == status)

    total = query.count()
    response.headers["X-Total-Count"] = str(total)
    return (
        query.order_by(Post.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )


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
        "retry_count": post.retry_count,
        "next_retry_at": post.next_retry_at,
        "error_message": post.error_message,
        "external_post_id": post.external_post_id,
        "published_at": post.published_at,
        "created_at": post.created_at,
    }


@router.post("/{post_id}/retry")
def retry_failed_post(
    post_id: int,
    data: RetryPostRequest = Body(default_factory=RetryPostRequest),
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    post = (
        db.query(Post)
        .filter(Post.id == post_id, Post.user_id == user.id)
        .first()
    )
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")

    if post.status in ("published", "publishing", "queued"):
        raise HTTPException(
            status_code=409,
            detail=f"Cannot retry post in '{post.status}' state",
        )
    if post.status != "failed":
        raise HTTPException(status_code=400, detail="Only failed posts can be retried")

    err_lower = (post.error_message or "").lower()
    is_ambiguous = "outcome unknown" in err_lower or "read timeout" in err_lower
    if is_ambiguous and not data.confirm_not_published:
        raise HTTPException(
            status_code=409,
            detail="Previous publish outcome was ambiguous; pass confirm_not_published=true to retry",
        )

    now = datetime.now(timezone.utc)
    post.status = "queued"
    post.retry_count = 0
    post.next_retry_at = None
    post.error_message = None
    post.locked_at = now
    db.commit()

    if post.platform == "linkedin":
        publish_linkedin_task.delay(post.id)
    elif post.platform == "instagram":
        publish_instagram_task.delay(post.id)
    else:
        raise HTTPException(status_code=400, detail="Unsupported platform")

    return {"id": post.id, "status": "queued"}


@router.post("/{post_id}/resolve")
def resolve_post(
    post_id: int,
    data: ResolvePostRequest,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    post = (
        db.query(Post)
        .filter(Post.id == post_id, Post.user_id == user.id)
        .first()
    )
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")

    if post.status not in ("publishing", "failed"):
        raise HTTPException(
            status_code=409,
            detail=f"Cannot resolve post in '{post.status}' state",
        )

    now = datetime.now(timezone.utc)
    if data.action == "mark_published":
        post.status = "published"
        post.published_at = post.published_at or now
        if data.external_post_id is not None:
            post.external_post_id = data.external_post_id
        post.error_message = None
    else:
        post.status = "failed"
        if data.note:
            post.error_message = data.note

    post.locked_at = None
    db.commit()

    return {"id": post.id, "status": post.status}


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
