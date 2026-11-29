"""Orchestration for /analyze: analyse the upload, persist vectors, prepare native seed."""

from service.eval_db import save_user_upload
from service.seed_flow import prepare_native_seed


def analyze_upload(contents: bytes, content_type: str) -> tuple[int, dict]:
    """Return the new upload id and its analysis payload."""
    # Local imports keep model loading out of module import time.
    from service.identifier import extract_tags_from_image, get_single_clip_embedding
    from service.rank import process_and_normalise

    analysis_payload = extract_tags_from_image(contents)
    dino_embedding = process_and_normalise(contents).squeeze().numpy().tolist()
    clip_embedding = get_single_clip_embedding(contents).tolist()
    upload_id = save_user_upload(contents, analysis_payload, dino_embedding, clip_embedding)

    # Native upload is best-effort: analysis must not fail because of Vinted.
    prepare_native_seed(upload_id, contents, content_type)
    return upload_id, analysis_payload
