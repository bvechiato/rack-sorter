"""Configuration. Environment variables allow containers to mount persistent volumes."""

import os
from typing import overload

DB_PATH = os.getenv("RS_DB_PATH", "search_eval.db")
UPLOADS_PATH = os.getenv("RS_UPLOADS_PATH", "service/static/uploads")
DINO_MODEL_ID = "facebook/dinov2-base"
CLIP_MODEL_ID = "patrickjohncyh/fashion-clip"
# Anchor and candidate embeddings must share a backend/precision; changing it requires re-embedding.
DINO_BACKEND = os.getenv("RS_DINO_BACKEND", "onnx").strip().lower() or "onnx"
DINO_ONNX_PATH = os.getenv("RS_DINO_ONNX_PATH", "/app/data/dinov2-base.int8.onnx") or "/app/data/dinov2-base.int8.onnx"
DINO_ONNX_PROVIDERS = os.getenv("RS_DINO_ONNX_PROVIDERS", "CPUExecutionProvider")
DINO_ORT_INTRA_OP_THREADS = int(os.getenv("RS_DINO_ORT_INTRA_OP_THREADS", "0"))  # 0 = ORT default


@overload
def env_number(name: str, default: int, *, minimum: int, inclusive: bool = True) -> int: ...


@overload
def env_number(name: str, default: float, *, minimum: float, inclusive: bool = True) -> float: ...


def env_number(name: str, default: int | float, *, minimum: int | float, inclusive: bool = True) -> int | float:
    """Read an env var as a number bounded by `minimum`, or fail loudly."""
    raw = os.getenv(name, str(default)).strip() or str(default)
    kind = "integer" if isinstance(default, int) else "number"
    try:
        value = int(raw) if kind == "integer" else float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an {kind} {'>=' if inclusive else '>'} {minimum}, got {raw!r}") from exc
    if value < minimum or (not inclusive and value == minimum):
        raise ValueError(f"{name} must be an {kind} {'>=' if inclusive else '>'} {minimum}, got {value}")
    return value


DINO_BATCH_SIZE = env_number("RS_DINO_BATCH_SIZE", 16, minimum=1)
# Minimum gap between outbound Vinted API/scrape calls, across all users and endpoints.
# 0 disables the spacer (tests set this). Image-CDN downloads are not gated.
VINTED_MIN_INTERVAL_SECONDS = env_number("RS_VINTED_MIN_INTERVAL_SECONDS", 2.0, minimum=0)
# Inbound limits per minute (#74). A fetch-more rerank shares the search bucket.
# Defaults come from local measurements: one search costs ~20s of saturated CPU.
LIMIT_ANALYZE_IP_PER_MIN = env_number("RS_LIMIT_ANALYZE_IP_PER_MIN", 10, minimum=1)
LIMIT_ANALYZE_TOKEN_PER_MIN = env_number("RS_LIMIT_ANALYZE_TOKEN_PER_MIN", 10, minimum=1)
LIMIT_SEARCH_IP_PER_MIN = env_number("RS_LIMIT_SEARCH_IP_PER_MIN", 2, minimum=1)
LIMIT_SEARCH_TOKEN_PER_MIN = env_number("RS_LIMIT_SEARCH_TOKEN_PER_MIN", 2, minimum=1)
LIMIT_RERANK_IP_PER_MIN = env_number("RS_LIMIT_RERANK_IP_PER_MIN", 15, minimum=1)
LIMIT_RERANK_TOKEN_PER_MIN = env_number("RS_LIMIT_RERANK_TOKEN_PER_MIN", 15, minimum=1)
LIMIT_HEAVY_GLOBAL_PER_MIN = env_number("RS_LIMIT_HEAVY_GLOBAL_PER_MIN", 3, minimum=1)
LIMIT_LIGHT_GLOBAL_PER_MIN = env_number("RS_LIMIT_LIGHT_GLOBAL_PER_MIN", 60, minimum=1)
# Only enable when a trusted proxy overwrites X-Forwarded-For; otherwise clients
# can spoof it and bypass the per-IP bucket.
TRUST_PROXY_HEADERS = os.getenv("RS_TRUST_PROXY_HEADERS", "0").lower() in ("1", "true", "yes")
# Server-side cap for POST /analyze, matching the client's 10 MB guard.
MAX_UPLOAD_BYTES = env_number("RS_MAX_UPLOAD_BYTES", 10 * 1024 * 1024, minimum=1)
CORS_ORIGINS = os.getenv("RS_CORS_ORIGINS", "*")
# Load the ML models during lifespan instead of on the first request. Off by default
# so local dev and tests stay fast; the Docker image opts in.
WARM_MODELS = os.getenv("RS_WARM_MODELS", "0").lower() in ("1", "true", "yes")
# Persist the original upload bytes to disk (local/dev debugging only). Off by default:
# prod stores embeddings in the DB and never writes the image file. Opt in locally with
# RS_SAVE_UPLOAD_IMAGES=1.
SAVE_UPLOAD_IMAGES = os.getenv("RS_SAVE_UPLOAD_IMAGES", "0").lower() in ("1", "true", "yes")
# Delete expired SQLite rows on startup to bound disk usage on a single machine (#73).
# 0 disables pruning.
RETENTION_DAYS = env_number("RS_RETENTION_DAYS", 14, minimum=0)

# ML inference backend: "local" (default, in-process) or "modal" (remote serverless GPU).
ML_BACKEND = os.getenv("RS_ML_BACKEND", "local").strip().lower() or "local"
MODAL_URL = os.getenv("RS_MODAL_URL", "").strip().rstrip("/")
MODAL_TOKEN = os.getenv("RS_MODAL_TOKEN", "").strip()
MODAL_TIMEOUT_SECONDS = env_number("RS_MODAL_TIMEOUT_SECONDS", 60.0, minimum=0, inclusive=False)
# Minimum gap between speculative POST /warm pings to Modal (3 min < 4 min scaledown_window).
WARM_COOLDOWN_SECONDS = env_number("RS_WARM_COOLDOWN_SECONDS", 180.0, minimum=0)
