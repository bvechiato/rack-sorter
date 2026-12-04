"""Tests for feedback_flow orchestration, including the cadence-neutral undo path."""

from unittest.mock import MagicMock

import pytest

import service.feedback_flow as mod
from dtos import QueryDTO, SearchItem


def _item(url: str) -> SearchItem:
    return SearchItem(title=url, url=url, image_url=f"{url}.jpg")


def _stub_query(monkeypatch, params="search_by_image_id=06_abc"):
    monkeypatch.setattr(
        mod,
        "get_query_by_id",
        lambda query_id: QueryDTO(
            id=query_id, search_keyword="blue", query_params=params, upload_id=6
        ),
    )


def _item_response(items) -> list[dict]:
    """Stand-in for to_ItemResponse that returns Pydantic-valid dicts."""
    return [
        {
            "title": i.title,
            "url": i.url,
            "image_url": i.image_url,
            "similarity_score": getattr(i, "similarity_score", 0.0) or 0.0,
        }
        for i in items
    ]


def test_undo_deletes_last_event_and_reranks_without_fetch_more(monkeypatch):
    deleted = MagicMock(return_value=True)
    monkeypatch.setattr(mod, "delete_last_feedback_for_query", deleted)
    monkeypatch.setattr(mod, "get_results_by_query_id", lambda query_id: {_item("a")})
    monkeypatch.setattr(mod, "get_feedback_for_query", lambda query_id: [])
    reranked = MagicMock(return_value=[_item("a")])
    monkeypatch.setattr(mod, "rerank", reranked)
    monkeypatch.setattr(mod, "to_ItemResponse", _item_response)
    _stub_query(monkeypatch)
    # If undo ever pulled a page, this would record the call and fail the assertion.
    fetch_more = MagicMock()
    monkeypatch.setattr(mod, "fetch_more_for_query", fetch_more)

    result = mod.undo_feedback_and_rerank(7, upload_id=6)

    deleted.assert_called_once_with(7)
    reranked.assert_called_once()
    assert reranked.call_args.args[2] == 7
    assert reranked.call_args.kwargs["upload_id"] == 6
    fetch_more.assert_not_called()
    assert result.query_id == 7
    assert len(result.pool) == 1


def test_undo_raises_when_no_feedback_to_delete(monkeypatch):
    monkeypatch.setattr(mod, "delete_last_feedback_for_query", lambda query_id: False)

    with pytest.raises(ValueError, match="no feedback to undo"):
        mod.undo_feedback_and_rerank(7)


def test_apply_feedback_returns_ranked_pool(monkeypatch):
    from api.models import FeedbackEvent

    inserted = MagicMock()
    monkeypatch.setattr(mod, "insert_feedback_for_query", inserted)
    monkeypatch.setattr(mod, "fetch_more_for_query", MagicMock())
    monkeypatch.setattr(mod, "get_results_by_query_id", lambda query_id: {_item("a")})
    monkeypatch.setattr(mod, "get_feedback_for_query", lambda query_id: [])
    monkeypatch.setattr(mod, "rerank", lambda items, fb, query_id, upload_id=None: items)
    monkeypatch.setattr(mod, "to_ItemResponse", _item_response)
    _stub_query(monkeypatch)

    result = mod.apply_feedback_and_rerank(
        7,
        [FeedbackEvent(item_url="a", feedback_type="MORE", concept="sleeves")],
        fetch_more=False,
    )

    inserted.assert_called_once()
    assert inserted.call_args.args[0] == 7
    assert result.query_id == 7
    assert len(result.pool) == 1


def test_first_native_feedback_reuses_the_pool_and_caps_the_response(monkeypatch):
    from api.models import FeedbackEvent

    _stub_query(monkeypatch)
    monkeypatch.setattr(mod, "insert_feedback_for_query", MagicMock())
    monkeypatch.setattr(mod, "get_feedback_for_query", lambda query_id: [])
    monkeypatch.setattr(mod, "get_results_by_query_id", lambda query_id: [_item(f"u{n}") for n in range(30)])
    monkeypatch.setattr(mod, "rerank", lambda items, fb, query_id, upload_id=None: items)
    monkeypatch.setattr(mod, "to_ItemResponse", _item_response)
    monkeypatch.setattr(mod, "should_skip_first_fetch", MagicMock(return_value=True))
    fetch_more = MagicMock()
    monkeypatch.setattr(mod, "fetch_more_for_query", fetch_more)

    result = mod.apply_feedback_and_rerank(
        7,
        [FeedbackEvent(item_url="u0", feedback_type="MORE")],
        fetch_more=True,
        upload_id=6,
    )

    fetch_more.assert_not_called()
    assert len(result.pool) == 24


