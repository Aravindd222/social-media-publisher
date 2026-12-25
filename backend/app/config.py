from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    DATABASE_URL: str
    SECRET_KEY: str
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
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

    @property
    def LINKEDIN_REDIRECT_URI(self) -> str:
        return f"{self.BACKEND_URL}/social/callback/linkedin"

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]

    model_config = SettingsConfigDict(env_file=".env", extra="forbid")


settings = Settings()
