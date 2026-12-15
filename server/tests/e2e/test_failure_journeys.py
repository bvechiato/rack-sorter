"""E2E: failure, validation, rate-limit, and recovery journeys through the real app stack."""

import api.limits as limits
import api.validation as validation
import service.feedback.feedback_flow as feedback_flow
import service.search.anchor as anchor
from tests.e2e.flow_recorder import flow_title

SUITE_TITLE = "Failures & recovery"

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


def _search_keyword(client, **overrides):
    body = dict(KEYWORD_FIELDS)
    body.update(overrides)
    return client.post("/search_keyword", json=body)


def _fetch_more(client, token):
    return client.post("/fetch_more", headers={"X-Session-Token": token})


def _rerank_batch(client, token, feedback):
    return client.post("/rerank_batch", json={"feedback": feedback}, headers={"X-Session-Token": token})


@flow_title("Skip failed or corrupt thumbnails during image search")
def test_fetch_initial_skips_failed_and_corrupt_cdn_images(client, db, vinted, image_cdn, png_bytes):
    """Partial CDN failures (HTTP 500, corrupt bytes, timeout) drop only bad items."""
    token = _analyze(client, png_bytes)
    image_cdn.url_modes = {
        "native-1.jpg": "status_500",
        "native-2.jpg": "corrupt",
        "native-3.jpg": "timeout",
    }

    response = _fetch_initial(client, token)

    assert response.status_code == 200
    urls = [item["url"] for item in response.json()["pool"]]
    assert urls == [f"{vinted.base}/items/native-0", f"{vinted.base}/items/native-4"]
    assert db("SELECT COUNT(*) FROM search_items")[0][0] == 2


@flow_title("Return empty results when all image-search thumbnails fail")
def test_fetch_initial_survives_total_cdn_failure(client, db, vinted, image_cdn, png_bytes):
    """When every candidate thumbnail is corrupt or unreachable, /fetch_initial returns 200 with an empty pool."""
    token = _analyze(client, png_bytes)
    image_cdn.default_mode = "corrupt"

    response = _fetch_initial(client, token)

    assert response.status_code == 200
    assert response.json()["pool"] == []
    assert db("SELECT COUNT(*) FROM search_items")[0][0] == 0


@flow_title("Handle partial and total thumbnail failures during keyword search")
def test_search_keyword_skips_failed_cdn_images_and_survives_total_cdn_failure(client, db, vinted, image_cdn):
    """Keyword search skips partial CDN failures and returns an empty pool on total CDN failure."""
    image_cdn.url_modes = {
        "keyword-0.jpg": "status_500",
        "keyword-1.jpg": "corrupt",
        "keyword-2.jpg": "connection_error",
    }

    partial = _search_keyword(client)

    assert partial.status_code == 200
    urls = [item["url"] for item in partial.json()["pool"]]
    assert urls == [f"{vinted.base}/items/keyword-3", f"{vinted.base}/items/keyword-4"]
    assert db("SELECT COUNT(*) FROM search_items WHERE query_id = 1")[0][0] == 2

    image_cdn.url_modes.clear()
    image_cdn.default_mode = "status_500"

    total = _search_keyword(client)

    assert total.status_code == 200
    assert total.json()["pool"] == []
    assert db("SELECT COUNT(*) FROM search_items WHERE query_id = 2")[0][0] == 0


@flow_title("Skip failed or corrupt thumbnails when loading more results")
def test_fetch_more_skips_failed_cdn_images(client, db, vinted, image_cdn):
    """/fetch_more keeps valid page-2 items when some thumbnails fail or return corrupt bytes."""
    initial = _search_keyword(client)
    assert initial.status_code == 200
    token = initial.json()["token"]
    assert len(initial.json()["pool"]) == 5

    image_cdn.url_modes = {
        "keyword-5.jpg": "status_500",
        "keyword-6.jpg": "corrupt",
        "keyword-7.jpg": "timeout",
    }

    more = _fetch_more(client, token)

    assert more.status_code == 200
    assert more.json() == {"added": 2, "exhausted": False}
    assert db("SELECT COUNT(*) FROM search_items")[0][0] == 7


@flow_title("Return 502 when both image search and keyword fallback fail")
def test_fetch_initial_returns_502_when_native_and_keyword_fallback_both_fail(client, db, vinted, fake_ml, png_bytes):
    """If native image search returns 500 and the keyword fallback returns 502, the client gets 502."""
    token = _analyze(client, png_bytes)
    vinted.native_status = 500
    vinted.keyword_status = 502

    response = _fetch_initial(client, token)

    assert response.status_code == 502
    assert "protection wall" in response.json()["detail"]
    assert db("SELECT COUNT(*) FROM queries")[0][0] == 0


