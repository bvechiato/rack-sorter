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
        "get_query_by_upload_id",
        lambda upload_id: QueryDTO(id=7, search_keyword="blue", query_params=params),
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
    monkeypatch.setattr(mod, "delete_last_feedback_for_upload", deleted)
    monkeypatch.setattr(mod, "get_results_by_upload_id", lambda uid: {_item("a")})
    monkeypatch.setattr(mod, "get_feedback_for_upload", lambda uid: [])
    reranked = MagicMock(return_value=[_item("a")])
    monkeypatch.setattr(mod, "rerank", reranked)
    monkeypatch.setattr(mod, "to_ItemResponse", _item_response)
    _stub_query(monkeypatch)
    # If undo ever pulled a page, this would record the call and fail the assertion.
    fetch_more = MagicMock()
    monkeypatch.setattr(mod, "fetch_more_for_upload", fetch_more)

    result = mod.undo_feedback_and_rerank(6)

    deleted.assert_called_once_with(6)
    reranked.assert_called_once()
    fetch_more.assert_not_called()
    assert len(result.pool) == 1


def test_undo_raises_when_no_feedback_to_delete(monkeypatch):
    monkeypatch.setattr(mod, "delete_last_feedback_for_upload", lambda uid: False)

    with pytest.raises(ValueError, match="no feedback to undo"):
        mod.undo_feedback_and_rerank(6)


def test_apply_feedback_returns_ranked_pool(monkeypatch):
    from api.models import FeedbackEvent

    inserted = MagicMock()
    monkeypatch.setattr(mod, "insert_rerank_feedback", inserted)
    monkeypatch.setattr(mod, "fetch_more_for_upload", MagicMock())
    monkeypatch.setattr(mod, "get_results_by_upload_id", lambda uid: {_item("a")})
    monkeypatch.setattr(mod, "get_feedback_for_upload", lambda uid: [])
    monkeypatch.setattr(mod, "rerank", lambda items, fb, upload_id: items)
    monkeypatch.setattr(mod, "to_ItemResponse", _item_response)
    _stub_query(monkeypatch)

    result = mod.apply_feedback_and_rerank(
        6,
        [FeedbackEvent(item_url="a", feedback_type="MORE", concept="sleeves")],
        fetch_more=False,
    )

    inserted.assert_called_once()
    assert len(result.pool) == 1


def test_first_native_feedback_reuses_the_pool_and_caps_the_response(monkeypatch):
    from api.models import FeedbackEvent

    _stub_query(monkeypatch)
    monkeypatch.setattr(mod, "insert_rerank_feedback", MagicMock())
    monkeypatch.setattr(mod, "get_feedback_for_upload", lambda uid: [])
    monkeypatch.setattr(mod, "get_results_by_upload_id", lambda uid: [_item(f"u{n}") for n in range(30)])
    monkeypatch.setattr(mod, "rerank", lambda items, fb, upload_id: items)
    monkeypatch.setattr(mod, "to_ItemResponse", _item_response)
    monkeypatch.setattr(mod, "should_skip_first_fetch", MagicMock(return_value=True))
    fetch_more = MagicMock()
    monkeypatch.setattr(mod, "fetch_more_for_upload", fetch_more)

    result = mod.apply_feedback_and_rerank(
        6,
        [FeedbackEvent(item_url="u0", feedback_type="MORE")],
        fetch_more=True,
    )

    fetch_more.assert_not_called()
    assert len(result.pool) == 24


def test_later_feedback_fetches_a_page_and_schedules_clip_backfill(monkeypatch):
    from api.models import FeedbackEvent

    _stub_query(monkeypatch)
    monkeypatch.setattr(mod, "insert_rerank_feedback", MagicMock())
    monkeypatch.setattr(mod, "get_feedback_for_upload", lambda uid: [])
    monkeypatch.setattr(mod, "get_results_by_upload_id", lambda uid: [_item("a")])
    monkeypatch.setattr(mod, "rerank", lambda items, fb, upload_id: items)
    monkeypatch.setattr(mod, "to_ItemResponse", _item_response)
    monkeypatch.setattr(mod, "should_skip_first_fetch", MagicMock(return_value=False))
    monkeypatch.setattr(mod, "fetch_more_for_upload", MagicMock(return_value=3))
    schedule = MagicMock()

    mod.apply_feedback_and_rerank(
        6,
        [FeedbackEvent(item_url="a", feedback_type="MORE")],
        fetch_more=True,
        schedule_clip_backfill=schedule,
    )

    schedule.assert_called_once_with()


def test_keyword_feedback_keeps_the_full_pool(monkeypatch):
    from api.models import FeedbackEvent

    _stub_query(monkeypatch, params="search_text=blue+dress")
    monkeypatch.setattr(mod, "insert_rerank_feedback", MagicMock())
    monkeypatch.setattr(mod, "get_feedback_for_upload", lambda uid: [])
    monkeypatch.setattr(mod, "get_results_by_upload_id", lambda uid: [_item(f"u{n}") for n in range(20)])
    monkeypatch.setattr(mod, "rerank", lambda items, fb, upload_id: items)
    monkeypatch.setattr(mod, "to_ItemResponse", _item_response)

    result = mod.apply_feedback_and_rerank(
        6,
        [FeedbackEvent(item_url="u0", feedback_type="MORE")],
        fetch_more=False,
    )

    assert len(result.pool) == 20
