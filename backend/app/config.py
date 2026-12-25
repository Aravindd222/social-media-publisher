from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    DATABASE_URL: str
    SECRET_KEY: str
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    COOKIE_SECURE: bool = False
    TOKEN_ENCRYPTION_KEY: str

    CORS_ORIGINS: str = "http://localhost:5173,https://social-frontend-q0te.onrender.com"

    LINKEDIN_CLIENT_ID: Optional[str] = None
    LINKEDIN_CLIENT_SECRET: Optional[str] = None
    BACKEND_URL: str
    FRONTEND_URL: str
    CLOUDINARY_CLOUD_NAME: str
    CLOUDINARY_API_KEY: str
    CLOUDINARY_API_SECRET: str

    REDIS_BROKER_URL: str

    DISPATCH_POLL_INTERVAL_SECONDS: int = 15
    DISPATCH_BATCH_SIZE: int = 50
    DISPATCH_LEASE_TIMEOUT_SECONDS: int = 300
    RETRY_BACKOFF_BASE_SECONDS: int = 30
    RETRY_BACKOFF_MAX_SECONDS: int = 900

    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_AUTH_LIMIT: int = 10
    RATE_LIMIT_PUBLISH_LIMIT: int = 30
    RATE_LIMIT_WINDOW_SECONDS: int = 60
    TRUST_PROXY_HEADERS: bool = False
    MAX_UPLOAD_BYTES: int = 10 * 1024 * 1024

    LOG_LEVEL: str = "INFO"
    LOG_FORMAT: str = "json"
    METRICS_ENABLED: bool = True
    WORKER_METRICS_PORT: int = 9101
    STALE_PUBLISHING_MINUTES: int = 15
    HEALTHCHECK_TIMEOUT_SECONDS: int = 2

    @property
    def LINKEDIN_REDIRECT_URI(self) -> str:
        return f"{self.BACKEND_URL}/social/callback/linkedin"

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]

    model_config = SettingsConfigDict(env_file=".env", extra="forbid")


settings = Settings()
