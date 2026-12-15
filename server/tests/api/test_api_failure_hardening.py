"""Regression tests for API failure-hardening fixes (#110)."""

import asyncio
import inspect
from collections import deque
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import api.limits as limits
from api.routes import analyze, search
from api.tokens import hash_token
from dtos import FetchMoreResult, QueryDTO, SessionDTO
from main import app
from service.session.session import UnknownTokenError

client = TestClient(app)

TOKEN = "rs_hardening_token"
HEADERS = {"X-Session-Token": TOKEN}

_SEARCH_FIELDS = {
    "keyword": "blue dress",
    "selectedSizes": "",
    "selectedCategory": "",
    "selectedColors": "",
    "maxPrice": "",
    "selectedConditions": "",
}

_ANALYSIS = {
    "archetype": "dress",
    "classified_tags": ["dress"],
    "colour_archetype": "blue",
    "colour_classified_tags": ["blue"],
    "category_archetype": "dresses",
}


def _png() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (4, 4), "blue").save(buffer, format="PNG")
    return buffer.getvalue()


def _session(*, session_id: int = 1, query_id: int | None = 7, upload_id: int | None = 3) -> SessionDTO:
    return SessionDTO(
        id=session_id,
        token_hash=hash_token(TOKEN),
        upload_id=upload_id,
        query_id=query_id,
    )


def _stub_valid_session(monkeypatch, *, query_id: int | None = 7, upload_id: int | None = 3) -> None:
    session = _session(query_id=query_id, upload_id=upload_id)

    def lookup(token_hash: str) -> SessionDTO:
        if token_hash == session.token_hash:
            return session
        raise UnknownTokenError("no active session for that token")

    monkeypatch.setattr(search, "get_session_by_token_hash", lookup)
    monkeypatch.setattr(
        search,
        "get_query_by_id",
        lambda qid: QueryDTO(id=qid, search_keyword="blue", query_params="search_text=blue+dress", upload_id=upload_id),
    )


def test_blocking_search_endpoints_are_sync_functions():
    assert not inspect.iscoroutinefunction(search.fetch_initial)
    assert not inspect.iscoroutinefunction(search.search_keyword)


def test_analyze_offloads_blocking_work_off_event_loop(monkeypatch):
    on_event_loop: list[bool] = []

    def fake_analyze(contents: bytes, content_type: str):
        try:
            asyncio.get_running_loop()
            on_event_loop.append(True)
        except RuntimeError:
            on_event_loop.append(False)
        return 7, _ANALYSIS

    def fake_create_session(token_hash: str, *, upload_id: int | None = None):
        try:
            asyncio.get_running_loop()
            on_event_loop.append(True)
        except RuntimeError:
            on_event_loop.append(False)

    monkeypatch.setattr(analyze, "analyze_upload", fake_analyze)
    monkeypatch.setattr(analyze, "new_token", lambda: TOKEN)
    monkeypatch.setattr(analyze, "create_session", fake_create_session)

    response = client.post("/analyze", files={"file": ("photo.png", _png(), "image/png")})

    assert response.status_code == 200
    assert on_event_loop == [False, False]


def test_rerank_batch_rejects_empty_feedback_with_422(monkeypatch):
    _stub_valid_session(monkeypatch)

    response = client.post("/rerank_batch", json={"feedback": []}, headers=HEADERS)

    assert response.status_code == 422


