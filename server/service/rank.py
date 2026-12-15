import io
import logging
import threading
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor

import cloudscraper
import numpy as np
import torch
from PIL import Image
from sklearn.metrics.pairwise import cosine_similarity
from transformers import AutoImageProcessor, AutoModel

from config import (
    DINO_BACKEND,
    DINO_BATCH_SIZE,
    DINO_ONNX_PATH,
    DINO_ONNX_PROVIDERS,
    DINO_ORT_INTRA_OP_THREADS,
    SAVE_UPLOAD_IMAGES,
)
from config import DINO_MODEL_ID as MODEL_ID
from dtos import SearchItem
from model.repository.user_uploads import get_embedding_by_upload_id, insert_embedding_for_upload
from service.scoring import DINO_DIM
from service.timing import timed

from .repository import get_upload_bytes_by_id

logger = logging.getLogger(__name__)

# Lazily loaded (on first use) so importing this module never downloads a model.
processor = None
model = None

BATCH_SIZE = DINO_BATCH_SIZE
CLIP_BATCH_SIZE = 16
IMAGE_DOWNLOAD_WORKERS = 8

# One cloudscraper per worker thread: reusing a session avoids per-item setup, while
# thread-local storage keeps concurrent GETs off a single requests.Session.
_image_scrapers = threading.local()

# Lazily created ONNX Runtime session for the optional `onnx` DINO backend. Construction
# happens on first use (never at import time); `onnxruntime` is imported inside `get_dino_session`.
_ort_session = None

_dino_session_lock = threading.Lock()
_dino_processor_lock = threading.Lock()
_dino_model_lock = threading.Lock()


def _inference_backend() -> str:
    """DINO inference backend: `onnx` int8 (default) or `torch`. Same `facebook/dinov2-base` model."""
    backend = (DINO_BACKEND or "onnx").strip().lower()
    if backend in ("onnx", "onnxruntime"):
        return "onnx"
    if backend == "torch":
        return "torch"
    raise ValueError(f"unknown DINO backend {DINO_BACKEND!r}; use 'torch' or 'onnx'")


def get_dino_session():
    """Lazily create a single ONNX Runtime `InferenceSession` for exported `facebook/dinov2-base`."""
    global _ort_session
    if _ort_session is None:
        with _dino_session_lock:
            if _ort_session is None:
                if not DINO_ONNX_PATH:
                    raise RuntimeError("RS_DINO_BACKEND=onnx requires RS_DINO_ONNX_PATH to an exported .onnx model")
                import onnxruntime as ort  # noqa: PLC0415 - lazy so tests / torch path don't need onnxruntime

                providers = [p.strip() for p in DINO_ONNX_PROVIDERS.split(",") if p.strip()] or ["CPUExecutionProvider"]
                session_options = ort.SessionOptions()
                session_options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                session_options.inter_op_num_threads = 1
                if DINO_ORT_INTRA_OP_THREADS > 0:
                    session_options.intra_op_num_threads = DINO_ORT_INTRA_OP_THREADS
                _ort_session = ort.InferenceSession(DINO_ONNX_PATH, sess_options=session_options, providers=providers)
    return _ort_session


def _warm_backend() -> None:
    """Warm whichever DINO backend is configured (no effect on `rank dino forward` timings later)."""
    if _inference_backend() == "onnx":
        get_dino_session()
    else:
        get_dino_model()


def warm_dino() -> None:
    """Warm processor + selected backend; used by `main` lifespan when `RS_WARM_MODELS=1`."""
    get_dino_processor()
    _warm_backend()


def get_dino_processor():
    global processor
    if processor is None:
        with _dino_processor_lock:
            if processor is None:
                processor = AutoImageProcessor.from_pretrained(MODEL_ID)
    return processor


def get_dino_model():
    global model
    if model is None:
        with _dino_model_lock:
            if model is None:
                loaded = AutoModel.from_pretrained(MODEL_ID)
                loaded.eval()
                model = loaded
                logger.debug("Initialised local DINOv2 for vector extraction")
    return model


def get_clip_processor():
    from service.identifier import get_clip_processor as _get

    return _get()


def get_clip_model():
    from service.identifier import get_clip_model as _get

    return _get()


def _anchor_array(upload_id: int) -> np.ndarray:
    """Load (or compute) the anchor DINO embedding and return it as a 2-D array."""
    try:
        anchor_features = get_embedding_by_upload_id(upload_id)
        if anchor_features is None:
            raise ValueError("missing anchor embedding")
    except Exception:
        if not SAVE_UPLOAD_IMAGES:
            raise  # no image file in prod; the stored vector is the only source
        # Legacy dev rows created before vectors were stored at upload time.
        anchor_bytes = get_upload_bytes_by_id(upload_id)
        anchor_features = process_and_normalise(anchor_bytes)
        insert_embedding_for_upload(upload_id, anchor_features.squeeze().numpy().tolist())
    arr = anchor_features.numpy() if hasattr(anchor_features, "numpy") else np.asarray(anchor_features, dtype=float)
    return arr.reshape(1, -1)


