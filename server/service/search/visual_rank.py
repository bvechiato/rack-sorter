"""Turn a scraped candidate pool into a DINO-scored result list."""

import io
import logging
from collections.abc import Iterable

import numpy as np
from PIL import Image
from sklearn.metrics.pairwise import cosine_similarity

from dtos import SearchItem
from service.ml import dino_backend, image_fetcher
from service.search import anchor
from service.search.scoring import DINO_DIM
from service.timing import timed

logger = logging.getLogger(__name__)

CLIP_BATCH_SIZE = 16


def run_dino(downloaded, anchor_array):
    """Rank downloaded candidates by DINO cosine similarity to the anchor.

    A batch that fails any stage is dropped; the other batches still contribute results.
    """
    batches = [
        downloaded[start : start + dino_backend.BATCH_SIZE]
        for start in range(0, len(downloaded), dino_backend.BATCH_SIZE)
    ]

    def log_batch_error(e: Exception) -> None:
        logger.warning("DINO batch failed: %s", e)

    with timed(logger, "rank dino init"):
        proc = dino_backend.get_dino_processor()
        dino_backend.warm_backend()

    def decode(batch):
        valid = []
        images = []
        for item, blob in batch:
            try:
                images.append(Image.open(io.BytesIO(blob)).convert("L").convert("RGB"))
                valid.append((item, blob))
            except Exception as e:
                logger.warning("Skipping corrupt image during DINO decode for %s: %s", item.url, e)
        return (valid, images) if images else None

    with timed(logger, "rank dino decode", items=len(downloaded)):
        decoded = [pair for batch in batches if (pair := decode(batch)) is not None]

    def tensorise(images):
        try:
            return proc(images=images, return_tensors="pt")
        except Exception as e:
            log_batch_error(e)
            return None

    with timed(logger, "rank dino tensorise", batches=len(decoded)):
        prepared = [(batch, inputs) for batch, images in decoded if (inputs := tensorise(images)) is not None]

    def infer(inputs):
        try:
            return dino_backend.forward(inputs)
        except Exception as e:
            log_batch_error(e)
            return None

    with timed(logger, "rank dino forward", batches=len(prepared)):
        features = [(batch, feats) for batch, inputs in prepared if (feats := infer(inputs)) is not None]

    def normalise(feats):
        try:
            return feats / feats.norm(dim=-1, keepdim=True)
        except Exception as e:
            log_batch_error(e)
            return None

    with timed(logger, "rank dino normalise", batches=len(features)):
        normalised = [(batch, vecs) for batch, feats in features if (vecs := normalise(feats)) is not None]

    def score(batch, feats):
        scored = []
        try:
            for i, (item, _blob) in enumerate(batch):
                feat = feats[i]
                item.similarity_score = float(cosine_similarity(anchor_array, feat.reshape(1, -1))[0][0])
                item.embedding = feat.squeeze().numpy().tolist()
                scored.append(item)
        except Exception as e:
            log_batch_error(e)
        return scored

    with timed(logger, "rank dino score", items=len(downloaded)):
        successful = []
        for batch, feats in normalised:
            successful.extend(score(batch, feats))
    return successful


def process_and_rank_pool(
    scraped_items: Iterable[SearchItem], upload_id: int | None = None, keyword_mode: bool = False
) -> list[SearchItem]:
    """Rank an image search by visual similarity; keep scraped order for keyword search."""
    if keyword_mode:
        anchor_array = np.zeros((1, DINO_DIM), dtype=float)
    else:
        if upload_id is None:
            raise ValueError("upload_id is required when keyword_mode is False")
        with timed(logger, "rank anchor", upload_id=upload_id):
            anchor_array = anchor.load_anchor_array(upload_id)

    items = list(scraped_items)
    with timed(logger, "rank image_downloads", items=len(items)):
        downloaded = image_fetcher.download_images(items)
    if not downloaded:
        return []

    with timed(logger, "rank dino", items=len(downloaded)):
        ranked_pool = run_dino(downloaded, anchor_array)

    if keyword_mode:
        for item in ranked_pool:
            item.similarity_score = 1.0
        return ranked_pool
    ranked_pool.sort(key=lambda x: x.similarity_score if x.similarity_score is not None else 0.0, reverse=True)
    return ranked_pool
