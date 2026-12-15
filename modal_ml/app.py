"""Modal serverless GPU inference service for Rack Sorter (DINOv2 + FashionCLIP).

Deploy with:
    modal deploy modal_ml/app.py

Requires a Modal secret named ``rack-sorter-ml`` containing ``RS_MODAL_TOKEN``:
    modal secret create rack-sorter-ml RS_MODAL_TOKEN="<your-random-token>"
"""

import base64
import hmac
import io
import ipaddress
import logging
import os
import socket
import threading
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from typing import Annotated

import modal
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

DINO_MODEL_ID = "facebook/dinov2-base"
CLIP_MODEL_ID = "patrickjohncyh/fashion-clip"
HF_CACHE_DIR = "/root/.cache/huggingface"
DINO_BATCH_SIZE = 32
CLIP_BATCH_SIZE = 32
CLIP_TEXT_BATCH_SIZE = 64
IMAGE_DOWNLOAD_WORKERS = 16
IMAGE_DOWNLOAD_TIMEOUT = 5.0
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_IMAGE_ITEMS_PER_REQUEST = 256
MAX_TEXT_ITEMS_PER_REQUEST = 512
SCALEDOWN_WINDOW_SECONDS = 240
MAX_CONCURRENT_INPUTS = 4


class ImageEmbedRequest(BaseModel):
    urls: list[str] | None = Field(default=None, max_length=MAX_IMAGE_ITEMS_PER_REQUEST)
    images_b64: list[str] | None = Field(default=None, max_length=MAX_IMAGE_ITEMS_PER_REQUEST)
    greyscale: bool = False


class DinoEmbedRequest(BaseModel):
    urls: list[str] | None = Field(default=None, max_length=MAX_IMAGE_ITEMS_PER_REQUEST)
    images_b64: list[str] | None = Field(default=None, max_length=MAX_IMAGE_ITEMS_PER_REQUEST)
    greyscale: bool = True


class TextEmbedRequest(BaseModel):
    texts: list[str] = Field(..., max_length=MAX_TEXT_ITEMS_PER_REQUEST)


app = modal.App("rack-sorter-ml")


def _bake_models() -> None:
    """Download Hugging Face weights into the image layer during build."""
    from transformers import AutoImageProcessor, AutoModel, CLIPModel, CLIPProcessor

    AutoImageProcessor.from_pretrained(DINO_MODEL_ID)
    AutoModel.from_pretrained(DINO_MODEL_ID)
    CLIPProcessor.from_pretrained(CLIP_MODEL_ID)
    CLIPModel.from_pretrained(CLIP_MODEL_ID)


def _is_safe_public_https_url(url: str) -> bool:
    """Allow only public HTTPS URLs (blocks SSRF against loopback/private/metadata IPs)."""
    try:
        parsed = urllib.parse.urlparse(url)
    except Exception:
        return False
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return False
    host = parsed.hostname
    try:
        addr_infos = socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM)
    except OSError:
        return False
    if not addr_infos:
        return False
    for _family, _type, _proto, _canonname, sockaddr in addr_infos:
        try:
            ip = ipaddress.ip_address(sockaddr[0])
        except ValueError:
            return False
        if not ip.is_global:
            return False
    return True


image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install(
        "fastapi[standard]>=0.111,<1",
        "httpx>=0.27,<1",
        "numpy>=1.26,<3",
        "pillow>=10,<12",
        "torch>=2.3,<3",
        "transformers>=4.41,<5",
    )
    .env({"HF_HOME": HF_CACHE_DIR})
    .run_function(_bake_models)
)


