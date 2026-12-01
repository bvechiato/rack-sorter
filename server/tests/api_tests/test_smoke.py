"""HTTP-layer smoke tests for the FastAPI app.

These complement the pure service tests by exercising routing, validation and
the liveness probe. They do not scrape Vinted or load ML models.
"""

import pytest
from fastapi.testclient import TestClient

from api.models import FetchInitialRequest, KeywordSearchRequest
from api.routes import search
from dtos import QueryDTO, SearchItem
from main import app

client = TestClient(app)

_KEYWORD_FIELDS = {
    "keyword": "blue dress",
    "selectedSizes": "",
    "selectedCategory": "",
    "selectedColors": "",
    "maxPrice": "",
    "selectedConditions": "",
}


def test_health_returns_ok():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_analyze_requires_a_file():
    response = client.post("/analyze")
    assert response.status_code == 422


def test_fetch_initial_validates_required_fields():
    response = client.post("/fetch_initial", json={})
    assert response.status_code == 422


def test_fetch_initial_requires_upload_id():
    response = client.post("/fetch_initial", json=_KEYWORD_FIELDS)
    assert response.status_code == 422
    assert any(error["loc"] == ["body", "uploadId"] for error in response.json()["detail"])


def test_fetch_initial_rejects_zero_upload_id():
    response = client.post("/fetch_initial", json={"uploadId": 0, **_KEYWORD_FIELDS})
    assert response.status_code == 422
    assert "uploadId" in response.json()["detail"]


def test_fetch_initial_has_no_mode_field():
    assert "mode" not in FetchInitialRequest.model_fields
    assert FetchInitialRequest(uploadId=7, **_KEYWORD_FIELDS).uploadId == 7


def test_keyword_request_parses_without_an_upload():
    request = KeywordSearchRequest(**_KEYWORD_FIELDS)

    assert "uploadId" not in KeywordSearchRequest.model_fields
    assert not hasattr(request, "uploadId")
    assert request.keyword == "blue dress"


def test_search_keyword_returns_exactly_24_items_without_an_upload(monkeypatch):
    """Keyword mode caps the HTTP response in scrape order and persists upload=None."""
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
        seen["keyword_mode"] = keyword_mode
        seen["body_has_upload"] = "uploadId" in request.model_dump()
        return items, "search_text=blue+dress"

    def fake_save(upload_id, keyword, query_params, ranked):
        seen["saved"] = (upload_id, keyword, query_params, len(ranked))
        return 123

    monkeypatch.setattr(search, "build_ranked_pool", fake_build)
    monkeypatch.setattr(search, "save_query_to_db", fake_save)
    monkeypatch.setattr(search, "reset_page_cursor", lambda query_id: None)
    monkeypatch.setattr(search, "backfill_clip_for_query", lambda query_id: None)

    response = client.post("/search_keyword", json=_KEYWORD_FIELDS)

    assert response.status_code == 200
    body = response.json()
    assert body["query_id"] == 123
    assert len(body["pool"]) == 24
    # No Vinted re-ordering: the first result is the first scraped item, despite
    # carrying the lowest native score.
    assert [item["url"] for item in body["pool"]] == [f"u{n}" for n in range(24)]
    assert seen["keyword_mode"] is True
    assert seen["body_has_upload"] is False
    assert seen["saved"] == (None, "blue+dress", "search_text=blue+dress", 30)


def test_keyword_feedback_with_a_carried_upload_uses_the_query_row(monkeypatch):
    """Both ids may be present on the wire, but the query row decides the anchor."""
    monkeypatch.setattr(
        search,
        "get_query_by_id",
        lambda query_id: QueryDTO(
            id=query_id, search_keyword="blue", query_params="search_text=blue+dress", upload_id=None
        ),
    )
    seen = {}

    def fake_apply(query_id, feedback, fetch_more, *, upload_id=None, schedule_clip_backfill=None):
        seen.update(query_id=query_id, upload_id=upload_id, fetch_more=fetch_more)
        return None

    monkeypatch.setattr(search, "apply_feedback_and_rerank", fake_apply)

    response = client.post(
        "/rerank",
        json={
            "query_id": 7,
            "upload_id": 6,
            "item_url": "u1",
            "feedback_type": "MORE",
        },
    )

    assert response.status_code == 200
    assert seen == {"query_id": 7, "upload_id": None, "fetch_more": True}


