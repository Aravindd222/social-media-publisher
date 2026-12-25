from pathlib import Path
import uuid

from fastapi import HTTPException, UploadFile

from app.config import settings

UPLOAD_DIR = Path("uploads")
ALLOWED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
ALLOWED_IMAGE_MIME_TYPES = {"image/jpeg", "image/png", "image/webp"}


def _has_valid_image_magic_bytes(data: bytes, ext: str) -> bool:
    if ext in (".jpg", ".jpeg"):
        return data.startswith(b"\xff\xd8\xff")
    if ext == ".png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if ext == ".webp":
        return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    return False


def validate_image_upload(file: UploadFile) -> tuple[bytes, str]:
    """Validate image extension, MIME type, magic bytes, and max size. Returns (data, ext)."""
    safe_name = Path(file.filename or "").name
    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file extension '{ext}'. Allowed: {sorted(ALLOWED_IMAGE_EXTENSIONS)}",
        )

    if file.content_type and file.content_type.lower() not in ALLOWED_IMAGE_MIME_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported content type '{file.content_type}'",
        )

    file.file.seek(0)
    data = file.file.read(settings.MAX_UPLOAD_BYTES + 1)
    file.file.seek(0)

    if len(data) > settings.MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"File exceeds maximum size of {settings.MAX_UPLOAD_BYTES} bytes",
        )

    if not _has_valid_image_magic_bytes(data, ext):
        raise HTTPException(
            status_code=400,
            detail="File content does not match allowed image format",
        )

    return data, ext


def save_media(file: UploadFile) -> str:
    data, ext = validate_image_upload(file)
    upload_root = UPLOAD_DIR.resolve()
    upload_root.mkdir(parents=True, exist_ok=True)

    dest = (upload_root / f"{uuid.uuid4().hex}{ext}").resolve()
    if dest.parent != upload_root:
        raise HTTPException(status_code=400, detail="Invalid upload destination")

    with open(dest, "wb") as f:
        f.write(data)
    return str(dest)
