"""Orchestration for /analyze: analyse the upload, persist vectors, prepare native seed."""

import logging

from service.eval_db import save_user_upload
from service.session.seed_flow import prepare_native_seed
from service.timing import timed

logger = logging.getLogger(__name__)


def analyze_upload(contents: bytes, content_type: str) -> tuple[int, dict]:
    """Return the new upload id and its analysis payload."""
    # Local import keeps ML backend wiring out of module import time.
    from service.ml.ml_backend.ml_backend import get_ml_backend

    backend = get_ml_backend()
    with timed(logger, "analyze total"):
        analysis_payload, dino_embedding, clip_embedding = backend.analyze_anchor(contents)
        upload_id = save_user_upload(contents, analysis_payload, dino_embedding, clip_embedding)
        prepare_native_seed(upload_id, contents, content_type)
    return upload_id, analysis_payload
