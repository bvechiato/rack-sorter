import logging
import os

from dtos import SearchItem
from model.repository.constants import UPLOADS_PATH
from model.repository.query import get_query_by_upload_id
from model.repository.retention import prune_expired_data
from model.repository.search_items import get_items_by_query_id
from model.repository.user_uploads import get_upload_by_id

__all__ = [
    "get_results_by_query_id",
    "get_results_by_upload_id",
    "get_upload_bytes_by_id",
    "prune_expired_data",
]

logger = logging.getLogger(__name__)


def get_upload_bytes_by_id(upload_id: int) -> bytes:
    upload = get_upload_by_id(upload_id)
    filename = upload.image_path
    full_path = os.path.join(UPLOADS_PATH, filename)

    if not os.path.exists(full_path):
        raise FileNotFoundError(f"Image file missing from disk: {full_path}")

    with open(full_path, "rb") as file:
        return file.read()


def get_results_by_query_id(query_id: int) -> list[SearchItem]:
    logger.info("Loading results for query %s", query_id)
    return get_items_by_query_id(query_id)


def get_results_by_upload_id(upload_id: int) -> list[SearchItem]:
    query_dto = get_query_by_upload_id(upload_id)

    query_id = query_dto.id
    logger.info(f"Resolving upload {upload_id} -> query {query_id}")
    return get_results_by_query_id(query_id)
