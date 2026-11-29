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
    bg = SimpleNamespace(add_task=lambda fn, *args: seen.update(bg=(fn, args)))

    response = asyncio.run(search.fetch_initial(bg, _request()))

    assert seen["request"] == _request()
    assert seen["cursor"] == 7
    assert [pool_item.title for pool_item in response.pool] == ["Blue dress"]
    saved = seen["bg"]
    assert saved[0] is search.save_query_to_db
    assert saved[1][0] == 7
    assert saved[1][2] == "search_by_image_id=06_abc"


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
