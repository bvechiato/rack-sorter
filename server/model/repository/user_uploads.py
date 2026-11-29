import logging

import numpy as np

from dtos import UserUpload

from .db import db_connection

logger = logging.getLogger(__name__)


def get_upload_by_id(upload_id: int) -> UserUpload:
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, image_path FROM user_uploads WHERE id = ?", (upload_id,))
        result = cursor.fetchone()

    if not result:
        raise FileNotFoundError(f"No database entry found for upload ID: {upload_id}")

    return UserUpload.from_row(result)


def get_embedding_by_upload_id(upload_id: int):
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT embedding FROM user_uploads WHERE id = ?", (upload_id,))
        result = cursor.fetchone()

    if not result or result[0] is None:
        raise ValueError(f"No embedding found for upload ID: {upload_id}")

    return np.frombuffer(result[0], dtype=np.float32).tolist()


def insert_embedding_for_upload(upload_id: int, embedding: list[float]):
    embedding_bytes = np.asarray(embedding, dtype=np.float32).tobytes()
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE user_uploads SET embedding = ? WHERE id = ?",
            (embedding_bytes, upload_id),
        )


def insert_user_upload(image_path: str | None, embedding: list[float], clip_embedding: list[float]) -> int:
    """Create an upload row with both anchor vectors; image_path is optional."""
    dino_bytes = np.asarray(embedding, dtype=np.float32).tobytes()
    clip_bytes = np.asarray(clip_embedding, dtype=np.float32).tobytes()
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO user_uploads (image_path, embedding, clip_embedding)
            VALUES (?, ?, ?)
            """,
            (image_path, dino_bytes, clip_bytes),
        )
        return cursor.lastrowid


def set_search_by_image_id(upload_id: int, image_id: str) -> None:
    """Store the Vinted query-image id produced during /analyze."""
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE user_uploads SET search_by_image_id = ? WHERE id = ?",
            (image_id, upload_id),
        )


def get_search_by_image_id(upload_id: int) -> str | None:
    """Return the stored Vinted image id, or None when the upload has none."""
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT search_by_image_id FROM user_uploads WHERE id = ?", (upload_id,))
        result = cursor.fetchone()
    return result[0] if result else None


def get_clip_embedding_by_upload_id(upload_id: int):
    """Return the stored FashionCLIP anchor as a 512-d float32 array, or None."""
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT clip_embedding FROM user_uploads WHERE id = ?", (upload_id,))
        result = cursor.fetchone()

    if not result or result[0] is None:
        return None
    return np.frombuffer(result[0], dtype=np.float32)