@pytest.mark.parametrize(
    "path,payload",
    [
        ("/rerank", {"item_url": "u1", "feedback_type": "MORE"}),
        ("/rerank_batch", {"feedback": [{"item_url": "u1", "feedback_type": "MORE"}]}),
    ],
)
def test_rerank_invalid_feedback_returns_422_and_internal_errors_return_500(monkeypatch, path, payload):
    from service.feedback.feedback_flow import InvalidFeedbackError

    _stub_valid_session(monkeypatch)

    def raise_invalid(*args, **kwargs):
        raise InvalidFeedbackError("feedback must contain at least one event")

    monkeypatch.setattr(search, "apply_feedback_and_rerank", raise_invalid)
    bad_input = client.post(path, json=payload, headers=HEADERS)
    assert bad_input.status_code == 422
    assert "at least one event" in bad_input.json()["detail"]

    def raise_internal_value_error(*args, **kwargs):
        raise ValueError("dimension mismatch")

    monkeypatch.setattr(search, "apply_feedback_and_rerank", raise_internal_value_error)
    internal = client.post(path, json=payload, headers=HEADERS)
    assert internal.status_code == 500

    def raise_runtime_error(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(search, "apply_feedback_and_rerank", raise_runtime_error)
    crash = client.post(path, json=payload, headers=HEADERS)
    assert crash.status_code == 500


def test_trait_profile_empty_pool_returns_404_and_internal_value_error_returns_500(monkeypatch):
    from service.feedback.profile import EmptyTraitProfileError

    _stub_valid_session(monkeypatch)

    def raise_empty_pool(*args, **kwargs):
        raise EmptyTraitProfileError("no candidates with CLIP vectors")

    monkeypatch.setattr(search, "build_trait_profile", raise_empty_pool)
    response = client.get("/trait-profile", headers=HEADERS)
    assert response.status_code == 404
    assert "no candidates with CLIP vectors" in response.json()["detail"]

    def raise_internal(*args, **kwargs):
        raise ValueError("Trait vector dimension mismatch")

    monkeypatch.setattr(search, "build_trait_profile", raise_internal)
    internal = client.get("/trait-profile", headers=HEADERS)
    assert internal.status_code == 500


def test_invalid_tokens_on_fetch_initial_do_not_consume_heavy_quota(monkeypatch):
    monkeypatch.setitem(limits.GLOBAL_LIMITS, "heavy", 1)
    _stub_valid_session(monkeypatch, query_id=None, upload_id=3)
    monkeypatch.setattr(search, "build_ranked_pool", lambda req, upload_id=None: ([], "search_text=blue+dress"))
    monkeypatch.setattr(search, "save_query_to_db", lambda *args, **kwargs: 42)
    monkeypatch.setattr(search, "attach_query", lambda *args, **kwargs: None)
    monkeypatch.setattr(search, "backfill_clip_for_query", lambda *args, **kwargs: None)
    monkeypatch.setattr(search, "reset_page_cursor", lambda *args, **kwargs: None)
    monkeypatch.setattr(search, "display_items", lambda *args, **kwargs: [])

    missing = client.post("/fetch_initial", json=_SEARCH_FIELDS)
    invalid = client.post("/fetch_initial", json=_SEARCH_FIELDS, headers={"X-Session-Token": "rs_bogus"})

    assert missing.status_code == 401
    assert invalid.status_code == 401
    assert "global:heavy" not in limits._hits

    valid = client.post("/fetch_initial", json=_SEARCH_FIELDS, headers=HEADERS)
    assert valid.status_code == 200

    throttled = client.post("/fetch_initial", json=_SEARCH_FIELDS, headers=HEADERS)
    assert throttled.status_code == 429


def test_invalid_tokens_on_fetch_more_do_not_consume_heavy_quota(monkeypatch):
    monkeypatch.setitem(limits.GLOBAL_LIMITS, "heavy", 1)
    _stub_valid_session(monkeypatch, query_id=7, upload_id=3)
    monkeypatch.setattr(
        search,
        "fetch_more_pool",
        lambda query_id, *, schedule_clip_backfill=None: FetchMoreResult(added=5, exhausted=False),
    )

    missing = client.post("/fetch_more")
    invalid = client.post("/fetch_more", headers={"X-Session-Token": "rs_bogus"})

    assert missing.status_code == 401
    assert invalid.status_code == 401
    assert "global:heavy" not in limits._hits

    valid = client.post("/fetch_more", headers=HEADERS)
    assert valid.status_code == 200

    throttled = client.post("/fetch_more", headers=HEADERS)
    assert throttled.status_code == 429


def test_rate_limiter_evicts_stale_keys_when_over_cap(monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr(limits.time, "monotonic", lambda: clock["now"])

    stale_ts = clock["now"] - limits.WINDOW_SECONDS - 1.0
    for i in range(limits.MAX_TRACKED_KEYS + 10):
        limits._hits[f"ip:analyze:10.0.{i // 256}.{i % 256}"] = deque([stale_ts])
    limits._hits["ip:analyze:fresh"] = deque([clock["now"] - 5.0])

    request = SimpleNamespace(client=SimpleNamespace(host="192.0.2.1"), headers={})
    limits._check(request, "analyze")

    assert "ip:analyze:fresh" in limits._hits
    assert "ip:analyze:192.0.2.1" in limits._hits
    assert len(limits._hits) == 3  # fresh + new IP + global:light
