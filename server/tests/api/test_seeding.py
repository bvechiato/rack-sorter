"""Routing-level tests: routes delegate to services and stay thin (no models/network)."""

import asyncio
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Request
from PIL import Image

from api.models import FetchInitialRequest, FetchInitialResponse, KeywordSearchRequest, RerankRequest
from api.routes import analyze, search
from api.tokens import hash_token
from dtos import QueryDTO, SearchItem, SessionDTO
from model.repository.session import UnknownTokenError

TOKEN = "rs_test_token"


def _session(*, session_id=1, query_id=99, upload_id=None):
    return SessionDTO(
        id=session_id,
        token_hash=hash_token(TOKEN),
        upload_id=upload_id,
        query_id=query_id,
    )


def _stub_session(monkeypatch, session):
    monkeypatch.setattr(search, "get_session_by_token_hash", lambda token_hash: session)


ANALYSIS = {
    "archetype": "dress",
    "classified_tags": ["dress"],
    "colour_archetype": "blue",
    "colour_classified_tags": ["blue"],
    "category_archetype": "dresses",
}


def _request():
    return FetchInitialRequest(
        keyword="blue dress",
        selectedSizes="",
        selectedCategory="",
        selectedColors="",
        maxPrice="",
        selectedConditions="",
    )


def _keyword_request():
    """Keyword-only requests have no upload field at all (not even an optional one)."""
    return KeywordSearchRequest(
        keyword="blue dress",
        selectedSizes="",
        selectedCategory="",
        selectedColors="",
        maxPrice="",
        selectedConditions="",
    )


def _http_request() -> Request:
    return Request({"type": "http", "headers": [], "client": ("127.0.0.1", 0)})


def _background_tasks(tasks):
    return SimpleNamespace(add_task=lambda fn, *args: tasks.append((fn, args)))


def test_fetch_initial_delegates_to_seed_flow(monkeypatch):
    item = SearchItem(title="Blue dress", url="https://www.vinted.co.uk/items/1")
    seen = {}
    _stub_session(monkeypatch, _session(upload_id=7, query_id=None))

    def fake_build(request, *, keyword_mode=False, upload_id=None):
        seen["request"] = request
        seen["upload_id"] = upload_id
        return [item], "search_by_image_id=06_abc"

    def fake_save(upload_id, keyword, query_params, items):
        seen.update(save=(upload_id, keyword, query_params, items))
        return 99

    monkeypatch.setattr(search, "build_ranked_pool", fake_build)
    monkeypatch.setattr(search, "save_query_to_db", fake_save)
    monkeypatch.setattr(search, "reset_page_cursor", lambda query_id: seen.update(cursor=query_id))
    monkeypatch.setattr(search, "attach_query", lambda session_id, query_id: seen.update(attach=(session_id, query_id)))
    tasks = []

    response = search.fetch_initial(_http_request(), _background_tasks(tasks), _request(), TOKEN)

    assert seen["request"] == _request()
    assert seen["upload_id"] == 7  # the session's upload, never a request field
    assert seen["save"] == (7, "blue+dress", "search_by_image_id=06_abc", [item])
    assert seen["attach"] == (1, 99)
    assert seen["cursor"] == 99
    assert response.token == TOKEN
    assert [pool_item.title for pool_item in response.pool] == ["Blue dress"]
    # The query is saved synchronously; only CLIP backfill remains in the background.
    assert len(tasks) == 1
    assert tasks[0][0] is search.backfill_clip_for_query
    assert tasks[0][1] == (99,)


