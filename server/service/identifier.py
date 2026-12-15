import io
import logging
import threading

import numpy as np
import torch
from PIL import Image
from transformers import CLIPModel, CLIPProcessor

from config import CLIP_MODEL_ID as MODEL_ID
from service.static.CONSTANTS import CANDIDATE_TAGS, CATEGORY_HIERARCHY, COLOUR_MAP

logger = logging.getLogger(__name__)

# Lazily loaded (on first use) so importing this module never downloads a model.
# `model`/`processor` are module globals so tests can monkeypatch them directly.
model = None
processor = None

_clip_model_lock = threading.Lock()
_clip_processor_lock = threading.Lock()
_concept_embeddings_lock = threading.Lock()
_text_embeddings_cache_lock = threading.Lock()


def get_clip_model():
    global model
    if model is None:
        with _clip_model_lock:
            if model is None:
                model = CLIPModel.from_pretrained(MODEL_ID)
                logger.debug("Initialised local CLIP model for item classification and feedback")
    return model


def get_clip_processor():
    global processor
    if processor is None:
        with _clip_processor_lock:
            if processor is None:
                processor = CLIPProcessor.from_pretrained(MODEL_ID)
    return processor


CONCEPT_VOCABULARY = list(dict.fromkeys(CANDIDATE_TAGS))

# Fixed vocabularies (tags, colours, categories) are reused on every upload. Free-text
# aesthetic phrases also pass through here, so the cache is bounded and cleared if large.
_text_embeddings_cache: dict[tuple[str, ...], np.ndarray] = {}


def get_text_embeddings(texts: list[str]) -> np.ndarray:
    """Normalised FashionCLIP text vectors, cached by the exact label tuple."""
    key = tuple(texts)
    with _text_embeddings_cache_lock:
        cached = _text_embeddings_cache.get(key)
    if cached is not None:
        return cached
    proc = get_clip_processor()
    mdl = get_clip_model()
    inputs = proc(text=list(texts), return_tensors="pt", padding=True, truncation=True)
    with torch.no_grad():
        text_features = mdl.get_text_features(**inputs)
        text_features = text_features / text_features.norm(dim=-1, keepdim=True)
    vectors = text_features.numpy()
    with _text_embeddings_cache_lock:
        if len(_text_embeddings_cache) > 512:
            _text_embeddings_cache.clear()
        _text_embeddings_cache[key] = vectors
    return vectors


def precompute_concept_embeddings(concepts: list[str]) -> np.ndarray:
    logger.info("Pre-computing text embeddings for %d unique concept tags...", len(concepts))
    return get_text_embeddings(concepts)


# Global cache of concept vectors (Shape: [len(unique_tags), 512]), built on first use.
_concept_embeddings = None


def get_concept_embeddings() -> np.ndarray:
    global _concept_embeddings
    if _concept_embeddings is None:
        with _concept_embeddings_lock:
            if _concept_embeddings is None:
                _concept_embeddings = precompute_concept_embeddings(CONCEPT_VOCABULARY)
    return _concept_embeddings


def extract_tags_from_image(image_bytes: bytes) -> dict:
    """Uses zero-shot classification to confirm item structure archetype tags."""
    image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    image_greyscale = image.convert("L")

    # CLIP not that good at identifying categories, so we first identify the major category and then the sub-category
    major_cat = zero_shot_classification(image, list(CATEGORY_HIERARCHY.keys()), limit=1)["archetype"]
    sub_categories = CATEGORY_HIERARCHY.get(major_cat, ["All clothes"])
    suggested_category = zero_shot_classification(image, sub_categories, limit=1)

    # Use zero-shot classification to identify keywords and colours
    suggested_tags = zero_shot_classification(image_greyscale, CANDIDATE_TAGS)
    suggested_colours = zero_shot_classification(image, list(COLOUR_MAP.keys()), limit=3)

    return {
        "archetype": suggested_tags["archetype"],
        "classified_tags": suggested_tags["classified_tags"],
        "colour_archetype": suggested_colours["archetype"],
        "colour_classified_tags": suggested_colours["classified_tags"],
        "category_archetype": suggested_category["archetype"],
    }


def _image_features(image: Image.Image) -> np.ndarray:
    """Normalised FashionCLIP image vector for a PIL image."""
    proc = get_clip_processor()
    mdl = get_clip_model()
    inputs = proc(images=image, return_tensors="pt")
    with torch.no_grad():
        features = mdl.get_image_features(**inputs)
        features = features / features.norm(dim=-1, keepdim=True)
    return features.squeeze().numpy()


def _candidate_probabilities(image: Image.Image, candidate_tags: list[str]) -> np.ndarray:
    """Softmax over cached text vectors and one image pass, including CLIP's logit scale."""
    text_features = get_text_embeddings(candidate_tags)
    image_features = _image_features(image).reshape(1, -1)
    scale = float(get_clip_model().logit_scale.exp().item())
    logits = image_features @ text_features.T * scale
    return torch.softmax(torch.from_numpy(logits), dim=-1).numpy()[0]


def zero_shot_classification(image: Image.Image, candidate_tags: list[str], limit: int = 5) -> dict:
    # Duplicate labels would get identical scores and survive into the top N twice.
    candidate_tags = list(dict.fromkeys(candidate_tags))
    probs = _candidate_probabilities(image, candidate_tags)

    sorted_pairs = sorted(zip(candidate_tags, probs, strict=False), key=lambda x: x[1], reverse=True)

    # Filter: Keep only those above threshold
    filtered_pairs = [pair for pair in sorted_pairs if pair[1] >= 0.1]

    # Take up to 'limit' after filtering
    final_tags = filtered_pairs[:limit]

    return {
        "archetype": final_tags[0][0] if final_tags else sorted_pairs[0][0],
        "classified_tags": [pair[0] for pair in final_tags],
    }


def get_single_clip_embedding(image_bytes: bytes) -> np.ndarray:
    """Helper to generate a clean, normalized FashionCLIP vector from image bytes."""
    image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    return _image_features(image)