def _download_images(scraped_items):
    """Fetch image bytes in parallel, preserving input order; skip failed downloads."""
    items = list(scraped_items)
    with ThreadPoolExecutor(max_workers=IMAGE_DOWNLOAD_WORKERS) as executor:
        images = list(executor.map(fetch_image_bytes_from_item, items))
    downloaded = []
    for item, image in zip(items, images, strict=True):
        if image is None:
            logger.warning("Skipping item, image not found")
            continue
        downloaded.append((item, image))
    return downloaded


def _forward(inputs):
    """One DINO forward on a prepared batch -> `(B, DINO_DIM)` torch `pooler_output`.

    Dispatches on `_inference_backend()`; the learned model is unchanged (`facebook/dinov2-base`),
    only the runtime differs (PyTorch vs ONNX Runtime). Callers renormalise + score as before.
    """
    if _inference_backend() == "onnx":
        return _forward_onnx(inputs)
    return _forward_torch(inputs)


def _forward_torch(inputs):
    """PyTorch `AutoModel` forward: `mdl(**inputs).pooler_output` under `torch.inference_mode()`."""
    mdl = get_dino_model()
    with torch.inference_mode():
        return mdl(**inputs).pooler_output


def _forward_onnx(inputs, session=None):
    """ONNX Runtime forward on `pixel_values` -> 768-d `pooler_output`, returned as a torch tensor."""
    sess = session if session is not None else get_dino_session()
    if isinstance(inputs, torch.Tensor):
        pixel = inputs
    elif isinstance(inputs, dict) or hasattr(inputs, "keys"):  # torch dict + transformers.BatchFeature
        keys = list(inputs.keys())
        pixel = inputs["pixel_values"] if "pixel_values" in keys else inputs[keys[0]]
    else:
        pixel = inputs
    pixel_arr = pixel.detach().cpu().numpy() if isinstance(pixel, torch.Tensor) else pixel
    pixel_arr = np.ascontiguousarray(np.asarray(pixel_arr, dtype=np.float32))
    input_name = sess.get_inputs()[0].name
    outputs = sess.run([_pooler_output_name(sess)], {input_name: pixel_arr})
    out = np.ascontiguousarray(np.asarray(outputs[0], dtype=np.float32))
    return torch.from_numpy(out.copy())


def _pooler_output_name(session) -> str:
    """Pick the 768-d pooled output; prefer literal `pooler_output`, fall back to a `(B, DINO_DIM)` output."""
    outputs = session.get_outputs()
    names = [o.name for o in outputs]
    if "pooler_output" in names:
        return "pooler_output"
    for output in outputs:
        shape = list(getattr(output, "shape", None) or [])
        if len(shape) == 2 and shape[-1] == DINO_DIM:
            return output.name
    return names[0]


def _run_dino(downloaded, anchor_array):
    """Batched DINO inference: sets similarity_score and embedding on each item.

    Each stage is wrapped in the shared ``timed`` helper, so its elapsed time covers
    all batches. A bad batch is dropped at whichever stage fails, as before.
    """
    batches = [downloaded[start : start + BATCH_SIZE] for start in range(0, len(downloaded), BATCH_SIZE)]

    def _drop_batch_error(e: Exception) -> None:
        logger.warning("DINO batch failed: %s", e)

    with timed(logger, "rank dino init"):
        proc = get_dino_processor()
        _warm_backend()

    def _decode(batch):
        valid_batch = []
        images = []
        for item, blob in batch:
            try:
                images.append(Image.open(io.BytesIO(blob)).convert("L").convert("RGB"))
                valid_batch.append((item, blob))
            except Exception as e:
                logger.warning("Skipping corrupt image during DINO decode for %s: %s", item.url, e)
        return (valid_batch, images) if images else None

    with timed(logger, "rank dino decode", items=len(downloaded)):
        decoded = [pair for batch in batches if (pair := _decode(batch)) is not None]

    def _tensorise(images):
        try:
            return proc(images=images, return_tensors="pt")
        except Exception as e:
            _drop_batch_error(e)
            return None

    with timed(logger, "rank dino tensorise", batches=len(decoded)):
        prepared = [(batch, inputs) for batch, images in decoded if (inputs := _tensorise(images)) is not None]

    def _safe_forward(inputs):
        try:
            return _forward(inputs)
        except Exception as e:
            _drop_batch_error(e)
            return None

    with timed(logger, "rank dino forward", batches=len(prepared)):
        features = [(batch, feats) for batch, inputs in prepared if (feats := _safe_forward(inputs)) is not None]

    def _normalise(feats):
        try:
            return feats / feats.norm(dim=-1, keepdim=True)
        except Exception as e:
            _drop_batch_error(e)
            return None

    with timed(logger, "rank dino normalise", batches=len(features)):
        normalised = [(batch, features_) for batch, feats in features if (features_ := _normalise(feats)) is not None]

    def _score(batch, feats):
        try:
            scored = []
            for i, (item, _blob) in enumerate(batch):
                feat = feats[i]
                item.similarity_score = float(cosine_similarity(anchor_array, feat.reshape(1, -1))[0][0])
                item.embedding = feat.squeeze().numpy().tolist()
                scored.append(item)
            return scored
        except Exception as e:
            _drop_batch_error(e)
            return []

    with timed(logger, "rank dino score", items=len(downloaded)):
        successful = []
        for batch, feats in normalised:
            successful.extend(_score(batch, feats))
    return successful


