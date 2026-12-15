"""FashionCLIP embedding of scraped candidates from downloaded image bytes."""

import io
import logging

import torch
from PIL import Image

from service.ml import identifier

logger = logging.getLogger(__name__)

CLIP_BATCH_SIZE = 16


def embed_clip_items(items, downloaded) -> None:
    """Set `clip_embedding` on candidates from downloaded bytes, skipping corrupt images."""
    by_item = {item: blob for item, blob in downloaded}
    proc = identifier.get_clip_processor()
    clip_model = identifier.get_clip_model()
    for start in range(0, len(items), CLIP_BATCH_SIZE):
        batch_items = items[start : start + CLIP_BATCH_SIZE]
        valid_batch = []
        images = []
        for item in batch_items:
            blob = by_item[item]
            try:
                images.append(Image.open(io.BytesIO(blob)).convert("RGB"))
                valid_batch.append(item)
            except Exception as e:
                logger.warning("Skipping corrupt image during CLIP decode for %s: %s", item.url, e)
        if not images:
            continue
        try:
            inputs = proc(images=images, return_tensors="pt")
            with torch.inference_mode():
                features = clip_model.get_image_features(**inputs)
                features = features / features.norm(dim=-1, keepdim=True)
            for i, item in enumerate(valid_batch):
                item.clip_embedding = features[i].squeeze().numpy().tolist()
        except Exception as e:
            logger.warning("CLIP batch failed: %s", e)
