"""Upload validation shared by endpoints that accept image bytes.

Checks shape and content before any expensive work. The multipart parser has
already spooled the request to a temp file by the time a route runs, but these
checks keep an oversized or non-image body out of memory and out of the models.
"""

from io import BytesIO

from fastapi import HTTPException, UploadFile, status
from PIL import Image, UnidentifiedImageError

from config import MAX_UPLOAD_BYTES

ALLOWED_CONTENT_TYPES = frozenset({"image/jpeg", "image/png", "image/webp", "image/gif"})


def _too_large() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
        detail=f"Image is too large (max {MAX_UPLOAD_BYTES // (1024 * 1024)} MB).",
    )


async def read_validated_image(file: UploadFile) -> bytes:
    """Return image bytes, rejecting wrong type, oversized, empty or invalid files."""
    content_type = (file.content_type or "").split(";", 1)[0].strip().lower()
    if content_type not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Unsupported file type. Upload a JPEG, PNG, WebP or GIF image.",
        )

    # Starlette sets size while parsing; fall back to a bounded read when absent.
    size = getattr(file, "size", None)
    if size is not None and size > MAX_UPLOAD_BYTES:
        raise _too_large()

    contents = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(contents) > MAX_UPLOAD_BYTES:
        raise _too_large()
    if not contents:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="The uploaded image is empty.",
        )

    try:
        with Image.open(BytesIO(contents)) as image:
            image.verify()
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="The file is not a valid image.",
        ) from exc

    return contents