def _run_clip(successful, downloaded):
    """Batched FashionCLIP inference: sets clip_embedding on each item."""
    by_item = {item: blob for item, blob in downloaded}
    proc = get_clip_processor()
    clip_model = get_clip_model()
    items = successful
    for start in range(0, len(items), CLIP_BATCH_SIZE):
        batch_items = items[start : start + CLIP_BATCH_SIZE]
        valid_batch = []
        images = []
        for it in batch_items:
            blob = by_item[it]
            try:
                images.append(Image.open(io.BytesIO(blob)).convert("RGB"))
                valid_batch.append(it)
            except Exception as e:
                logger.warning("Skipping corrupt image during CLIP decode for %s: %s", it.url, e)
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


def process_and_rank_pool(
    scraped_items: Iterable[SearchItem], upload_id: int | None = None, keyword_mode: bool = False
) -> list[SearchItem]:
    """Vectorise a scraped pool.

    Image searches rank by DINO cosine against the upload. Keyword searches keep the
    scraped order and a neutral score, but still compute DINO vectors so feedback can
    rerank the pool later.
    """
    if keyword_mode:
        anchor_array = np.zeros((1, DINO_DIM), dtype=float)
    else:
        if upload_id is None:
            raise ValueError("upload_id is required when keyword_mode is False")
        with timed(logger, "rank anchor", upload_id=upload_id):
            anchor_array = _anchor_array(upload_id)

    items = list(scraped_items)
    with timed(logger, "rank image_downloads", items=len(items)):
        downloaded = _download_images(items)
    if not downloaded:
        return []

    with timed(logger, "rank dino", items=len(downloaded)):
        ranked_pool = _run_dino(downloaded, anchor_array)

    # FashionCLIP runs off the request path (see service.background_clip); the initial
    # display and visual reranking only need DINO cosine.
    if keyword_mode:
        for item in ranked_pool:
            item.similarity_score = 1.0
        return ranked_pool
    ranked_pool.sort(key=lambda x: x.similarity_score, reverse=True)
    return ranked_pool


def process_and_normalise(image_bytes):
    """Extracts DINOv2 visual features from a single image (used for the anchor).

    Uses the SAME configured DINO backend (`torch`/`onnx`) as candidate ranking so the
    anchor and candidate embeddings stay in one space; greyscale + renormalise unchanged.
    """
    image_payload = image_bytes.getvalue() if hasattr(image_bytes, "getvalue") else image_bytes
    image = Image.open(io.BytesIO(image_payload)).convert("L").convert("RGB")
    proc = get_dino_processor()
    inputs = proc(images=image, return_tensors="pt")
    features = _forward(inputs)
    return features / features.norm(dim=-1, keepdim=True)


def get_image_scraper():
    """One cloudscraper per worker thread; created lazily, never at import time."""
    scraper = getattr(_image_scrapers, "scraper", None)
    if scraper is None:
        scraper = cloudscraper.create_scraper()
        _image_scrapers.scraper = scraper
    return scraper


def fetch_image_bytes_from_item(item: SearchItem) -> bytes | None:
    """Fetches image bytes from a given item using cloudscraper."""
    image_url = item.image_url
    if not image_url:
        logger.warning("No image URL found for item: %s", item.title)
        return None

    try:
        response = get_image_scraper().get(image_url, timeout=3)
    except Exception as e:
        logger.warning("Failed to fetch image from %s: %s", image_url, e)
        return None
    if response.status_code != 200:
        logger.warning("Failed to fetch image from %s, status code: %s", image_url, response.status_code)
        return None
    return response.content


def fetch_image_bytes_from_url(url: str) -> bytes | None:
    """Fetches image bytes from a given item using cloudscraper."""
    try:
        response = get_image_scraper().get(url, timeout=3)
    except Exception as e:
        logger.warning("Failed to fetch image from %s: %s", url, e)
        return None
    if response.status_code != 200:
        logger.warning("Failed to fetch image from %s, status code: %s", url, response.status_code)
        return None
    return response.content