@app.cls(
    image=image,
    gpu="T4",
    scaledown_window=SCALEDOWN_WINDOW_SECONDS,
    enable_memory_snapshot=True,
    secrets=[modal.Secret.from_name("rack-sorter-ml")],
)
@modal.concurrent(max_inputs=MAX_CONCURRENT_INPUTS)
class MLService:
    """Stateless GPU embeddings for DINOv2 and FashionCLIP."""

    @modal.enter(snap=True)
    def load_models_cpu(self) -> None:
        from transformers import AutoImageProcessor, AutoModel, CLIPModel, CLIPProcessor

        self.dino_processor = AutoImageProcessor.from_pretrained(DINO_MODEL_ID, local_files_only=True)
        self.dino_model = AutoModel.from_pretrained(DINO_MODEL_ID, local_files_only=True)
        self.clip_processor = CLIPProcessor.from_pretrained(CLIP_MODEL_ID, local_files_only=True)
        self.clip_model = CLIPModel.from_pretrained(CLIP_MODEL_ID, local_files_only=True)

    @modal.enter(snap=False)
    def move_models_to_gpu(self) -> None:
        import torch

        self._gpu_lock = threading.Lock()
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.dino_model.to(self.device).eval()
        self.clip_model.to(self.device).eval()
        self.clip_logit_scale = float(self.clip_model.logit_scale.exp().item())

    def _download_urls(self, urls: list[str]) -> list[bytes | None]:
        import httpx

        if not urls:
            return []

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            )
        }

        def _fetch(client: httpx.Client, url: str) -> bytes | None:
            if not url or not _is_safe_public_https_url(url):
                return None
            try:
                with client.stream("GET", url) as resp:
                    if resp.status_code != 200:
                        return None
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in resp.iter_bytes():
                        total += len(chunk)
                        if total > MAX_IMAGE_BYTES:
                            logger.warning("Skipping oversized image (>%d bytes): %s", MAX_IMAGE_BYTES, url)
                            return None
                        chunks.append(chunk)
                    return b"".join(chunks)
            except Exception:
                return None

        with (
            httpx.Client(timeout=IMAGE_DOWNLOAD_TIMEOUT, follow_redirects=False, headers=headers) as client,
            ThreadPoolExecutor(max_workers=min(IMAGE_DOWNLOAD_WORKERS, len(urls))) as executor,
        ):
            return list(executor.map(lambda u: _fetch(client, u), urls))

    @staticmethod
    def _decode_b64_list(images_b64: list[str]) -> list[bytes | None]:
        max_b64_len = (MAX_IMAGE_BYTES * 4 // 3) + 4
        decoded: list[bytes | None] = []
        for item in images_b64:
            if len(item) > max_b64_len:
                decoded.append(None)
                continue
            try:
                raw = base64.b64decode(item)
                decoded.append(None if len(raw) > MAX_IMAGE_BYTES else raw)
            except Exception:
                decoded.append(None)
        return decoded

    @staticmethod
    def _decode_pil_images(blobs: list[bytes | None], *, greyscale: bool) -> list[tuple[int, object]]:
        from PIL import Image

        valid: list[tuple[int, object]] = []
        for idx, blob in enumerate(blobs):
            if not blob:
                continue
            try:
                img = Image.open(io.BytesIO(blob))
                img = img.convert("L").convert("RGB") if greyscale else img.convert("RGB")
                valid.append((idx, img))
            except Exception:
                continue
        return valid

    def _embed_dino_blobs(self, blobs: list[bytes | None], *, greyscale: bool) -> list[list[float] | None]:
        import torch

        results: list[list[float] | None] = [None] * len(blobs)
        valid = self._decode_pil_images(blobs, greyscale=greyscale)
        for start in range(0, len(valid), DINO_BATCH_SIZE):
            chunk = valid[start : start + DINO_BATCH_SIZE]
            indices = [idx for idx, _ in chunk]
            images = [img for _, img in chunk]
            try:
                inputs = self.dino_processor(images=images, return_tensors="pt")
                with self._gpu_lock:
                    gpu_inputs = {k: v.to(self.device) for k, v in inputs.items()}
                    with torch.inference_mode():
                        feats = self.dino_model(**gpu_inputs).pooler_output
                        feats = feats / feats.norm(dim=-1, keepdim=True)
                    vectors = feats.detach().cpu().float().numpy()
                for row_idx, orig_idx in enumerate(indices):
                    results[orig_idx] = vectors[row_idx].tolist()
            except Exception:
                logger.exception("Modal DINO batch failed (size=%d)", len(chunk))
        return results

    def _embed_clip_image_blobs(self, blobs: list[bytes | None], *, greyscale: bool) -> list[list[float] | None]:
        import torch

        results: list[list[float] | None] = [None] * len(blobs)
        valid = self._decode_pil_images(blobs, greyscale=greyscale)
        for start in range(0, len(valid), CLIP_BATCH_SIZE):
            chunk = valid[start : start + CLIP_BATCH_SIZE]
            indices = [idx for idx, _ in chunk]
            images = [img for _, img in chunk]
            try:
                inputs = self.clip_processor(images=images, return_tensors="pt")
                with self._gpu_lock:
                    gpu_inputs = {k: v.to(self.device) for k, v in inputs.items()}
                    with torch.inference_mode():
                        feats = self.clip_model.get_image_features(**gpu_inputs)
                        feats = feats / feats.norm(dim=-1, keepdim=True)
                    vectors = feats.detach().cpu().float().numpy()
                for row_idx, orig_idx in enumerate(indices):
                    results[orig_idx] = vectors[row_idx].tolist()
            except Exception:
                logger.exception("Modal CLIP image batch failed (size=%d)", len(chunk))
        return results

    def _embed_clip_texts(self, texts: list[str]) -> list[list[float]]:
        import torch

        if not texts:
            return []
        all_vectors: list[list[float]] = []
        for start in range(0, len(texts), CLIP_TEXT_BATCH_SIZE):
            chunk = texts[start : start + CLIP_TEXT_BATCH_SIZE]
            inputs = self.clip_processor(text=list(chunk), return_tensors="pt", padding=True, truncation=True)
            with self._gpu_lock:
                gpu_inputs = {k: v.to(self.device) for k, v in inputs.items()}
                with torch.inference_mode():
                    feats = self.clip_model.get_text_features(**gpu_inputs)
                    feats = feats / feats.norm(dim=-1, keepdim=True)
                all_vectors.extend(feats.detach().cpu().float().numpy().tolist())
        return all_vectors

    @modal.asgi_app()
    def serve(self):
        from fastapi import Body, Depends, FastAPI, Header, HTTPException

        web_app = FastAPI(title="RackSorter Modal ML")

        def require_auth(authorization: str | None = Header(default=None)) -> None:
            expected = os.environ.get("RS_MODAL_TOKEN", "").strip()
            if not expected:
                raise HTTPException(status_code=500, detail="RS_MODAL_TOKEN is not configured")
            prefix = "Bearer "
            if not authorization or not authorization.startswith(prefix):
                raise HTTPException(status_code=401, detail="Missing bearer token")
            provided = authorization[len(prefix) :]
            if not hmac.compare_digest(provided, expected):
                raise HTTPException(status_code=401, detail="Invalid bearer token")

        @web_app.api_route("/ping", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
        def ping() -> dict:
            return {
                "status": "ok",
                "device": self.device,
                "clip_logit_scale": self.clip_logit_scale,
            }

        @web_app.post("/embed_dino", dependencies=[Depends(require_auth)])
        def embed_dino(req: Annotated[DinoEmbedRequest, Body()]) -> dict:
            if req.images_b64 is not None:
                blobs = self._decode_b64_list(req.images_b64)
            elif req.urls is not None:
                blobs = self._download_urls(req.urls)
            else:
                raise HTTPException(status_code=422, detail="Provide either 'urls' or 'images_b64'")
            return {"embeddings": self._embed_dino_blobs(blobs, greyscale=req.greyscale)}

        @web_app.post("/embed_clip_images", dependencies=[Depends(require_auth)])
        def embed_clip_images(req: Annotated[ImageEmbedRequest, Body()]) -> dict:
            if req.images_b64 is not None:
                blobs = self._decode_b64_list(req.images_b64)
            elif req.urls is not None:
                blobs = self._download_urls(req.urls)
            else:
                raise HTTPException(status_code=422, detail="Provide either 'urls' or 'images_b64'")
            return {
                "embeddings": self._embed_clip_image_blobs(blobs, greyscale=req.greyscale),
                "logit_scale": self.clip_logit_scale,
            }

        @web_app.post("/embed_clip_text", dependencies=[Depends(require_auth)])
        def embed_clip_text(req: Annotated[TextEmbedRequest, Body()]) -> dict:
            return {
                "embeddings": self._embed_clip_texts(req.texts),
                "logit_scale": self.clip_logit_scale,
            }

        return web_app
