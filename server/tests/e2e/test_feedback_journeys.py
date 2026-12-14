"""E2E: feedback, paging, undo and trait-profile journeys through the real app stack."""

KEYWORD_FIELDS = {
    "keyword": "blue dress",
    "selectedSizes": "",
    "selectedCategory": "",
    "selectedColors": "",
    "maxPrice": "",
    "selectedConditions": "",
}


def _native_session(client, png_bytes):
    """Run /analyze + /fetch_initial natively; return (token, first-page item urls)."""
    analyze = client.post("/analyze", files={"file": ("anchor.png", png_bytes("anchor"), "image/png")})
    token = analyze.json()["token"]
    response = client.post(
        "/fetch_initial",
        json=KEYWORD_FIELDS,
        headers={"X-Session-Token": token},
    )
    assert response.status_code == 200
    urls = [item["url"] for item in response.json()["pool"]]
    return token, urls


def _rerank(client, token, item_url, feedback_type="MORE", fetch_more=False, **extra):
    body = {"item_url": item_url, "feedback_type": feedback_type, "fetch_more": fetch_more}
    body.update(extra)
    return client.post("/rerank", json=body, headers={"X-Session-Token": token})


def test_rerank_persists_feedback_and_returns_the_reranked_pool(client, db, vinted, fake_ml, png_bytes):
    token, urls = _native_session(client, png_bytes)

    response = _rerank(client, token, urls[0])

    assert response.status_code == 200
    body = response.json()
    assert body["token"] == token
    assert len(body["pool"]) == 5
    feedback = db("SELECT item_url, feedback_type, concept, aesthetic FROM rerank_feedback WHERE query_id = 1")
    assert feedback == [(urls[0], "MORE", None, None)]


def test_trait_feedback_runs_the_trait_lane(client, db, vinted, fake_ml, png_bytes):
    token, urls = _native_session(client, png_bytes)

    response = _rerank(client, token, urls[1], concept="fit")

    assert response.status_code == 200
    assert db("SELECT concept FROM rerank_feedback WHERE query_id = 1")[0][0] == "fit"


def test_first_fetch_more_reuses_the_pool_then_pages_two_to_four(client, db, vinted, fake_ml, png_bytes):
    token, urls = _native_session(client, png_bytes)

    # First native rerank with fetch_more consumes the free reuse (no page fetch).
    first = _rerank(client, token, urls[0], fetch_more=True)
    assert first.status_code == 200
    assert db("SELECT COUNT(*) FROM search_items")[0][0] == 5
    assert db("SELECT first_fetch_skipped FROM sessions")[0][0] == 1

    # Later reranks walk pages 2 and 3 (5 fresh items each).
    assert _rerank(client, token, urls[0], fetch_more=True).status_code == 200
    assert db("SELECT COUNT(*) FROM search_items")[0][0] == 10
    assert _rerank(client, token, urls[0], fetch_more=True).status_code == 200
    assert db("SELECT COUNT(*) FROM search_items")[0][0] == 15

    # Page 4 is the cap: one more page, then exhausted.
    assert _rerank(client, token, urls[0], fetch_more=True).status_code == 200
    assert db("SELECT COUNT(*) FROM search_items")[0][0] == 20
    assert _rerank(client, token, urls[0], fetch_more=True).status_code == 200
    assert db("SELECT COUNT(*) FROM search_items")[0][0] == 20

    pages = [q.get("page") for q in vinted.catalog_queries if q.get("page")]
    assert pages == [["2"], ["3"], ["4"]]


def test_undo_removes_the_last_event_without_fetching(client, db, vinted, fake_ml, png_bytes):
    token, urls = _native_session(client, png_bytes)
    _rerank(client, token, urls[0])

    undo = client.post("/undo_feedback", json={}, headers={"X-Session-Token": token})

    assert undo.status_code == 200
    assert db("SELECT COUNT(*) FROM rerank_feedback WHERE query_id = 1")[0][0] == 0
    assert db("SELECT COUNT(*) FROM search_items")[0][0] == 5
    # No extra catalog page was fetched for the undo.
    assert [q for q in vinted.catalog_queries if q.get("page")] == []

    again = client.post("/undo_feedback", json={}, headers={"X-Session-Token": token})
    assert again.status_code == 404


def test_feedback_last_previews_the_most_recent_event(client, vinted, fake_ml, png_bytes):
    token, urls = _native_session(client, png_bytes)

    before = client.get("/feedback/last", headers={"X-Session-Token": token})
    assert before.status_code == 404

    # Aesthetic events travel on the batch endpoint (the legacy /rerank has no aesthetic field).
    batch = client.post(
        "/rerank_batch",
        json={"feedback": [{"item_url": urls[0], "feedback_type": "MORE", "aesthetic": "flowy"}]},
        headers={"X-Session-Token": token},
    )
    assert batch.status_code == 200

    after = client.get("/feedback/last", headers={"X-Session-Token": token})
    assert after.status_code == 200
    assert after.json() == {"item_url": urls[0], "feedback_type": "MORE", "concept": None, "aesthetic": "flowy"}


def test_trait_profile_returns_pool_axes(client, vinted, fake_ml, png_bytes):
    token, urls = _native_session(client, png_bytes)

    response = client.get("/trait-profile", headers={"X-Session-Token": token})

    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 5
    assert set(body["mean"]) == {"sleeves", "neckline", "length", "pattern", "fit"}
    assert body["item"] is None

    with_item = client.get("/trait-profile", params={"item_url": urls[0]}, headers={"X-Session-Token": token})
    assert with_item.status_code == 200
    assert with_item.json()["item"] is not None


def test_tokens_are_isolated_between_sessions(client, db, vinted, fake_ml):
    first = client.post("/search_keyword", json=KEYWORD_FIELDS).json()["token"]
    second = client.post("/search_keyword", json=KEYWORD_FIELDS).json()["token"]

    urls = [
        item["url"]
        for item in client.post(
            "/rerank",
            json={"item_url": "u1", "feedback_type": "MORE"},
            headers={"X-Session-Token": first},
        ).json()["pool"]
    ]

    assert db("SELECT COUNT(*) FROM rerank_feedback WHERE query_id = 1")[0][0] == 1
    assert db("SELECT COUNT(*) FROM rerank_feedback WHERE query_id = 2")[0][0] == 0
    other = client.get("/feedback/last", headers={"X-Session-Token": second})
    assert other.status_code == 404
    assert urls  # the first session's rerank still returned a pool
