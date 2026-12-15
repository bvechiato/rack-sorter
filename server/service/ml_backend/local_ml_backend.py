"""In-process local ML backend (DINOv2 ONNX/PyTorch + FashionCLIP).

`service.rank` and `service.identifier` are imported lazily inside methods so
importing this module never loads `torch`, `transformers`, or `onnxruntime`.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable

import numpy as np

from dtos import SearchItem
from service.timing import timed

logger = logging.getLogger(__name__)


class LocalMLBackend:
    """In-process DINOv2 (ONNX/PyTorch) and FashionCLIP inference."""

    supports_prewarm: bool = False

    def analyze_anchor(self, image_bytes: bytes) -> tuple[dict, list[float], list[float]]:
        with timed(logger, "analyze clip_tags"):
            analysis_payload = self.extract_tags(image_bytes)
        dino_embedding = self.embed_dino_anchor(image_bytes)
        clip_embedding = self.embed_clip_anchor(image_bytes)
        return analysis_payload, dino_embedding, clip_embedding

    def extract_tags(self, image_bytes: bytes) -> dict:
        from service import identifier

        return identifier.extract_tags_from_image(image_bytes)

    def embed_dino_anchor(self, image_bytes: bytes) -> list[float]:
        from service import rank

        return rank.process_and_normalise(image_bytes).squeeze().numpy().tolist()

    def embed_clip_anchor(self, image_bytes: bytes) -> list[float]:
        from service import identifier

        return identifier.get_single_clip_embedding(image_bytes).tolist()

    def rank_pool(
        self,
        scraped_items: Iterable[SearchItem],
        upload_id: int | None = None,
        keyword_mode: bool = False,
    ) -> list[SearchItem]:
        from service import rank

        return rank.process_and_rank_pool(scraped_items, upload_id=upload_id, keyword_mode=keyword_mode)

    def embed_clip_items(self, items: list[SearchItem]) -> list[list[float] | None]:
        from service import rank

        if not items:
            return []
        downloaded = rank._download_images(items)
        if not downloaded:
            return [None] * len(items)
        downloaded_items = [item for item, _blob in downloaded]
        rank._run_clip(downloaded_items, downloaded)
        by_id = {id(item): item.clip_embedding for item in downloaded_items}
        return [by_id.get(id(item)) for item in items]

    def get_text_embeddings(self, texts: list[str]) -> np.ndarray:
        from service import identifier

        return identifier.get_text_embeddings(texts)

    def ping(self) -> None:
        return None

    def warm(self) -> None:
        from service import identifier, rank

        rank.warm_dino()
        identifier.get_clip_model()
        identifier.get_concept_embeddings()
