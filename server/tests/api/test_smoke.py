"""HTTP-layer smoke tests for the FastAPI app.

These complement the pure service tests by exercising routing, validation and
the liveness probe. They do not scrape Vinted or load ML models. Session tokens
are stubbed at the repository boundary: no real database is touched here.
"""

import pytest
from fastapi.testclient import TestClient

from api.models import FetchInitialRequest, FetchInitialResponse, KeywordSearchRequest
from api.routes import search
from api.tokens import hash_token
from dtos import FetchMoreResult, QueryDTO, SearchItem, SessionDTO
from main import app
from model.repository.session import UnknownTokenError

client = TestClient(app)

TOKEN = "rs_test_token"
HEADERS = {"X-Session-Token": TOKEN}

_KEYWORD_FIELDS = {
    "keyword": "blue dress",
    "selectedSizes": "",
    "selectedCategory": "",
    "selectedColors": "",
    "maxPrice": "",
    "selectedConditions": "",
}


def _session(*, session_id=1, query_id=7, upload_id=None):
    return SessionDTO(
        id=session_id,
        token_hash=hash_token(TOKEN),
        upload_id=upload_id,
        query_id=query_id,
    )


def _stub_session(monkeypatch, session):
    monkeypatch.setattr(search, "get_session_by_token_hash", lambda token_hash: session)


def _stub_query(monkeypatch, upload_id=None):
    monkeypatch.setattr(
        search,
        "get_query_by_id",
        lambda query_id: QueryDTO(
            id=query_id, search_keyword="blue", query_params="search_text=blue+dress", upload_id=upload_id
        ),
    )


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


def test_fetch_initial_requires_a_session_token():
    response = client.post("/fetch_initial", json=_KEYWORD_FIELDS)
    assert response.status_code == 401
    assert "session token is required" in response.json()["detail"]


def test_fetch_initial_rejects_an_unknown_token(monkeypatch):
    def missing(token_hash):
        raise UnknownTokenError("no active session for that token")

    monkeypatch.setattr(search, "get_session_by_token_hash", missing)
    response = client.post("/fetch_initial", json=_KEYWORD_FIELDS, headers=HEADERS)
    assert response.status_code == 401
    assert "invalid or revoked" in response.json()["detail"]


def test_fetch_initial_has_no_upload_field():
    assert "uploadId" not in FetchInitialRequest.model_fields
    request = FetchInitialRequest(**_KEYWORD_FIELDS)
    assert request.keyword == "blue dress"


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

    def fake_build(request, *, keyword_mode=False, upload_id=None):
        seen["keyword_mode"] = keyword_mode
        return items, "search_text=blue+dress"

    def fake_save(upload_id, keyword, query_params, ranked):
        seen["saved"] = (upload_id, keyword, query_params, len(ranked))
        return 123

    monkeypatch.setattr(search, "build_ranked_pool", fake_build)
    monkeypatch.setattr(search, "save_query_to_db", fake_save)
    monkeypatch.setattr(search, "reset_page_cursor", lambda query_id: None)
    monkeypatch.setattr(search, "backfill_clip_for_query", lambda query_id: None)
    monkeypatch.setattr(search, "new_token", lambda: TOKEN)
    monkeypatch.setattr(search, "create_session", lambda *args, **kwargs: None)

    response = client.post("/search_keyword", json=_KEYWORD_FIELDS)

    assert response.status_code == 200
    body = response.json()
    assert body["token"] == TOKEN
    assert len(body["pool"]) == 24
    # No Vinted re-ordering: the first result is the first scraped item, despite
    # carrying the lowest native score.
    assert [item["url"] for item in body["pool"]] == [f"u{n}" for n in range(24)]
    assert seen["keyword_mode"] is True
    assert seen["saved"] == (None, "blue+dress", "search_text=blue+dress", 30)


def test_feedback_uses_the_query_row_anchor(monkeypatch):
    """No client-supplied upload id exists; the anchor comes from the query row."""
    _stub_session(monkeypatch, _session(query_id=7, upload_id=None))
    _stub_query(monkeypatch)
    seen = {}

    def fake_apply(query_id, feedback, *, upload_id=None):
        seen.update(query_id=query_id, upload_id=upload_id)
        return FetchInitialResponse(pool=[], query_id=query_id)

    monkeypatch.setattr(search, "apply_feedback_and_rerank", fake_apply)

    response = client.post(
        "/rerank",
        json={"item_url": "u1", "feedback_type": "MORE"},
        headers=HEADERS,
    )

    assert response.status_code == 200
    assert seen == {"query_id": 7, "upload_id": None}


def test_batch_rerank_and_undo_resolve_the_same_query_row(monkeypatch):
    _stub_session(monkeypatch, _session(query_id=7))
    _stub_query(monkeypatch)
    seen = {}

    def fake_apply(query_id, feedback, *, upload_id=None):
        seen["apply"] = (query_id, upload_id)
        return FetchInitialResponse(pool=[], query_id=query_id)

    def fake_undo(query_id, upload_id=None):
        seen["undo"] = (query_id, upload_id)
        return FetchInitialResponse(pool=[], query_id=query_id)

    monkeypatch.setattr(search, "apply_feedback_and_rerank", fake_apply)
    monkeypatch.setattr(search, "undo_feedback_and_rerank", fake_undo)

    batch = client.post(
        "/rerank_batch",
        json={"feedback": [{"item_url": "u1", "feedback_type": "MORE"}]},
        headers=HEADERS,
    )
    undo = client.post("/undo_feedback", json={}, headers=HEADERS)

    assert batch.status_code == 200
    assert undo.status_code == 200
    assert seen["apply"] == (7, None)
    assert seen["undo"] == (7, None)


