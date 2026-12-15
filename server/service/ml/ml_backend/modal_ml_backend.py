"""Remote Modal serverless GPU ML backend (`modal_ml/app.py`)."""

from __future__ import annotations

import io
import logging
import threading
from collections.abc import Iterable

import numpy as np
from PIL import Image
from sklearn.metrics.pairwise import cosine_similarity

import config
from dtos import SearchItem
from model.repository.user_uploads import get_embedding_by_upload_id, insert_embedding_for_upload
from service.ml import ml_client
from service.search.scoring import DINO_DIM
from service.session.repository import get_upload_bytes_by_id
from service.static.CONSTANTS import CANDIDATE_TAGS, CATEGORY_HIERARCHY, COLOUR_MAP
from service.timing import timed

logger = logging.getLogger(__name__)

_MAX_TEXT_CACHE_ENTRIES = 512
_CONCEPT_VOCABULARY = list(dict.fromkeys(CANDIDATE_TAGS))


def _pil_to_png_bytes(image: Image.Image) -> bytes:
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def _softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - np.max(logits)
    exps = np.exp(shifted)
    return exps / np.sum(exps)


class ModalMLBackend:
    """Remote stateless GPU inference via Modal (`modal_ml/app.py`)."""

    supports_prewarm: bool = True

    def __init__(self) -> None:
        self._text_cache: dict[tuple[str, ...], np.ndarray] = {}
        self._text_cache_lock = threading.Lock()

    def _classify_vector(self, image_vec: np.ndarray, candidate_tags: list[str], limit: int = 5) -> dict:
        unique_tags = list(dict.fromkeys(candidate_tags))
        text_features = self.get_text_embeddings(unique_tags)
        scale = ml_client.get_modal_clip_logit_scale()
        logits = (image_vec.reshape(1, -1) @ text_features.T * scale)[0]
        probs = _softmax(logits)

        sorted_pairs = sorted(zip(unique_tags, probs, strict=False), key=lambda x: x[1], reverse=True)
        filtered_pairs = [pair for pair in sorted_pairs if pair[1] >= 0.1]
        final_tags = filtered_pairs[:limit]
        return {
            "archetype": final_tags[0][0] if final_tags else sorted_pairs[0][0],
            "classified_tags": [pair[0] for pair in final_tags],
        }

    def _extract_tags_and_rgb_vector(self, image_bytes: bytes) -> tuple[dict, list[float]]:
        image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        image_greyscale = image.convert("L")

        # Single batched Modal call for both RGB and greyscale image embeddings.
        vectors = ml_client.embed_clip_image_bytes(
            [_pil_to_png_bytes(image), _pil_to_png_bytes(image_greyscale)],
            greyscale=False,
        )
        if len(vectors) != 2 or vectors[0] is None or vectors[1] is None:
            raise RuntimeError("Modal CLIP failed to embed anchor image")
        rgb_list = vectors[0]
        rgb_vec = np.asarray(rgb_list, dtype=np.float32)
        grey_vec = np.asarray(vectors[1], dtype=np.float32)

        major_cat = self._classify_vector(rgb_vec, list(CATEGORY_HIERARCHY.keys()), limit=1)["archetype"]
        sub_categories = CATEGORY_HIERARCHY.get(major_cat, ["All clothes"])
        suggested_category = self._classify_vector(rgb_vec, sub_categories, limit=1)
        suggested_tags = self._classify_vector(grey_vec, CANDIDATE_TAGS)
        suggested_colours = self._classify_vector(rgb_vec, list(COLOUR_MAP.keys()), limit=3)

        payload = {
            "archetype": suggested_tags["archetype"],
            "classified_tags": suggested_tags["classified_tags"],
            "colour_archetype": suggested_colours["archetype"],
            "colour_classified_tags": suggested_colours["classified_tags"],
            "category_archetype": suggested_category["archetype"],
        }
        return payload, rgb_list

    def analyze_anchor(self, image_bytes: bytes) -> tuple[dict, list[float], list[float]]:
        with timed(logger, "analyze clip_tags"):
            analysis_payload, clip_embedding = self._extract_tags_and_rgb_vector(image_bytes)
        dino_embedding = self.embed_dino_anchor(image_bytes)
        return analysis_payload, dino_embedding, clip_embedding

    def extract_tags(self, image_bytes: bytes) -> dict:
        payload, _rgb_vec = self._extract_tags_and_rgb_vector(image_bytes)
        return payload

    def embed_dino_anchor(self, image_bytes: bytes) -> list[float]:
        payload = image_bytes.getvalue() if hasattr(image_bytes, "getvalue") else image_bytes
        vectors = ml_client.embed_dino_bytes([payload], greyscale=True)
        if not vectors or vectors[0] is None:
            raise RuntimeError("Modal DINO failed to embed anchor image")
        return vectors[0]

    def embed_clip_anchor(self, image_bytes: bytes) -> list[float]:
        vectors = ml_client.embed_clip_image_bytes([image_bytes], greyscale=False)
        if not vectors or vectors[0] is None:
            raise RuntimeError("Modal CLIP failed to embed anchor image")
        return vectors[0]

    def _anchor_array(self, upload_id: int) -> np.ndarray:
        """Load (or compute via Modal) the anchor DINO embedding as a 2-D array."""
        try:
            anchor_features = get_embedding_by_upload_id(upload_id)
            if anchor_features is None:
                raise ValueError("missing anchor embedding")
        except Exception:
            if not config.SAVE_UPLOAD_IMAGES:
                raise
            anchor_bytes = get_upload_bytes_by_id(upload_id)
            anchor_features = self.embed_dino_anchor(anchor_bytes)
            insert_embedding_for_upload(upload_id, anchor_features)
        arr = anchor_features.numpy() if hasattr(anchor_features, "numpy") else np.asarray(anchor_features, dtype=float)
        return arr.reshape(1, -1)

    def rank_pool(
        self,
        scraped_items: Iterable[SearchItem],
        upload_id: int | None = None,
        keyword_mode: bool = False,
    ) -> list[SearchItem]:
        if keyword_mode:
            anchor_array = np.zeros((1, DINO_DIM), dtype=float)
        else:
            if upload_id is None:
                raise ValueError("upload_id is required when keyword_mode is False")
            with timed(logger, "rank anchor", upload_id=upload_id):
                anchor_array = self._anchor_array(upload_id)

        items = list(scraped_items)
        valid_pairs: list[tuple[SearchItem, str]] = []
        for item in items:
            if not item.image_url:
                logger.warning("Skipping item, no image URL found for item: %s", item.title)
                continue
            valid_pairs.append((item, item.image_url))

        if not valid_pairs:
            return []

        with timed(logger, "rank modal dino", items=len(valid_pairs)):
            try:
                vectors = ml_client.embed_dino_urls([url for _, url in valid_pairs], greyscale=True)
            except Exception as e:
                logger.warning("Modal DINO batch failed: %s", e)
                return []

        ranked_pool: list[SearchItem] = []
        for (item, _url), vec in zip(valid_pairs, vectors, strict=True):
            if vec is None:
                logger.warning("Skipping item, Modal DINO embedding unavailable for %s", item.url)
                continue
            arr = np.asarray(vec, dtype=np.float32)
            if arr.shape != (DINO_DIM,):
                logger.warning("Skipping item, Modal DINO unexpected shape %s for %s", arr.shape, item.url)
                continue
            item.similarity_score = float(cosine_similarity(anchor_array, arr.reshape(1, -1))[0][0])
            item.embedding = arr.tolist()
            ranked_pool.append(item)

        if keyword_mode:
            for item in ranked_pool:
                item.similarity_score = 1.0
            return ranked_pool
        ranked_pool.sort(key=lambda x: x.similarity_score if x.similarity_score is not None else 0.0, reverse=True)
        return ranked_pool

    def embed_clip_items(self, items: list[SearchItem]) -> list[list[float] | None]:
        if not items:
            return []
        return ml_client.embed_clip_image_urls([item.image_url or "" for item in items], greyscale=False)

    def get_text_embeddings(self, texts: list[str]) -> np.ndarray:
        key = tuple(texts)
        with self._text_cache_lock:
            cached = self._text_cache.get(key)
        if cached is not None:
            return cached
        vectors = ml_client.embed_clip_texts(list(texts))
        with self._text_cache_lock:
            if key not in self._text_cache and len(self._text_cache) >= _MAX_TEXT_CACHE_ENTRIES:
                self._text_cache.pop(next(iter(self._text_cache)), None)
            self._text_cache[key] = vectors
        return vectors

    def ping(self) -> None:
        ml_client.ping_modal(timeout=30.0)

    def warm(self) -> None:
        ml_client.ping_modal()
        self.get_text_embeddings(_CONCEPT_VOCABULARY)
