"""E2E: concurrent multi-user sessions through the real app stack.

Exercises the single-process, single-machine concurrency envelope (~5 concurrent users):
parallel uploads, image & keyword searches, overlapping rerank + fetch_more calls,
undo isolation, and event-loop responsiveness while a slow search is in flight.
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

from api.routes import search as search_route
from api.tokens import hash_token
from tests.e2e.flow_recorder import flow_title

SUITE_TITLE = "Concurrent users"

KEYWORD_FIELDS = {
    "keyword": "blue dress",
    "selectedSizes": "",
    "selectedCategory": "",
    "selectedColors": "",
    "maxPrice": "",
    "selectedConditions": "",
}


@flow_title("Five concurrent users search, rate, load more, and undo without cross-talk")
def test_multiple_users_search_rerank_fetch_more_and_undo_concurrently(client, db, vinted, fake_ml, png_bytes):
    """5 concurrent users (3 image-seeded, 2 keyword-only) run full journeys without lock errors or cross-talk."""
    user_count = 5
    barrier = threading.Barrier(user_count, timeout=15)

    def run_user(user_idx: int) -> dict[str, object]:
        image_mode = user_idx < 3
        barrier.wait()

        if image_mode:
            analyze = client.post(
                "/analyze",
                files={"file": (f"anchor-{user_idx}.png", png_bytes(f"user-{user_idx}"), "image/png")},
            )
            assert analyze.status_code == 200, f"user {user_idx} analyze failed: {analyze.text}"
            token = analyze.json()["token"]
            body = {**KEYWORD_FIELDS, "keyword": f"jacket {user_idx}"}
            initial = client.post("/fetch_initial", json=body, headers={"X-Session-Token": token})
            assert initial.status_code == 200, f"user {user_idx} fetch_initial failed: {initial.text}"
            pool = initial.json()["pool"]
        else:
            body = {**KEYWORD_FIELDS, "keyword": f"coat {user_idx}"}
            initial = client.post("/search_keyword", json=body)
            assert initial.status_code == 200, f"user {user_idx} search_keyword failed: {initial.text}"
            payload = initial.json()
            token = payload["token"]
            pool = payload["pool"]

        assert len(pool) == 5
        chosen_url = pool[user_idx % len(pool)]["url"]
        headers = {"X-Session-Token": token}

        # Mirror the real client: fire /rerank_batch and /fetch_more concurrently.
        with ThreadPoolExecutor(max_workers=2) as pair_pool:
            rerank_future = pair_pool.submit(
                client.post,
                "/rerank_batch",
                json={
                    "feedback": [{"item_url": chosen_url, "feedback_type": "MORE", "aesthetic": f"style-{user_idx}"}]
                },
                headers=headers,
            )
            fetch_more_future = pair_pool.submit(client.post, "/fetch_more", headers=headers)
            rerank_resp = rerank_future.result()
            fetch_more_resp = fetch_more_future.result()

        assert rerank_resp.status_code == 200, f"user {user_idx} rerank failed: {rerank_resp.text}"
        assert fetch_more_resp.status_code == 200, f"user {user_idx} fetch_more failed: {fetch_more_resp.text}"

        # Each user's undo preview reflects only their own feedback event.
        last_fb = client.get("/feedback/last", headers=headers)
        assert last_fb.status_code == 200
        assert last_fb.json()["item_url"] == chosen_url
        assert last_fb.json()["aesthetic"] == f"style-{user_idx}"

        if image_mode:
            profile = client.get("/trait-profile", params={"item_url": chosen_url}, headers=headers)
            assert profile.status_code == 200
            assert profile.json()["count"] >= 5

        undo = client.post("/undo_feedback", json={}, headers=headers)
        assert undo.status_code == 200

        after_undo = client.get("/feedback/last", headers=headers)
        assert after_undo.status_code == 404

        return {"user_idx": user_idx, "token": token, "image_mode": image_mode}

    with ThreadPoolExecutor(max_workers=user_count) as executor:
        futures = [executor.submit(run_user, idx) for idx in range(user_count)]
        results = [f.result() for f in futures]

    tokens = [str(r["token"]) for r in results]
    assert len(set(tokens)) == user_count

    # DB integrity: 5 isolated sessions, 5 queries, 3 uploads, 0 leftover feedback rows.
    sessions = db("SELECT token_hash, upload_id, query_id FROM sessions")
    assert len(sessions) == user_count
    assert {row[0] for row in sessions} == {hash_token(t) for t in tokens}
    assert len({row[2] for row in sessions}) == user_count
    assert db("SELECT COUNT(*) FROM user_uploads")[0][0] == 3
    assert db("SELECT COUNT(*) FROM queries")[0][0] == user_count
    assert db("SELECT COUNT(*) FROM rerank_feedback")[0][0] == 0


@flow_title("Keep health checks and other users' ratings responsive during a slow search")
def test_health_and_other_users_stay_responsive_during_slow_search(client, vinted, fake_ml, png_bytes, monkeypatch):
    """While User A's /fetch_initial is blocked in the worker pool, User B's /health and /rerank_batch still complete."""
    # Set up User A (uploaded photo, about to search) and User B (already has an active search session).
    user_a_token = client.post("/analyze", files={"file": ("a.png", png_bytes("user-a"), "image/png")}).json()["token"]

    user_b_search = client.post("/search_keyword", json={**KEYWORD_FIELDS, "keyword": "user b boots"})
    assert user_b_search.status_code == 200
    user_b_token = user_b_search.json()["token"]
    user_b_item = user_b_search.json()["pool"][0]["url"]

    search_started = threading.Event()
    release_search = threading.Event()
    real_build = search_route.build_ranked_pool

    def slow_build_ranked_pool(request, keyword_mode=False, upload_id=None):
        search_started.set()
        assert release_search.wait(timeout=10), "timed out waiting for concurrent user requests to complete"
        return real_build(request, keyword_mode=keyword_mode, upload_id=upload_id)

    monkeypatch.setattr(search_route, "build_ranked_pool", slow_build_ranked_pool)

    with ThreadPoolExecutor(max_workers=2) as executor:
        user_a_future = executor.submit(
            client.post,
            "/fetch_initial",
            json={**KEYWORD_FIELDS, "keyword": "user a jacket"},
            headers={"X-Session-Token": user_a_token},
        )
        assert search_started.wait(timeout=5), "User A's /fetch_initial never entered build_ranked_pool"

        # While User A's search is mid-flight, /health and User B's /rerank_batch must succeed immediately.
        health_resp = client.get("/health")
        assert health_resp.status_code == 200

        user_b_rerank = client.post(
            "/rerank_batch",
            json={"feedback": [{"item_url": user_b_item, "feedback_type": "MORE"}]},
            headers={"X-Session-Token": user_b_token},
        )
        assert user_b_rerank.status_code == 200
        assert len(user_b_rerank.json()["pool"]) == 5

        release_search.set()
        user_a_resp = user_a_future.result(timeout=10)

    assert user_a_resp.status_code == 200
    assert len(user_a_resp.json()["pool"]) == 5