@flow_title("Reject photo upload exceeding maximum size (413)")
def test_analyze_rejects_oversized_upload(client, db, monkeypatch):
    """Uploads exceeding MAX_UPLOAD_BYTES are rejected with 413 before ML or DB writes."""
    monkeypatch.setattr(validation, "MAX_UPLOAD_BYTES", 1024)

    response = client.post(
        "/analyze",
        files={"file": ("huge.png", b"\x89PNG" + b"0" * 2048, "image/png")},
    )

    assert response.status_code == 413
    assert "too large" in response.json()["detail"].lower()
    assert db("SELECT COUNT(*) FROM sessions")[0][0] == 0
    assert db("SELECT COUNT(*) FROM user_uploads")[0][0] == 0


@flow_title("Reject unsupported non-image upload type (415)")
def test_analyze_rejects_wrong_content_type(client, db):
    """Non-image uploads are rejected with 415."""
    response = client.post(
        "/analyze",
        files={"file": ("notes.txt", b"hello world", "text/plain")},
    )

    assert response.status_code == 415
    assert "unsupported file type" in response.json()["detail"].lower()
    assert db("SELECT COUNT(*) FROM sessions")[0][0] == 0


@flow_title("Reject empty or corrupt image uploads (422)")
def test_analyze_rejects_empty_and_corrupt_images(client, db):
    """Empty files and corrupt image bytes are rejected with 422."""
    empty = client.post("/analyze", files={"file": ("empty.png", b"", "image/png")})
    corrupt = client.post("/analyze", files={"file": ("bad.png", b"not-a-valid-image", "image/png")})

    assert empty.status_code == 422
    assert "empty" in empty.json()["detail"].lower()
    assert corrupt.status_code == 422
    assert "not a valid image" in corrupt.json()["detail"].lower()
    assert db("SELECT COUNT(*) FROM sessions")[0][0] == 0
    assert db("SELECT COUNT(*) FROM user_uploads")[0][0] == 0


@flow_title("Return 500 on analysis failure without creating an orphaned session")
def test_analyze_ml_failure_returns_500_without_orphaned_session(client, db, fake_ml, png_bytes, monkeypatch):
    """An ML crash during /analyze returns 500 and creates no orphaned session or upload row."""

    def _boom(_contents):
        raise RuntimeError("DINO inference failed")

    monkeypatch.setattr(anchor, "process_and_normalise", _boom)

    response = client.post("/analyze", files={"file": ("anchor.png", png_bytes("anchor"), "image/png")})

    assert response.status_code == 500
    assert "Analysis crashed" in response.json()["detail"]
    assert db("SELECT COUNT(*) FROM sessions")[0][0] == 0
    assert db("SELECT COUNT(*) FROM user_uploads")[0][0] == 0


@flow_title("Reject empty batch feedback or unknown trait concept (422)")
def test_rerank_batch_rejects_empty_feedback_and_invalid_concept(client, db, vinted, fake_ml):
    """/rerank_batch rejects an empty feedback list and unknown trait concepts with 422."""
    initial = _search_keyword(client)
    assert initial.status_code == 200
    token = initial.json()["token"]
    item_url = initial.json()["pool"][0]["url"]

    empty = _rerank_batch(client, token, [])
    bad_concept = _rerank_batch(
        client,
        token,
        [{"item_url": item_url, "feedback_type": "MORE", "concept": "not_a_trait"}],
    )

    assert empty.status_code == 422
    assert bad_concept.status_code == 422
    assert db("SELECT COUNT(*) FROM rerank_feedback")[0][0] == 0


@flow_title("Reject reranking before an initial search has run (401)")
def test_rerank_batch_rejects_session_without_query(client, vinted, fake_ml, png_bytes):
    """A session with an upload but no search query yet is rejected with 401."""
    token = _analyze(client, png_bytes)

    response = _rerank_batch(
        client,
        token,
        [{"item_url": "https://example.com/item-0", "feedback_type": "MORE"}],
    )

    assert response.status_code == 401
    assert "no search query" in response.json()["detail"]


@flow_title("Keep ratings clean if reranking crashes so the next rating succeeds")
def test_rerank_batch_failure_leaves_no_poison_pill_feedback(client, db, vinted, fake_ml, monkeypatch):
    """A failed /rerank_batch commits zero feedback rows so the next valid rerank succeeds."""
    initial = _search_keyword(client)
    assert initial.status_code == 200
    token = initial.json()["token"]
    item_url = initial.json()["pool"][0]["url"]

    real_rerank = feedback_flow.rerank
    should_fail = {"flag": True}

    def _flaky_rerank(*args, **kwargs):
        if should_fail["flag"]:
            should_fail["flag"] = False
            raise RuntimeError("rerank exploded")
        return real_rerank(*args, **kwargs)

    monkeypatch.setattr(feedback_flow, "rerank", _flaky_rerank)

    failed = _rerank_batch(client, token, [{"item_url": item_url, "feedback_type": "MORE"}])

    assert failed.status_code == 500
    assert "Reranking crashed" in failed.json()["detail"]
    assert db("SELECT COUNT(*) FROM rerank_feedback")[0][0] == 0

    recovered = _rerank_batch(client, token, [{"item_url": item_url, "feedback_type": "MORE"}])

    assert recovered.status_code == 200
    assert len(recovered.json()["pool"]) == 5
    assert db("SELECT COUNT(*) FROM rerank_feedback")[0][0] == 1