def test_fetch_initial_caps_native_response_but_saves_the_full_pool(monkeypatch):
    items = [
        SearchItem(
            title=f"item {n}",
            url=f"u{n}",
            similarity_score=float(n),
            data={"vinted_search_score": float(30 - n)},
        )
        for n in range(30)
    ]
    saved = {}
    _stub_session(monkeypatch, _session(upload_id=7, query_id=None))

    def fake_save(upload_id, keyword, query_params, items):
        saved["items"] = items
        return 11

    monkeypatch.setattr(
        search,
        "build_ranked_pool",
        lambda request, *, keyword_mode=False, upload_id=None: (items, "search_by_image_id=06_abc"),
    )
    monkeypatch.setattr(search, "save_query_to_db", fake_save)
    monkeypatch.setattr(search, "reset_page_cursor", lambda query_id: None)
    monkeypatch.setattr(search, "attach_query", lambda session_id, query_id: None)
    tasks = []

    response = search.fetch_initial(_http_request(), _background_tasks(tasks), _request(), TOKEN)

    assert len(response.pool) == 24
    assert response.pool[0].url == "u0"
    assert response.pool[-1].url == "u23"
    assert response.token == TOKEN
    assert saved["items"] is items  # persistence still receives all 30 items


def test_search_keyword_creates_a_session_without_an_upload(monkeypatch):
    """Keyword-only search: no upload, no Vinted ordering, token usable immediately."""
    items = [
        SearchItem(
            title=f"item {n}",
            url=f"u{n}",
            similarity_score=1.0,
            data={"vinted_search_score": float(30 - n)},
        )
        for n in range(30)
    ]
    seen = {}

    def fake_build(request, *, keyword_mode=False, upload_id=None):
        seen["build"] = (request, keyword_mode)
        return items, "search_text=blue+dress"

    def fake_save(upload_id, keyword, query_params, ranked):
        seen["saved"] = (upload_id, keyword, query_params, ranked)
        return 123

    monkeypatch.setattr(search, "build_ranked_pool", fake_build)
    monkeypatch.setattr(search, "save_query_to_db", fake_save)
    monkeypatch.setattr(search, "reset_page_cursor", lambda query_id: seen.update(cursor=query_id))
    monkeypatch.setattr(search, "new_token", lambda: TOKEN)
    monkeypatch.setattr(
        search,
        "create_session",
        lambda token_hash, upload_id=None, query_id=None: seen.update(session=(token_hash, upload_id, query_id)),
    )

    real_display = search.display_items

    def fake_display(results, query_params, *, order_by_vinted=False):
        seen["display"] = (results, query_params, order_by_vinted)
        return real_display(results, query_params, order_by_vinted=order_by_vinted)

    monkeypatch.setattr(search, "display_items", fake_display)
    tasks = []

    response = search.search_keyword(_background_tasks(tasks), _keyword_request())

    assert seen["build"][0] == _keyword_request()
    assert seen["build"][1] is True
    assert seen["saved"][0] is None
    assert seen["saved"][3] is items  # the full pool is persisted
    assert seen["cursor"] == 123
    assert seen["display"][2] is False
    assert seen["session"] == (hash_token(TOKEN), None, 123)
    assert response.token == TOKEN
    assert len(response.pool) == 24
    assert [item.url for item in response.pool] == [f"u{n}" for n in range(24)]
    assert tasks == [(search.backfill_clip_for_query, (123,))]


