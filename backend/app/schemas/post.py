from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel


class PublishRequest(BaseModel):
    platform: Literal["linkedin", "instagram"]
    content: str
    media_url: Optional[str] = None
    scheduled_at: Optional[datetime] = None


class InstagramConnectRequest(BaseModel):
    access_token: str
    ig_user_id: str

class InstagramPublishRequest(BaseModel):
    caption: str
    scheduled_at: datetime | None = None
