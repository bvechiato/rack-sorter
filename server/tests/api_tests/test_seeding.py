"""Routing-level tests: routes delegate to services and stay thin (no models/network)."""

import asyncio
from types import SimpleNamespace

from api.models import FetchInitialRequest
from api.routes import analyze, search
from dtos import SearchItem

ANALYSIS = {
    "archetype": "dress",
    "classified_tags": ["dress"],
    "colour_archetype": "blue",
    "colour_classified_tags": ["blue"],
    "category_archetype": "dresses",
}


def _request():
    return FetchInitialRequest(
        uploadId=7,
        keyword="blue dress",
        selectedSizes="",
        selectedCategory="",
        selectedColors="",
        maxPrice="",
        selectedConditions="",
    )


def test_fetch_initial_delegates_to_seed_flow(monkeypatch):
    item = SearchItem(title="Blue dress", url="https://www.vinted.co.uk/items/1")
    seen = {}

    def fake_build(request):
        seen["request"] = request
        return [item], "search_by_image_id=06_abc"

    monkeypatch.setattr(search, "build_ranked_pool", fake_build)
    monkeypatch.setattr(search, "reset_page_cursor", lambda uid: seen.update(cursor=uid))
    tasks = []
    bg = SimpleNamespace(add_task=lambda fn, *args: tasks.append((fn, args)))

    response = asyncio.run(search.fetch_initial(bg, _request()))

    assert seen["request"] == _request()
    assert seen["cursor"] == 7
    assert [pool_item.title for pool_item in response.pool] == ["Blue dress"]
    saved = tasks[0]
    assert saved[0] is search.save_query_to_db
    assert saved[1][0] == 7
    assert saved[1][2] == "search_by_image_id=06_abc"
    assert tasks[1][0] is search.backfill_clip_for_upload
    assert tasks[1][1] == (7,)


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
    tasks = []
    monkeypatch.setattr(search, "build_ranked_pool", lambda request: (items, "search_by_image_id=06_abc"))
    monkeypatch.setattr(search, "reset_page_cursor", lambda upload_id: None)
    bg = SimpleNamespace(add_task=lambda fn, *args: tasks.append((fn, args)))

    response = asyncio.run(search.fetch_initial(bg, _request()))

    assert len(response.pool) == 24
    assert response.pool[0].url == "u0"
    assert response.pool[-1].url == "u23"
    assert tasks[0][1][3] is items  # persistence still receives all 30 items


def test_fetch_initial_keeps_the_full_pool_on_keyword_fallback(monkeypatch):
    items = [SearchItem(title=f"item {n}", url=f"u{n}", similarity_score=float(n)) for n in range(20)]
    monkeypatch.setattr(search, "build_ranked_pool", lambda request: (items, "search_text=blue+dress"))
    monkeypatch.setattr(search, "reset_page_cursor", lambda upload_id: None)
    bg = SimpleNamespace(add_task=lambda fn, *args: None)

    response = asyncio.run(search.fetch_initial(bg, _request()))

    assert len(response.pool) == 20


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
