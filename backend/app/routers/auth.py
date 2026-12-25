from datetime import datetime, timedelta, timezone
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from passlib.context import CryptContext
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models.user import User
from app.schemas.auth import LoginRequest, RegisterRequest
from app.services.oauth_service import get_redis_client
from app.services.rate_limit import rate_limit_auth

router = APIRouter(prefix="/auth", tags=["Auth"])

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
security = HTTPBearer(auto_error=False)

ACCESS_COOKIE_NAME = "access_token"
REFRESH_COOKIE_NAME = "refresh_token"


def hash_password(password: str):
    return pwd_context.hash(password)


def verify_password(password, hashed):
    return pwd_context.verify(password, hashed)


def create_access_token(user_id: int) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "jti": uuid.uuid4().hex,
        "type": "access",
        "exp": now + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm="HS256")


def create_refresh_token(user_id: int, family_id: str | None = None) -> tuple[str, str, str]:
    now = datetime.now(timezone.utc)
    fid = family_id or uuid.uuid4().hex
    jti = uuid.uuid4().hex
    payload = {
        "sub": str(user_id),
        "jti": jti,
        "family_id": fid,
        "type": "refresh",
        "exp": now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
    }
    token = jwt.encode(payload, settings.SECRET_KEY, algorithm="HS256")
    return token, fid, jti


def _set_auth_cookies(response: Response, access_token: str, refresh_token: str) -> None:
    response.set_cookie(
        key=ACCESS_COOKIE_NAME,
        value=access_token,
        httponly=True,
        samesite="lax",
        secure=settings.COOKIE_SECURE,
        path="/",
        max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=refresh_token,
        httponly=True,
        samesite="lax",
        secure=settings.COOKIE_SECURE,
        path="/",
        max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400,
    )


def _clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(key=ACCESS_COOKIE_NAME, path="/")
    response.delete_cookie(key=REFRESH_COOKIE_NAME, path="/")


@router.post("/register", dependencies=[Depends(rate_limit_auth)])
def register(data: RegisterRequest, db: Session = Depends(get_db)):
    if db.query(User).filter(User.email == data.email).first():
        raise HTTPException(status_code=400, detail="Email already exists")

    user = User(email=data.email, password_hash=hash_password(data.password))
    db.add(user)
    db.commit()
    return {"message": "User registered"}


@router.post("/login", dependencies=[Depends(rate_limit_auth)])
def login(data: LoginRequest, response: Response, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == data.email).first()
    if not user or not verify_password(data.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid credentials")

    access_token = create_access_token(user.id)
    refresh_token, family_id, refresh_jti = create_refresh_token(user.id)

    get_redis_client().setex(
        f"auth:refresh_family:{family_id}",
        settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400,
        refresh_jti,
    )
    _set_auth_cookies(response, access_token, refresh_token)

    return {
        "user": {"id": user.id, "email": user.email},
        "access_token": access_token,
        "token_type": "bearer",
    }


@router.post("/refresh")
def refresh_tokens(request: Request, response: Response, db: Session = Depends(get_db)):
    raw_refresh = request.cookies.get(REFRESH_COOKIE_NAME)
    if not raw_refresh:
        raise HTTPException(status_code=401, detail="Refresh token missing")

    try:
        payload = jwt.decode(raw_refresh, settings.SECRET_KEY, algorithms=["HS256"])
        if payload.get("type") != "refresh":
            raise HTTPException(status_code=401, detail="Invalid refresh token")
        user_id = int(payload["sub"])
        family_id = payload["family_id"]
        token_jti = payload["jti"]
    except (JWTError, KeyError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token")

    redis_client = get_redis_client()
    family_key = f"auth:refresh_family:{family_id}"
    stored_jti = redis_client.get(family_key)

    if not stored_jti or stored_jti != token_jti:
        # Token reuse or revoked family detected -> revoke entire family
        redis_client.delete(family_key)
        _clear_auth_cookies(response)
        raise HTTPException(status_code=401, detail="Refresh token revoked")

    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        redis_client.delete(family_key)
        raise HTTPException(status_code=401, detail="User not found")

    new_access = create_access_token(user.id)
    new_refresh, _, new_jti = create_refresh_token(user.id, family_id=family_id)
    redis_client.setex(
        family_key,
        settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400,
        new_jti,
    )
    _set_auth_cookies(response, new_access, new_refresh)
    return {"status": "refreshed"}


@router.post("/logout")
def logout(request: Request, response: Response):
    redis_client = get_redis_client()

    raw_refresh = request.cookies.get(REFRESH_COOKIE_NAME)
    if raw_refresh:
        try:
            payload = jwt.decode(raw_refresh, settings.SECRET_KEY, algorithms=["HS256"])
            family_id = payload.get("family_id")
            if family_id:
                redis_client.delete(f"auth:refresh_family:{family_id}")
        except JWTError:
            pass

    raw_access = request.cookies.get(ACCESS_COOKIE_NAME)
    if not raw_access:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            raw_access = auth_header[7:].strip()

    if raw_access:
        try:
            payload = jwt.decode(raw_access, settings.SECRET_KEY, algorithms=["HS256"])
            jti = payload.get("jti")
            if jti:
                redis_client.setex(
                    f"auth:revoked_access:{jti}",
                    settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
                    "1",
                )
        except JWTError:
            pass

    _clear_auth_cookies(response)
    return {"status": "logged out"}


def get_current_user(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(security),
    db: Session = Depends(get_db),
):
    token = creds.credentials if creds else request.cookies.get(ACCESS_COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")

    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=["HS256"])
        user_id = int(payload["sub"])
        jti = payload.get("jti")
    except (JWTError, KeyError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid token")

    if jti and get_redis_client().get(f"auth:revoked_access:{jti}"):
        raise HTTPException(status_code=401, detail="Token has been revoked")

    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=401, detail="User not found")

    return user


@router.get("/me")
def get_me(user: User = Depends(get_current_user)):
    return {"id": user.id, "email": user.email}
