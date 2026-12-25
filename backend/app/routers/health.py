from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import get_db
from app.services.oauth_service import get_redis_client

router = APIRouter(tags=["Health"])


@router.get("/")
def health_check():
    return {"status": "ok"}


@router.get("/health/live")
def health_live():
    return {"status": "ok"}


@router.get("/health/ready")
def health_ready(db: Session = Depends(get_db)):
    checks: dict[str, str] = {"database": "ok", "redis": "ok"}
    healthy = True

    try:
        db.execute(text("SELECT 1"))
    except Exception:
        checks["database"] = "error"
        healthy = False

    try:
        redis_client = get_redis_client()
        if not redis_client.ping():
            checks["redis"] = "error"
            healthy = False
    except Exception:
        checks["redis"] = "error"
        healthy = False

    if not healthy:
        return JSONResponse(
            status_code=503,
            content={"status": "degraded", "checks": checks},
        )
    return {"status": "ok", "checks": checks}
