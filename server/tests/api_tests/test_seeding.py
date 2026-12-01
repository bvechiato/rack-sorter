"""Routing-level tests: routes delegate to services and stay thin (no models/network)."""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from api.models import FetchInitialRequest, KeywordSearchRequest, RerankRequest
from api.routes import analyze, search
from dtos import QueryDTO, SearchItem

ANALYSIS = {
    "archetype": "dress",
    "classified_tags": ["dress"],
    "colour_archetype": "blue",
    "colour_classified_tags": ["blue"],
    "category_archetype": "dresses",
}


def _request(**overrides):
    fields = dict(
        uploadId=7,
        keyword="blue dress",
        selectedSizes="",
        selectedCategory="",
        selectedColors="",
        maxPrice="",
        selectedConditions="",
    )
    fields.update(overrides)
    return FetchInitialRequest(**fields)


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


def _background_tasks(tasks):
    return SimpleNamespace(add_task=lambda fn, *args: tasks.append((fn, args)))


def test_fetch_initial_delegates_to_seed_flow(monkeypatch):
    item = SearchItem(title="Blue dress", url="https://www.vinted.co.uk/items/1")
    seen = {}

    def fake_build(request):
        seen["request"] = request
        return [item], "search_by_image_id=06_abc"

    def fake_save(upload_id, keyword, query_params, items):
        seen.update(save=(upload_id, keyword, query_params, items))
        return 99

    monkeypatch.setattr(search, "build_ranked_pool", fake_build)
    monkeypatch.setattr(search, "save_query_to_db", fake_save)
    monkeypatch.setattr(search, "reset_page_cursor", lambda query_id: seen.update(cursor=query_id))
    tasks = []

    response = asyncio.run(search.fetch_initial(_background_tasks(tasks), _request()))

    assert seen["request"] == _request()
    assert seen["save"] == (7, "blue+dress", "search_by_image_id=06_abc", [item])
    assert seen["cursor"] == 99
    assert response.query_id == 99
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

    def fake_save(upload_id, keyword, query_params, items):
        saved["items"] = items
        return 11

    monkeypatch.setattr(search, "build_ranked_pool", lambda request: (items, "search_by_image_id=06_abc"))
    monkeypatch.setattr(search, "save_query_to_db", fake_save)
    monkeypatch.setattr(search, "reset_page_cursor", lambda query_id: None)
    tasks = []

    response = asyncio.run(search.fetch_initial(_background_tasks(tasks), _request()))

    assert len(response.pool) == 24
    assert response.pool[0].url == "u0"
    assert response.pool[-1].url == "u23"
    assert response.query_id == 11
    assert saved["items"] is items  # persistence still receives all 30 items


def test_search_keyword_needs_no_upload_and_returns_query_id(monkeypatch):
    """Keyword-only search: no upload, no Vinted ordering, query_id usable immediately."""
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

    def fake_build(request, *, keyword_mode=False):
        seen["build"] = (request, keyword_mode)
        return items, "search_text=blue+dress"

    def fake_save(upload_id, keyword, query_params, ranked):
        seen["saved"] = (upload_id, keyword, query_params, ranked)
        return 123

    monkeypatch.setattr(search, "build_ranked_pool", fake_build)
    monkeypatch.setattr(search, "save_query_to_db", fake_save)
    monkeypatch.setattr(search, "reset_page_cursor", lambda query_id: seen.update(cursor=query_id))

    real_display = search.display_items

    def fake_display(results, query_params, *, order_by_vinted=False):
        seen["display"] = (results, query_params, order_by_vinted)
        return real_display(results, query_params, order_by_vinted=order_by_vinted)

    monkeypatch.setattr(search, "display_items", fake_display)
    tasks = []

    response = asyncio.run(search.search_keyword(_background_tasks(tasks), _keyword_request()))

    assert seen["build"][0] == _keyword_request()
    assert seen["build"][1] is True
    assert seen["saved"][0] is None
    assert seen["saved"][3] is items  # the full pool is persisted
    assert seen["cursor"] == 123
    assert seen["display"][2] is False
    assert response.query_id == 123
    assert len(response.pool) == 24
    assert [item.url for item in response.pool] == [f"u{n}" for n in range(24)]
    assert tasks == [(search.backfill_clip_for_query, (123,))]