def test_later_feedback_fetches_a_page_and_schedules_clip_backfill(monkeypatch):
    from api.models import FeedbackEvent

    _stub_query(monkeypatch)
    monkeypatch.setattr(mod, "insert_feedback_for_query", MagicMock())
    monkeypatch.setattr(mod, "get_feedback_for_query", lambda query_id: [])
    monkeypatch.setattr(mod, "get_results_by_query_id", lambda query_id: [_item("a")])
    monkeypatch.setattr(mod, "rerank", lambda items, fb, query_id, upload_id=None: items)
    monkeypatch.setattr(mod, "to_ItemResponse", _item_response)
    monkeypatch.setattr(mod, "should_skip_first_fetch", MagicMock(return_value=False))
    monkeypatch.setattr(mod, "fetch_more_for_query", MagicMock(return_value=3))
    schedule = MagicMock()

    mod.apply_feedback_and_rerank(
        7,
        [FeedbackEvent(item_url="a", feedback_type="MORE")],
        fetch_more=True,
        schedule_clip_backfill=schedule,
    )

    schedule.assert_called_once_with()


def test_keyword_feedback_caps_the_response_but_reranks_the_full_pool(monkeypatch):
    from api.models import FeedbackEvent

    _stub_query(monkeypatch, params="search_text=blue+dress")
    monkeypatch.setattr(mod, "insert_feedback_for_query", MagicMock())
    monkeypatch.setattr(mod, "get_feedback_for_query", lambda query_id: [])
    items = [_item(f"u{n}") for n in range(30)]
    monkeypatch.setattr(mod, "get_results_by_query_id", lambda query_id: items)
    seen = {}

    def fake_rerank(pool, history, query_id, upload_id=None):
        seen["reranked"] = len(pool)
        return pool

    monkeypatch.setattr(mod, "rerank", fake_rerank)
    monkeypatch.setattr(mod, "to_ItemResponse", _item_response)

    result = mod.apply_feedback_and_rerank(
        7,
        [FeedbackEvent(item_url="u0", feedback_type="MORE")],
        fetch_more=False,
    )

    assert seen["reranked"] == 30
    assert len(result.pool) == 24


def test_feedback_and_undo_are_keyed_by_query_not_upload(monkeypatch):
    """Even with an upload id present, every feedback operation uses the query id."""
    from api.models import FeedbackEvent

    _stub_query(monkeypatch, params="search_text=blue+dress")
    insert = MagicMock()
    delete = MagicMock(return_value=True)
    fetch_more = MagicMock(return_value=1)
    seen = {}

    monkeypatch.setattr(mod, "insert_feedback_for_query", insert)
    monkeypatch.setattr(mod, "get_feedback_for_query", lambda query_id: seen.setdefault("history", []))
    monkeypatch.setattr(mod, "get_results_by_query_id", lambda query_id: seen.setdefault("items", [_item("a")]))
    monkeypatch.setattr(mod, "delete_last_feedback_for_query", delete)
    monkeypatch.setattr(mod, "should_skip_first_fetch", lambda query_id: seen.update(skip=query_id) or False)
    monkeypatch.setattr(mod, "fetch_more_for_query", fetch_more)

    def capture_rerank(items, fb, query_id, upload_id=None):
        seen["rerank"] = (query_id, upload_id)
        return items

    monkeypatch.setattr(mod, "rerank", capture_rerank)
    monkeypatch.setattr(mod, "to_ItemResponse", _item_response)

    event = FeedbackEvent(item_url="a", feedback_type="MORE", concept="sleeves")
    applied = mod.apply_feedback_and_rerank(
        77, [event], fetch_more=False, upload_id=6
    )
    undone = mod.undo_feedback_and_rerank(77, upload_id=6)

    assert insert.call_args.args[0] == 77
    assert delete.call_args.args == (77,)
    assert seen["rerank"] == (77, 6)
    assert applied.query_id == 77
    assert undone.query_id == 77
    # Undo itself never fetches a page.
    fetch_more.assert_not_called()