@flow_title("Fail soft when next page errors and retry the same page on recovery")
def test_fetch_more_upstream_failure_is_fail_soft_and_preserves_page_cursor(client, db, vinted, fake_ml):
    """A 500 on page 2 returns fail-soft 200 without advancing page_cursor, so retry fetches page 2."""
    initial = _search_keyword(client)
    assert initial.status_code == 200
    token = initial.json()["token"]

    vinted.keyword_status = 500
    failed = _fetch_more(client, token)

    assert failed.status_code == 200
    assert failed.json() == {"added": 0, "exhausted": False}
    assert db("SELECT page_cursor FROM sessions")[0][0] == 1
    assert db("SELECT COUNT(*) FROM search_items")[0][0] == 5

    vinted.keyword_status = 200
    recovered = _fetch_more(client, token)

    assert recovered.status_code == 200
    assert recovered.json() == {"added": 5, "exhausted": False}
    assert db("SELECT page_cursor FROM sessions")[0][0] == 2
    assert db("SELECT COUNT(*) FROM search_items")[0][0] == 10
    pages = [q.get("page") for q in vinted.catalog_queries if q.get("page")]
    assert pages == [["2"], ["2"]]


@flow_title("Enforce search rate limit with 429 and Retry-After header")
def test_search_rate_limit_returns_429_with_retry_after(client, vinted, fake_ml, monkeypatch):
    """Exceeding the search rate limit returns 429 with a Retry-After header."""
    monkeypatch.setitem(limits.IP_LIMITS, "search", 2)
    limits._hits.clear()

    assert _search_keyword(client).status_code == 200
    assert _search_keyword(client).status_code == 200

    limited = _search_keyword(client)

    assert limited.status_code == 429
    assert "Retry-After" in limited.headers
    assert int(limited.headers["Retry-After"]) >= 1
    assert "Too many requests" in limited.json()["detail"]


@flow_title("Reject invalid tokens without spending the global search quota")
def test_invalid_tokens_do_not_consume_global_heavy_rate_limit(client, vinted, fake_ml, monkeypatch):
    """Unauthenticated /fetch_initial and /fetch_more return 401 without spending the heavy global bucket."""
    monkeypatch.setitem(limits.GLOBAL_LIMITS, "heavy", 1)
    limits._hits.clear()

    assert client.post("/fetch_initial", json=KEYWORD_FIELDS).status_code == 401
    assert (
        client.post("/fetch_initial", json=KEYWORD_FIELDS, headers={"X-Session-Token": "rs_unknown"}).status_code == 401
    )
    assert client.post("/fetch_more").status_code == 401
    assert client.post("/fetch_more", headers={"X-Session-Token": "rs_unknown"}).status_code == 401

    # The single global heavy slot is still available for a legitimate search.
    valid = _search_keyword(client)
    assert valid.status_code == 200

    # One more heavy request immediately trips the global limit of 1.
    limited = _search_keyword(client)
    assert limited.status_code == 429
    assert "Retry-After" in limited.headers


@flow_title("Handle trait profile (404) and rerank (empty pool) after 0-item search")
def test_empty_pool_trait_profile_returns_404_and_rerank_batch_returns_empty_pool(client, vinted, fake_ml):
    """After a 0-item search, /trait-profile returns 404 and /rerank_batch returns 200 with an empty pool."""
    vinted.per_page = 0

    initial = _search_keyword(client)
    assert initial.status_code == 200
    body = initial.json()
    assert body["pool"] == []
    token = body["token"]

    profile = client.get("/trait-profile", headers={"X-Session-Token": token})
    assert profile.status_code == 404

    reranked = _rerank_batch(
        client,
        token,
        [{"item_url": "https://example.com/missing", "feedback_type": "MORE"}],
    )
    assert reranked.status_code == 200
    assert reranked.json() == {"pool": [], "token": token}


@flow_title("Preserve special characters in keywords across search and pagination")
def test_special_character_keyword_survives_search_and_fetch_more(client, vinted, fake_ml):
    """Keywords with &, #, and % stay intact across /search_keyword and /fetch_more."""
    keyword = "H&M #vintage 100% linen"

    initial = _search_keyword(client, keyword=keyword, maxPrice="50")
    assert initial.status_code == 200
    token = initial.json()["token"]

    more = _fetch_more(client, token)
    assert more.status_code == 200
    assert more.json() == {"added": 5, "exhausted": False}

    assert len(vinted.catalog_queries) == 2
    assert vinted.catalog_queries[0]["search_text"] == [keyword]
    assert vinted.catalog_queries[0]["price_to"] == ["50"]
    assert vinted.catalog_queries[1]["search_text"] == [keyword]
    assert vinted.catalog_queries[1]["price_to"] == ["50"]
    assert vinted.catalog_queries[1]["page"] == ["2"]
