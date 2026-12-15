"""Seed orchestration tests: mode selection, fallback and best-effort upload."""

from types import SimpleNamespace

import pytest

from dtos import SearchItem
from service.session import seed_flow
from service.vinted.native_search import NativePage, NativeSearchError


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
    return SimpleNamespace(**fields)


def _keyword_request():
    """KeywordSearchRequest has no uploadId attribute at all."""
    fields = _request().__dict__
    fields.pop("uploadId")
    return SimpleNamespace(**fields)


def _item(url="https://www.vinted.co.uk/items/1-blue"):
    return SearchItem(title="Blue dress", url=url, image_url="https://images1.vinted.net/1.jpg")


def _stub_ranking(monkeypatch, seen=None):
    def fake_rank(items, upload_id=None, keyword_mode=False):
        if seen is not None:
            seen.update(upload_id=upload_id, keyword_mode=keyword_mode)
        return list(items)

    monkeypatch.setattr(seed_flow, "process_and_rank_pool", fake_rank)


def test_native_seed_builds_params_without_search_text(monkeypatch):
    _stub_ranking(monkeypatch)
    monkeypatch.setattr(seed_flow, "get_seed_mode", lambda: "native")
    monkeypatch.setattr(seed_flow, "get_search_by_image_id", lambda uid: "06_abc")
    seen = {}

    def fake_fetch(params):
        seen["params"] = params
        return NativePage(items=[_item()], total_pages=2)

    monkeypatch.setattr(seed_flow, "fetch_image_search_page", fake_fetch)
    monkeypatch.setattr(seed_flow, "scrape_vinted_pool", lambda params: pytest.fail("keyword scraper must not run"))

    items, params = seed_flow.build_ranked_pool(_request(maxPrice="50"), upload_id=7)

    assert params == "search_by_image_id=06_abc&price_to=50&currency=GBP"
    assert "search_text" not in params
    assert [item.title for item in items] == ["Blue dress"]


def test_fetch_candidates_returns_a_list_for_native_items(monkeypatch):
    """Native pages may hold a set; callers receive a stable list of candidates."""
    monkeypatch.setattr(seed_flow, "get_seed_mode", lambda: "native")
    monkeypatch.setattr(seed_flow, "get_search_by_image_id", lambda uid: "06_abc")
    monkeypatch.setattr(
        seed_flow,
        "fetch_image_search_page",
        lambda params: NativePage(items={_item("a"), _item("b")}, total_pages=2),
    )

    items, params = seed_flow._fetch_candidates(_request(), upload_id=7)

    assert isinstance(items, list)
    assert {item.url for item in items} == {"a", "b"}
    assert params == "search_by_image_id=06_abc"


def test_failed_native_seed_falls_back_to_keyword_scraper(monkeypatch):
    _stub_ranking(monkeypatch)
    monkeypatch.setattr(seed_flow, "get_seed_mode", lambda: "native")
    monkeypatch.setattr(seed_flow, "get_search_by_image_id", lambda uid: "06_abc")

    def fail(params):
        raise NativeSearchError("blocked")

    monkeypatch.setattr(seed_flow, "fetch_image_search_page", fail)
    seen = {}

    def fake_scrape(params):
        seen["params"] = params
        return [_item()]

    monkeypatch.setattr(seed_flow, "scrape_vinted_pool", fake_scrape)

    items, params = seed_flow.build_ranked_pool(_request(), upload_id=7)

    assert params.startswith("search_text=blue+dress")
    assert len(items) == 1


def test_missing_image_id_falls_back_without_native_request(monkeypatch):
    _stub_ranking(monkeypatch)
    monkeypatch.setattr(seed_flow, "get_seed_mode", lambda: "native")
    monkeypatch.setattr(seed_flow, "get_search_by_image_id", lambda uid: None)
    monkeypatch.setattr(seed_flow, "fetch_image_search_page", lambda params: pytest.fail("no image id, no native call"))
    monkeypatch.setattr(seed_flow, "scrape_vinted_pool", lambda params: [_item()])

    items, params = seed_flow.build_ranked_pool(_request(), upload_id=7)

    assert len(items) == 1
    assert params.startswith("search_text=")


def test_keyword_mode_never_looks_up_an_image_id(monkeypatch):
    _stub_ranking(monkeypatch)
    monkeypatch.setattr(seed_flow, "get_seed_mode", lambda: "keyword")
    monkeypatch.setattr(seed_flow, "get_search_by_image_id", lambda uid: pytest.fail("keyword mode skips native"))
    monkeypatch.setattr(seed_flow, "scrape_vinted_pool", lambda params: [_item()])

    items, params = seed_flow.build_ranked_pool(_request(), upload_id=7)

    assert len(items) == 1
    assert params.startswith("search_text=")


def test_keyword_mode_skips_native_seeding_even_when_seed_mode_is_native(monkeypatch):
    seen = {}
    _stub_ranking(monkeypatch, seen)
    monkeypatch.setattr(seed_flow, "get_seed_mode", lambda: "native")
    monkeypatch.setattr(seed_flow, "get_search_by_image_id", lambda uid: pytest.fail("keyword request has no upload"))
    monkeypatch.setattr(seed_flow, "fetch_image_search_page", lambda params: pytest.fail("no native call"))
    monkeypatch.setattr(seed_flow, "scrape_vinted_pool", lambda params: [_item()])

    items, params = seed_flow.build_ranked_pool(_keyword_request(), keyword_mode=True)

    assert params.startswith("search_text=")
    assert len(items) == 1
    assert seen == {"upload_id": None, "keyword_mode": True}


def test_image_request_passes_the_upload_id_to_ranking(monkeypatch):
    seen = {}
    _stub_ranking(monkeypatch, seen)
    monkeypatch.setattr(seed_flow, "get_seed_mode", lambda: "keyword")
    monkeypatch.setattr(seed_flow, "scrape_vinted_pool", lambda params: [_item()])

    seed_flow.build_ranked_pool(_request(), upload_id=7)

    assert seen == {"upload_id": 7, "keyword_mode": False}


def test_prepare_native_seed_stores_the_image_id(monkeypatch):
    monkeypatch.setattr(seed_flow, "get_seed_mode", lambda: "native")
    monkeypatch.setattr(seed_flow, "upload_query_image", lambda contents, content_type: "06_abc")
    stored = {}
    monkeypatch.setattr(seed_flow, "set_search_by_image_id", lambda uid, image_id: stored.update(uid=uid, id=image_id))

    seed_flow.prepare_native_seed(7, b"bytes", "image/png")

    assert stored == {"uid": 7, "id": "06_abc"}


def test_prepare_native_seed_is_best_effort(monkeypatch, caplog):
    monkeypatch.setattr(seed_flow, "get_seed_mode", lambda: "native")
    monkeypatch.setattr(
        seed_flow,
        "upload_query_image",
        lambda contents, content_type: (_ for _ in ()).throw(NativeSearchError("403")),
    )
    monkeypatch.setattr(seed_flow, "set_search_by_image_id", lambda *args: pytest.fail("no id to store"))

    seed_flow.prepare_native_seed(7, b"bytes", "image/jpeg")

    assert "keyword fallback" in caplog.text


def test_prepare_native_seed_skips_upload_in_keyword_mode(monkeypatch):
    monkeypatch.setattr(seed_flow, "get_seed_mode", lambda: "keyword")
    monkeypatch.setattr(seed_flow, "upload_query_image", lambda *args: pytest.fail("keyword mode skips upload"))

    seed_flow.prepare_native_seed(7, b"bytes", "image/jpeg")
