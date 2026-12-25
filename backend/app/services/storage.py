from io import BytesIO

import cloudinary
import cloudinary.uploader

from app.config import settings
from app.services.media_service import validate_image_upload

cloudinary.config(
    cloud_name=settings.CLOUDINARY_CLOUD_NAME,
    api_key=settings.CLOUDINARY_API_KEY,
    api_secret=settings.CLOUDINARY_API_SECRET,
)


def save_image_and_get_url(file) -> str:
    data, _ext = validate_image_upload(file)
    result = cloudinary.uploader.upload(
        BytesIO(data),
        folder="social_publisher",
    )
    return result["secure_url"]
