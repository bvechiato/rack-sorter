"""E2E: initial search journeys (native, keyword fallback, keyword-only, guards)."""

from api.tokens import hash_token
from tests.e2e.flow_recorder import flow_title

SUITE_TITLE = "Initial search"
SETUP_PATHS = {"/analyze"}

KEYWORD_FIELDS = {
    "keyword": "blue dress",
    "selectedSizes": "",
    "selectedCategory": "",
    "selectedColors": "",
    "maxPrice": "",
    "selectedConditions": "",
}


def _analyze(client, png_bytes, seed="anchor"):
    response = client.post("/analyze", files={"file": (f"{seed}.png", png_bytes(seed), "image/png")})
    assert response.status_code == 200
    return response.json()["token"]


def _fetch_initial(client, token, **overrides):
    body = dict(KEYWORD_FIELDS)
    body.update(overrides)
    return client.post("/fetch_initial", json=body, headers={"X-Session-Token": token})


@flow_title("Image search ranks by Vinted similarity and saves pool")
def test_fetch_initial_native_orders_by_vinted_score_and_persists_the_full_pool(client, db, vinted, fake_ml, png_bytes):
    token = _analyze(client, png_bytes)

    response = _fetch_initial(client, token)

    assert response.status_code == 200
    body = response.json()
    assert body["token"] == token
    urls = [item["url"] for item in body["pool"]]
    # Native order is Vinted's ordinal score (native-0 = highest), never exposed as a field.
    assert urls == [f"{vinted.base}/items/native-{n}" for n in range(5)]
    assert all(item["rerank_score"] is None for item in body["pool"])

    queries = db("SELECT upload_id, search_keyword, query_params FROM queries")
    assert queries[0][0] == 1
    assert queries[0][1] == "blue+dress"
    assert queries[0][2] == "search_by_image_id=06_stub"
    assert db("SELECT COUNT(*) FROM search_items WHERE query_id = 1")[0][0] == 5
    assert db("SELECT embedding IS NOT NULL FROM search_items LIMIT 1")[0][0] == 1
    sessions = db("SELECT query_id, page_cursor FROM sessions WHERE token_hash = ?", (hash_token(token),))
    assert sessions == [(1, 1)]

    # Native search hit the stub catalog with the image id, no search_text.
    assert vinted.catalog_queries[0].get("search_by_image_id") == ["06_stub"]
    assert "search_text" not in vinted.catalog_queries[0]


@flow_title("Fall back to keyword search when Vinted image search fails")
def test_fetch_initial_falls_back_to_keyword_when_native_fails(client, db, vinted, fake_ml, png_bytes):
    token = _analyze(client, png_bytes)
    vinted.native_status = 500

    response = _fetch_initial(client, token)

    assert response.status_code == 200
    body = response.json()
    urls = [item["url"] for item in body["pool"]]
    assert len(urls) == 5
    query_params = db("SELECT query_params FROM queries")[0][0]
    assert query_params.startswith("search_text=blue+dress")
    assert db("SELECT COUNT(*) FROM search_items")[0][0] == 5


@flow_title("Keyword-only search creates session and saves pool")
def test_search_keyword_mints_a_token_without_an_upload(client, db, vinted, fake_ml):
    response = client.post("/search_keyword", json=KEYWORD_FIELDS)

    assert response.status_code == 200
    body = response.json()
    assert body["token"].startswith("rs_")
    urls = [item["url"] for item in body["pool"]]
    assert len(urls) == 5  # scrape order, capped at 24
    assert db("SELECT upload_id FROM queries")[0][0] is None
    sessions = db("SELECT token_hash, upload_id, query_id FROM sessions")
    assert sessions == [(hash_token(body["token"]), None, 1)]
    assert vinted.catalog_queries[0].get("search_text") == ["blue dress"]  # parse_qs decodes '+'


@flow_title("Use keyword scraper when keyword seed mode is enabled")
def test_fetch_initial_uses_the_keyword_scraper_in_keyword_seed_mode(
    client, db, vinted, fake_ml, png_bytes, monkeypatch
):
    monkeypatch.setenv("RS_SEED_MODE", "keyword")
    token = _analyze(client, png_bytes)

    response = _fetch_initial(client, token)

    assert response.status_code == 200
    assert db("SELECT query_params FROM queries")[0][0].startswith("search_text=")
    assert len(db("SELECT url FROM search_items")) == 5


@flow_title("Return 502 error when Vinted keyword catalog blocks request")
def test_keyword_catalog_non_200_returns_502(client, vinted, fake_ml):
    vinted.keyword_status = 502

    response = client.post("/search_keyword", json=KEYWORD_FIELDS)

    assert response.status_code == 502
    assert "protection wall" in response.json()["detail"]


@flow_title("Reject requests with missing or unknown session token (401)")
def test_session_endpoints_reject_a_missing_or_unknown_token(client):
    missing = client.post("/fetch_initial", json=KEYWORD_FIELDS)
    unknown = client.post("/fetch_initial", json=KEYWORD_FIELDS, headers={"X-Session-Token": "rs_unknown"})

    assert missing.status_code == 401
    assert "session token is required" in missing.json()["detail"]
    assert unknown.status_code == 401
    assert "invalid or revoked" in unknown.json()["detail"]


@flow_title("Reject image search on a keyword-only session (401)")
def test_fetch_initial_rejects_a_session_without_an_upload(client, vinted, fake_ml):
    """A keyword session has no upload, so the image-only endpoint rejects it."""
    token = client.post("/search_keyword", json=KEYWORD_FIELDS).json()["token"]

    response = _fetch_initial(client, token)

    assert response.status_code == 401
    assert "no upload" in response.json()["detail"]


@flow_title("Return 404 when session points to a missing query")
def test_stale_query_returns_404(client, db, vinted, fake_ml, monkeypatch):
    monkeypatch.setenv("RS_SEED_MODE", "keyword")
    token = client.post("/search_keyword", json=KEYWORD_FIELDS).json()["token"]
    db("DELETE FROM queries")

    response = client.get("/feedback/last", headers={"X-Session-Token": token})

    assert response.status_code == 404
    assert "No query found" in response.json()["detail"]


@flow_title("Reject image search with missing required fields (422)")
def test_fetch_initial_validates_required_fields(client):
    response = client.post("/fetch_initial", json={})

    assert response.status_code == 422