def test_fetch_more_returns_added_and_exhausted(monkeypatch):
    _stub_session(monkeypatch, _session(query_id=7))
    _stub_query(monkeypatch)
    seen = {}

    def fake_fetch_more(query_id, *, schedule_clip_backfill=None):
        seen["query_id"] = query_id
        return FetchMoreResult(added=12, exhausted=False)

    monkeypatch.setattr(search, "fetch_more_pool", fake_fetch_more)

    response = client.post("/fetch_more", headers=HEADERS)

    assert response.status_code == 200
    assert response.json() == {"added": 12, "exhausted": False}
    assert seen == {"query_id": 7}


def test_trait_profile_forwards_item_url(monkeypatch):
    seen = {}
    _stub_session(monkeypatch, _session(query_id=7))
    _stub_query(monkeypatch)

    def fake_profile(query_id, *, item_url=None, upload_id=None):
        seen.update(query_id=query_id, item_url=item_url, upload_id=upload_id)
        return {"count": 0, "mean": {}, "std": {}, "anchor": {}, "item": None}

    monkeypatch.setattr(search, "build_trait_profile", fake_profile)

    response = client.get("/trait-profile", params={"item_url": "u1"}, headers=HEADERS)

    assert response.status_code == 200
    assert seen == {"query_id": 7, "item_url": "u1", "upload_id": None}
    assert response.json()["item"] is None


def test_session_tokens_are_isolated(monkeypatch):
    """Two tokens resolve to two different sessions; neither can name the other's id."""
    other_token = "rs_other_token"
    queries = {hash_token(TOKEN): 7, hash_token(other_token): 8}

    def lookup(token_hash):
        return SessionDTO(id=1, token_hash=token_hash, upload_id=None, query_id=queries[token_hash])

    monkeypatch.setattr(search, "get_session_by_token_hash", lookup)
    monkeypatch.setattr(search, "get_query_by_id", lambda query_id: QueryDTO(id=query_id, search_keyword="blue"))
    seen = {}

    def fake_apply(query_id, feedback, *, upload_id=None):
        seen.setdefault("queries", []).append(query_id)
        return FetchInitialResponse(pool=[], query_id=query_id)

    monkeypatch.setattr(search, "apply_feedback_and_rerank", fake_apply)
    body = {"item_url": "u1", "feedback_type": "MORE"}

    first = client.post("/rerank", json=body, headers=HEADERS)
    second = client.post("/rerank", json=body, headers={"X-Session-Token": other_token})

    assert first.status_code == second.status_code == 200
    assert seen["queries"] == [7, 8]


def test_rerank_validates_required_fields():
    response = client.post("/rerank", json={})
    assert response.status_code == 422


def test_rerank_requires_a_session_token():
    response = client.post("/rerank", json={"item_url": "u1", "feedback_type": "MORE"})
    assert response.status_code == 401
    assert "session token is required" in response.json()["detail"]


def test_rerank_batch_validates_required_fields():
    response = client.post("/rerank_batch", json={})
    assert response.status_code == 422


def test_trait_profile_requires_a_session_token():
    response = client.get("/trait-profile")
    assert response.status_code == 401
    assert "session token is required" in response.json()["detail"]


def test_undo_feedback_requires_a_session_token():
    response = client.post("/undo_feedback", json={})
    assert response.status_code == 401
    assert "session token is required" in response.json()["detail"]


def test_feedback_last_requires_a_session_token():
    response = client.get("/feedback/last")
    assert response.status_code == 401
    assert "session token is required" in response.json()["detail"]


@pytest.fixture
def unknown_token(monkeypatch):
    def missing(token_hash):
        raise UnknownTokenError("no active session for that token")

    monkeypatch.setattr(search, "get_session_by_token_hash", missing)
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def missing_session(monkeypatch):
    """A valid token whose query row is gone behaves like a deleted session."""
    _stub_session(monkeypatch, _session(query_id=999))

    def missing_query(query_id):
        raise ValueError(f"no query row for id {query_id}")

    monkeypatch.setattr(search, "get_query_by_id", missing_query)
    return TestClient(app, raise_server_exceptions=False)


_SESSION_ENDPOINTS = [
    ("post", "/rerank", "json"),
    ("post", "/rerank_batch", "json"),
    ("post", "/fetch_more", "json"),
    ("post", "/undo_feedback", "json"),
    ("get", "/feedback/last", "params"),
    ("get", "/trait-profile", "params"),
]


def _session_request(path: str) -> dict:
    if path == "/rerank":
        return {"item_url": "u1", "feedback_type": "MORE"}
    if path == "/rerank_batch":
        return {"feedback": [{"item_url": "u1", "feedback_type": "MORE"}]}
    return {}


def _call(test_client, method, path, kind, **kwargs):
    return getattr(test_client, method)(path, **{kind: _session_request(path)}, **kwargs)


@pytest.mark.parametrize("method,path,kind", _SESSION_ENDPOINTS)
def test_session_endpoints_reject_a_missing_token(method, path, kind):
    response = _call(client, method, path, kind)

    assert response.status_code == 401
    assert "session token is required" in response.json()["detail"]


@pytest.mark.parametrize("method,path,kind", _SESSION_ENDPOINTS)
def test_session_endpoints_reject_an_unknown_token(unknown_token, method, path, kind):
    response = _call(unknown_token, method, path, kind, headers=HEADERS)

    assert response.status_code == 401
    assert "invalid or revoked" in response.json()["detail"]


@pytest.mark.parametrize("method,path,kind", _SESSION_ENDPOINTS)
def test_unknown_query_returns_404(missing_session, method, path, kind):
    """Every feedback/debug endpoint rejects a stale query before doing any work."""
    response = _call(missing_session, method, path, kind, headers=HEADERS)

    assert response.status_code == 404
    assert "999" in response.json()["detail"]
