"""Orchestration for /analyze: analyse the upload, persist vectors, prepare native seed."""

import logging

from service.eval_db import save_user_upload
from service.seed_flow import prepare_native_seed
from service.timing import timed

logger = logging.getLogger(__name__)


def analyze_upload(contents: bytes, content_type: str) -> tuple[int, dict]:
    """Return the new upload id and its analysis payload."""
    # Local imports keep model loading out of module import time.
    from service.identifier import extract_tags_from_image, get_single_clip_embedding
    from service.rank import process_and_normalise

    with timed(logger, "analyze total"):
        with timed(logger, "analyze clip_tags"):
            analysis_payload = extract_tags_from_image(contents)
        dino_embedding = process_and_normalise(contents).squeeze().numpy().tolist()
        clip_embedding = get_single_clip_embedding(contents).tolist()
        upload_id = save_user_upload(contents, analysis_payload, dino_embedding, clip_embedding)
        prepare_native_seed(upload_id, contents, content_type)
    return upload_id, analysis_payload