@pytest.mark.parametrize("upload_id", [0, -1])
def test_fetch_initial_rejects_non_positive_upload(monkeypatch, upload_id):
    def fail(*args, **kwargs):
        pytest.fail("a search without a valid upload must be rejected before any work")

    monkeypatch.setattr(search, "build_ranked_pool", fail)
    monkeypatch.setattr(search, "save_query_to_db", fail)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(search.fetch_initial(_background_tasks([]), _request(uploadId=upload_id)))

    assert exc.value.status_code == 422
    assert "uploadId" in exc.value.detail


def test_resolve_session_takes_the_upload_from_the_query_row(monkeypatch):
    """A query id always wins; the request's upload id must never become an anchor."""
    monkeypatch.setattr(
        search,
        "get_query_by_id",
        lambda query_id: QueryDTO(
            id=query_id, search_keyword="blue", query_params="search_text=blue+dress", upload_id=None
        ),
    )
    monkeypatch.setattr(
        search,
        "get_query_by_upload_id",
        lambda upload_id: pytest.fail("a query id resolves the session on its own"),
    )

    assert search._resolve_session(7, 6) == (7, None)


def test_resolve_session_accepts_an_upload_id_and_caps_the_key(monkeypatch):
    monkeypatch.setattr(
        search,
        "get_query_by_upload_id",
        lambda upload_id: QueryDTO(id=7, search_keyword="blue", query_params=None, upload_id=upload_id),
    )
    monkeypatch.setattr(search, "get_query_by_id", lambda query_id: pytest.fail("no query id given"))

    assert search._resolve_session(None, 6) == (7, 6)


def test_resolve_session_requires_one_key():
    with pytest.raises(HTTPException) as exc:
        search._resolve_session(None, None)

    assert exc.value.status_code == 422
    assert "query_id or upload_id" in exc.value.detail


def test_rerank_ignores_a_carried_upload_id_for_a_keyword_session(monkeypatch):
    """Even if the client sends an upload id, a keyword query keeps no image anchor."""
    monkeypatch.setattr(
        search,
        "get_query_by_id",
        lambda query_id: QueryDTO(
            id=query_id, search_keyword="blue", query_params="search_text=blue+dress", upload_id=None
        ),
    )
    seen = {}

    def fake_apply(query_id, feedback, fetch_more, *, upload_id=None, schedule_clip_backfill=None):
        seen.update(query_id=query_id, feedback=feedback, upload_id=upload_id)
        return None

    monkeypatch.setattr(search, "apply_feedback_and_rerank", fake_apply)
    request = RerankRequest(query_id=7, upload_id=6, item_url="u1", feedback_type="MORE")

    asyncio.run(search.rerank_pool(request, _background_tasks([])))

    assert seen["query_id"] == 7
    assert seen["upload_id"] is None
    assert [(event.item_url, event.feedback_type) for event in seen["feedback"]] == [("u1", "MORE")]


async def _read_image():
    return b"image bytes"


def test_analyze_delegates_to_analysis_flow(monkeypatch):
    seen = {}

    def fake_analyze(contents, content_type):
        seen.update(contents=contents, content_type=content_type)
        return 7, ANALYSIS

    monkeypatch.setattr(analyze, "analyze_upload", fake_analyze)

    response = asyncio.run(analyze.analyze_anchor_image(SimpleNamespace(read=_read_image, content_type="image/png")))

    assert response.upload_id == 7
    assert response.analysis.archetype == "dress"
    assert seen == {"contents": b"image bytes", "content_type": "image/png"}
