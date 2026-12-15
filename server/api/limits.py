"""In-process request counters for the expensive endpoints (#74).

The app runs as one process by design, so a dictionary is enough. Each request is
checked against its IP, its session token (when present) and a global bucket.
`POST /fetch_more` shares the search bucket because it does the same heavy work.
Buckets use a sliding window, so a burst across a fixed boundary cannot slip
through. Counts reset on restart; no external store is needed.
"""

import threading
import time
from collections import deque

from fastapi import HTTPException, Request, status

import config
from api.tokens import hash_token

WINDOW_SECONDS = 60
MAX_TRACKED_KEYS = 1024
TRUST_PROXY_HEADERS = config.TRUST_PROXY_HEADERS

IP_LIMITS = {
    "analyze": config.LIMIT_ANALYZE_IP_PER_MIN,
    "search": config.LIMIT_SEARCH_IP_PER_MIN,
    "rerank": config.LIMIT_RERANK_IP_PER_MIN,
}
TOKEN_LIMITS = {
    "analyze": config.LIMIT_ANALYZE_TOKEN_PER_MIN,
    "search": config.LIMIT_SEARCH_TOKEN_PER_MIN,
    "rerank": config.LIMIT_RERANK_TOKEN_PER_MIN,
}
GLOBAL_LIMITS = {
    "heavy": config.LIMIT_HEAVY_GLOBAL_PER_MIN,
    "light": config.LIMIT_LIGHT_GLOBAL_PER_MIN,
}

_hits: dict[str, deque[float]] = {}
_lock = threading.Lock()


def _client_ip(request: Request) -> str:
    """Direct peer by default; X-Forwarded-For only when a trusted proxy is configured."""
    if TRUST_PROXY_HEADERS:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",", 1)[0].strip()
    return request.client.host if request.client else "unknown"


def _check(request: Request, kind: str, *, heavy: bool = False) -> None:
    """Check all buckets and record the hit atomically: a rejection spends nothing."""
    token = request.headers.get("x-session-token")
    buckets = [(f"ip:{kind}:{_client_ip(request)}", IP_LIMITS[kind])]
    if token:
        # Reuse the same digest as storage; raw tokens never become dict keys.
        buckets.append((f"token:{kind}:{hash_token(token)[:16]}", TOKEN_LIMITS[kind]))
    scope = "heavy" if heavy else "light"
    buckets.append((f"global:{scope}", GLOBAL_LIMITS[scope]))

    now = time.monotonic()
    with _lock:
        if len(_hits) > MAX_TRACKED_KEYS:
            stale = [k for k, ts in _hits.items() if not ts or now - ts[-1] >= WINDOW_SECONDS]
            for k in stale:
                _hits.pop(k, None)
            if len(_hits) > MAX_TRACKED_KEYS:
                non_global = [k for k in _hits if not k.startswith("global:")]
                non_global.sort(key=lambda k: _hits[k][-1])
                excess = len(_hits) - MAX_TRACKED_KEYS
                for k in non_global[:excess]:
                    _hits.pop(k, None)
        for key, limit in buckets:
            hits = _hits.get(key)
            if not hits:
                continue
            while hits and now - hits[0] >= WINDOW_SECONDS:
                hits.popleft()
            if not hits:
                _hits.pop(key, None)
                continue
            if len(hits) >= limit:
                retry = int(WINDOW_SECONDS - (now - hits[0])) + 1
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Too many requests — try again in {retry}s.",
                    headers={"Retry-After": str(retry)},
                )
        for key, _limit in buckets:
            _hits.setdefault(key, deque()).append(now)


async def limit_analyze(request: Request) -> None:
    _check(request, "analyze")


def check_search_limit(request: Request) -> None:
    _check(request, "search", heavy=True)


async def limit_search(request: Request) -> None:
    check_search_limit(request)


async def limit_rerank(request: Request) -> None:
    """Reranking only scores the stored pool; page fetches live on POST /fetch_more."""
    _check(request, "rerank")


limit_rerank_batch = limit_rerank


async def limit_light(request: Request) -> None:
    """Undo, undo preview and trait profile: cheap relative to search."""
    _check(request, "rerank")