def test_fetch_initial_requires_a_session_token(monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail("a search without a token must be rejected before any work")

    monkeypatch.setattr(search, "build_ranked_pool", fail)
    monkeypatch.setattr(search, "save_query_to_db", fail)

    with pytest.raises(HTTPException) as exc:
        search.fetch_initial(_http_request(), _background_tasks([]), _request(), None)

    assert exc.value.status_code == 401
    assert "token" in exc.value.detail


def test_fetch_initial_rejects_an_unknown_token(monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail("an unknown token must be rejected before any work")

    def missing(token_hash):
        raise UnknownTokenError("no active session for that token")

    monkeypatch.setattr(search, "get_session_by_token_hash", missing)
    monkeypatch.setattr(search, "build_ranked_pool", fail)
    monkeypatch.setattr(search, "save_query_to_db", fail)

    with pytest.raises(HTTPException) as exc:
        search.fetch_initial(_http_request(), _background_tasks([]), _request(), "rs_unknown")

    assert exc.value.status_code == 401
    assert "invalid or revoked" in exc.value.detail


def test_fetch_initial_rejects_a_session_without_an_upload(monkeypatch):
    _stub_session(monkeypatch, _session(upload_id=None, query_id=None))

    with pytest.raises(HTTPException) as exc:
        search.fetch_initial(_http_request(), _background_tasks([]), _request(), TOKEN)

    assert exc.value.status_code == 401
    assert "no upload" in exc.value.detail


def test_resolve_session_takes_the_upload_from_the_query_row(monkeypatch):
    """The upload anchor always comes from the query row, never from the request."""
    _stub_session(monkeypatch, _session(query_id=7, upload_id=None))
    monkeypatch.setattr(
        search,
        "get_query_by_id",
        lambda query_id: QueryDTO(
            id=query_id, search_keyword="blue", query_params="search_text=blue+dress", upload_id=None
        ),
    )

    assert search._resolve_session(TOKEN) == (7, None)


def test_resolve_session_rejects_a_session_without_a_query(monkeypatch):
    _stub_session(monkeypatch, _session(query_id=None, upload_id=6))

    with pytest.raises(HTTPException) as exc:
        search._resolve_session(TOKEN)

    assert exc.value.status_code == 401
    assert "no search query" in exc.value.detail


def test_resolve_session_requires_a_token():
    with pytest.raises(HTTPException) as exc:
        search._resolve_session(None)

    assert exc.value.status_code == 401
    assert "session token is required" in exc.value.detail


def test_rerank_uses_the_session_query_and_its_query_row_anchor(monkeypatch):
    """A keyword query keeps no image anchor, whatever the client used to upload."""
    _stub_session(monkeypatch, _session(query_id=7, upload_id=None))
    monkeypatch.setattr(
        search,
        "get_query_by_id",
        lambda query_id: QueryDTO(
            id=query_id, search_keyword="blue", query_params="search_text=blue+dress", upload_id=None
        ),
    )
    seen = {}

    def fake_apply(query_id, feedback, *, upload_id=None):
        seen.update(query_id=query_id, feedback=feedback, upload_id=upload_id)
        return FetchInitialResponse(pool=[], query_id=query_id)

    monkeypatch.setattr(search, "apply_feedback_and_rerank", fake_apply)
    request = RerankRequest(item_url="u1", feedback_type="MORE")

    search.rerank_pool(request, TOKEN)

    assert seen["query_id"] == 7
    assert seen["upload_id"] is None
    assert [(event.item_url, event.feedback_type) for event in seen["feedback"]] == [("u1", "MORE")]


def _image_bytes():
    buffer = BytesIO()
    Image.new("RGB", (2, 2), "blue").save(buffer, format="PNG")
    return buffer.getvalue()


async def _read_image(size=None):
    return _image_bytes()


def test_analyze_delegates_to_analysis_flow(monkeypatch):
    seen = {}

    def fake_analyze(contents, content_type):
        seen.update(contents=contents, content_type=content_type)
        return 7, ANALYSIS

    monkeypatch.setattr(analyze, "analyze_upload", fake_analyze)
    monkeypatch.setattr(analyze, "new_token", lambda: TOKEN)
    monkeypatch.setattr(
        analyze,
        "create_session",
        lambda token_hash, upload_id=None, query_id=None: seen.update(session=(token_hash, upload_id, query_id)),
    )

    response = asyncio.run(analyze.analyze_anchor_image(SimpleNamespace(read=_read_image, content_type="image/png")))

    assert response.token == TOKEN
    assert response.analysis.archetype == "dress"
    assert seen["contents"] == _image_bytes()
    assert seen["content_type"] == "image/png"
    assert seen["session"] == (hash_token(TOKEN), 7, None)
