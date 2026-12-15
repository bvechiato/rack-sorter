"""E2E: feedback, paging, undo and trait-profile journeys through the real app stack."""

from tests.e2e.flow_recorder import flow_title

SUITE_TITLE = "Feedback, paging & undo"
SETUP_PATHS = {"/analyze", "/fetch_initial", "/search_keyword"}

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


def _rerank(client, token, item_url, feedback_type="MORE", **extra):
    body = {"item_url": item_url, "feedback_type": feedback_type}
    body.update(extra)
    return client.post("/rerank", json=body, headers={"X-Session-Token": token})


def _fetch_more(client, token):
    return client.post("/fetch_more", headers={"X-Session-Token": token})


@flow_title("Rating an item saves feedback and reranks results")
def test_rerank_persists_feedback_and_returns_the_reranked_pool(client, db, vinted, fake_ml, png_bytes):
    token, urls = _native_session(client, png_bytes)

    response = _rerank(client, token, urls[0])

    assert response.status_code == 200
    body = response.json()
    assert body["token"] == token
    assert len(body["pool"]) == 5
    feedback = db("SELECT item_url, feedback_type, concept, aesthetic FROM rerank_feedback WHERE query_id = 1")
    assert feedback == [(urls[0], "MORE", None, None)]


@flow_title("Trait adjustment steers results along physical trait lane")
def test_trait_feedback_runs_the_trait_lane(client, db, vinted, fake_ml, png_bytes):
    token, urls = _native_session(client, png_bytes)

    response = _rerank(client, token, urls[1], concept="fit")

    assert response.status_code == 200
    assert db("SELECT concept FROM rerank_feedback WHERE query_id = 1")[0][0] == "fit"


@flow_title("Fetch-more reuses initial pool first, then loads pages 2–4")
def test_first_fetch_more_reuses_the_pool_then_pages_two_to_four(client, db, vinted, fake_ml, png_bytes):
    token, urls = _native_session(client, png_bytes)

    # First native /fetch_more consumes the free reuse (no page fetch).
    first = _fetch_more(client, token)
    assert first.status_code == 200
    assert first.json() == {"added": 0, "exhausted": False}
    assert db("SELECT COUNT(*) FROM search_items")[0][0] == 5
    assert db("SELECT first_fetch_skipped FROM sessions")[0][0] == 1

    # Later /fetch_more calls walk pages 2 and 3 (5 fresh items each).
    page2 = _fetch_more(client, token)
    assert page2.status_code == 200
    assert page2.json() == {"added": 5, "exhausted": False}
    assert db("SELECT COUNT(*) FROM search_items")[0][0] == 10

    # A subsequent rerank picks up the newly fetched items without fetching again.
    reranked = _rerank(client, token, urls[0])
    assert reranked.status_code == 200
    assert len(reranked.json()["pool"]) == 10

    page3 = _fetch_more(client, token)
    assert page3.status_code == 200
    assert page3.json() == {"added": 5, "exhausted": False}
    assert db("SELECT COUNT(*) FROM search_items")[0][0] == 15

    # Page 4 is the cap: one more page (exhausted=True), then exhausted no-op.
    page4 = _fetch_more(client, token)
    assert page4.status_code == 200
    assert page4.json() == {"added": 5, "exhausted": True}
    assert db("SELECT COUNT(*) FROM search_items")[0][0] == 20

    past_cap = _fetch_more(client, token)
    assert past_cap.status_code == 200
    assert past_cap.json() == {"added": 0, "exhausted": True}
    assert db("SELECT COUNT(*) FROM search_items")[0][0] == 20

    pages = [q.get("page") for q in vinted.catalog_queries if q.get("page")]
    assert pages == [["2"], ["3"], ["4"]]


@flow_title("Undo removes last rating and reranks without fetching")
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


@flow_title("Preview most recent rating for undo")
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
    assert after.json() == {
        "item_url": urls[0],
        "feedback_type": "MORE",
        "concept": None,
        "aesthetic": "flowy",
        "brand": None,
    }


@flow_title("Load trait-axis debug radar for pool and item")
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


@flow_title("Isolate ratings and undo history between different sessions")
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


@flow_title("Exclude and restore brands as lossless feedback")
def test_brand_exclusion_filters_and_restores_without_rescraping(client, db, vinted, fake_ml, png_bytes):
    token = client.post("/analyze", files={"file": ("anchor.png", png_bytes("anchor"), "image/png")}).json()["token"]
    initial = client.post(
        "/fetch_initial",
        json={**KEYWORD_FIELDS, "excludedBrands": ["Shein"]},
        headers={"X-Session-Token": token},
    )
    assert initial.status_code == 200
    initial_brands = [item["brand"] for item in initial.json()["pool"]]
    assert "Shein" not in initial_brands
    assert "Primark" in initial_brands
    # The full pool is still stored in SQLite so un-excluding Shein restores it losslessly.
    assert db("SELECT COUNT(*) FROM search_items WHERE query_id = 1")[0][0] == 5

    # Exclude Primark via /rerank_batch.
    excluded = client.post(
        "/rerank_batch",
        json={"feedback": [{"item_url": "", "feedback_type": "LESS", "brand": "Primark"}]},
        headers={"X-Session-Token": token},
    )
    assert excluded.status_code == 200
    assert "Primark" not in [item["brand"] for item in excluded.json()["pool"]]

    # Restore Shein via MORE feedback (last-write-wins).
    restored = client.post(
        "/rerank_batch",
        json={"feedback": [{"item_url": "", "feedback_type": "MORE", "brand": "Shein"}]},
        headers={"X-Session-Token": token},
    )
    assert restored.status_code == 200
    restored_brands = [item["brand"] for item in restored.json()["pool"]]
    assert "Shein" in restored_brands
    assert "Primark" not in restored_brands
