"""The reference photo's DINO embedding, shared with candidate scoring."""

import io

import numpy as np
from PIL import Image

from config import SAVE_UPLOAD_IMAGES
from model.repository.user_uploads import get_embedding_by_upload_id, insert_embedding_for_upload
from service.ml import dino_backend
from service.session.repository import get_upload_bytes_by_id


def load_anchor_array(upload_id: int) -> np.ndarray:
    """Load the stored anchor vector, falling back to the image file in local dev."""
    try:
        anchor_features = get_embedding_by_upload_id(upload_id)
        if anchor_features is None:
            raise ValueError("missing anchor embedding")
    except Exception:
        if not SAVE_UPLOAD_IMAGES:
            raise
        vector = process_and_normalise(get_upload_bytes_by_id(upload_id))
        insert_embedding_for_upload(upload_id, vector.squeeze().numpy().tolist())
        anchor_features = vector
    arr = anchor_features.numpy() if hasattr(anchor_features, "numpy") else np.asarray(anchor_features, dtype=float)
    return arr.reshape(1, -1)


def process_and_normalise(image_bytes) -> np.ndarray:
    """Greyscale DINOv2 vector for one image, using the configured runtime."""
    payload = image_bytes.getvalue() if hasattr(image_bytes, "getvalue") else image_bytes
    image = Image.open(io.BytesIO(payload)).convert("L").convert("RGB")
    inputs = dino_backend.get_dino_processor()(images=image, return_tensors="pt")
    features = dino_backend.forward(inputs)
    return features / features.norm(dim=-1, keepdim=True)