def test_batch_rerank_and_undo_resolve_the_same_query_row(monkeypatch):
    monkeypatch.setattr(
        search,
        "get_query_by_id",
        lambda query_id: QueryDTO(
            id=query_id, search_keyword="blue", query_params="search_text=blue+dress", upload_id=None
        ),
    )
    seen = {}

    def fake_apply(query_id, feedback, fetch_more, *, upload_id=None, schedule_clip_backfill=None):
        seen["apply"] = (query_id, upload_id, fetch_more)
        return None

    def fake_undo(query_id, upload_id=None):
        seen["undo"] = (query_id, upload_id)
        return None

    monkeypatch.setattr(search, "apply_feedback_and_rerank", fake_apply)
    monkeypatch.setattr(search, "undo_feedback_and_rerank", fake_undo)

    batch = client.post(
        "/rerank_batch",
        json={
            "query_id": 7,
            "upload_id": 6,
            "feedback": [{"item_url": "u1", "feedback_type": "MORE"}],
        },
    )
    undo = client.post("/undo_feedback", json={"query_id": 7, "upload_id": 6})

    assert batch.status_code == 200
    assert undo.status_code == 200
    assert seen["apply"] == (7, None, True)
    assert seen["undo"] == (7, None)


def test_trait_profile_forwards_item_url(monkeypatch):
    seen = {}

    def fake_profile(query_id, *, item_url=None, upload_id=None):
        seen.update(query_id=query_id, item_url=item_url, upload_id=upload_id)
        return {"count": 0, "mean": {}, "std": {}, "anchor": {}, "item": None}

    monkeypatch.setattr(
        search,
        "get_query_by_id",
        lambda query_id: QueryDTO(
            id=query_id, search_keyword="blue", query_params="search_text=blue+dress", upload_id=None
        ),
    )
    monkeypatch.setattr(search, "build_trait_profile", fake_profile)

    response = client.get("/trait-profile", params={"query_id": 7, "item_url": "u1"})

    assert response.status_code == 200
    assert seen == {"query_id": 7, "item_url": "u1", "upload_id": None}
    assert response.json()["item"] is None


def test_rerank_validates_required_fields():
    response = client.post("/rerank", json={})
    assert response.status_code == 422


def test_rerank_requires_a_session_key():
    response = client.post("/rerank", json={"item_url": "u1", "feedback_type": "MORE"})
    assert response.status_code == 422
    assert "query_id or upload_id" in response.json()["detail"]


def test_rerank_batch_validates_required_fields():
    response = client.post("/rerank_batch", json={})
    assert response.status_code == 422


def test_trait_profile_requires_a_session_key():
    response = client.get("/trait-profile")
    assert response.status_code == 422
    assert "query_id or upload_id" in response.json()["detail"]


def test_undo_feedback_validates_required_fields():
    response = client.post("/undo_feedback", json={})
    assert response.status_code == 422


def test_feedback_last_requires_a_session_key():
    response = client.get("/feedback/last")
    assert response.status_code == 422
    assert "query_id or upload_id" in response.json()["detail"]


@pytest.fixture
def missing_session(monkeypatch):
    """Session resolution fails the way it does for a deleted or never-written query."""

    def missing_query(query_id):
        raise ValueError(f"no query row for id {query_id}")

    def missing_upload(upload_id):
        raise ValueError(f"no query row for upload {upload_id}")

    monkeypatch.setattr(search, "get_query_by_id", missing_query)
    monkeypatch.setattr(search, "get_query_by_upload_id", missing_upload)
    return TestClient(app, raise_server_exceptions=False)


_SESSION_ENDPOINTS = [
    ("post", "/rerank", "json"),
    ("post", "/rerank_batch", "json"),
    ("post", "/undo_feedback", "json"),
    ("get", "/feedback/last", "params"),
    ("get", "/trait-profile", "params"),
]


def _session_request(path: str, session_key: str) -> dict:
    payload = {session_key: 999}
    if path == "/rerank":
        payload.update(item_url="u1", feedback_type="MORE")
    elif path == "/rerank_batch":
        payload["feedback"] = [{"item_url": "u1", "feedback_type": "MORE"}]
    return payload


@pytest.mark.parametrize("method,path,kind", _SESSION_ENDPOINTS)
@pytest.mark.parametrize("session_key", ["query_id", "upload_id"])
def test_unknown_session_key_returns_404(missing_session, method, path, kind, session_key):
    """Every feedback/debug endpoint rejects a stale id before doing any work."""
    response = getattr(missing_session, method)(path, **{kind: _session_request(path, session_key)})

    assert response.status_code == 404
    assert "999" in response.json()["detail"]


def test_stale_query_id_returns_404_even_with_a_present_upload_id(monkeypatch):
    """A query id wins resolution, so a stale one cannot fall back to the upload."""

    def missing_query(query_id):
        raise ValueError(f"stale query {query_id}")

    monkeypatch.setattr(search, "get_query_by_id", missing_query)
    monkeypatch.setattr(
        search,
        "get_query_by_upload_id",
        lambda upload_id: pytest.fail("a query id resolves the session on its own"),
    )
    monkeypatch.setattr(
        search,
        "apply_feedback_and_rerank",
        lambda *args, **kwargs: pytest.fail("no rerank for an unknown session"),
    )

    response = client.post(
        "/rerank",
        json={"query_id": 999, "upload_id": 6, "item_url": "u1", "feedback_type": "MORE"},
    )

    assert response.status_code == 404
    assert "stale query 999" in response.json()["detail"]
