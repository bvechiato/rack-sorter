"""Resilience tests for feedback persistence, scoped scoring, fetch-skip locking, and cache bounds."""

import sqlite3
import threading
import time

import numpy as np
import pytest

import model.repository.feedback as feedback_repo
import service.feedback.aesthetic_scoring as aesthetic_scoring
import service.feedback.feedback_flow as feedback_flow
import service.feedback.pool as pool
import service.feedback.rerank as rerank_module
import service.ml.clip_vectors as clip_vectors
import service.search.scoring as scoring
from dtos import QueryDTO, RerankFeedback, SearchItem
from service.ml.clip_vectors import CLIP_DIM
from service.search.scoring import DINO_DIM


def _one_hot(dim: int, index: int) -> list[float]:
    vec = np.zeros(dim, dtype=float)
    vec[index] = 1.0
    return vec.tolist()


def test_insert_feedback_for_query_propagates_db_errors(monkeypatch):
    class FailingConn:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def cursor(self):
            return self

        def execute(self, sql, params):
            raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(feedback_repo, "db_connection", lambda: FailingConn())

    with pytest.raises(sqlite3.OperationalError, match="database is locked"):
        feedback_repo.insert_feedback_for_query(7, "https://vinted/1", "MORE")


def test_apply_feedback_does_not_persist_poison_pill_when_rerank_fails(monkeypatch):
    stored_feedback: list[RerankFeedback] = []
    pool_items = [SearchItem(title="a", url="u1", image_url="u1.jpg")]

    monkeypatch.setattr(
        feedback_flow,
        "get_query_by_id",
        lambda query_id: QueryDTO(id=query_id, search_keyword="dress", query_params="search_by_image_id=06_abc"),
    )
    monkeypatch.setattr(feedback_flow, "get_results_by_query_id", lambda query_id: list(pool_items))
    monkeypatch.setattr(feedback_flow, "get_feedback_for_query", lambda query_id: list(stored_feedback))
    monkeypatch.setattr(
        feedback_flow,
        "insert_feedback_batch_for_query",
        lambda query_id, events: stored_feedback.extend(events),
    )

    seen_histories: list[list[RerankFeedback]] = []

    def flaky_rerank(items, history, query_id, upload_id=None):
        seen_histories.append(list(history))
        if any(ev.aesthetic == "poison" for ev in history):
            raise ValueError("degenerate aesthetic phrase")
        return list(items)

    monkeypatch.setattr(feedback_flow, "rerank", flaky_rerank)

    # First call fails in rerank -> nothing persisted.
    with pytest.raises(ValueError, match="degenerate aesthetic phrase"):
        feedback_flow.apply_feedback_and_rerank(
            7,
            [RerankFeedback(item_url="u1", feedback_type="MORE", aesthetic="poison")],
        )
    assert stored_feedback == []

    # Subsequent valid call succeeds and is not poisoned by the failed event.
    valid = RerankFeedback(item_url="u1", feedback_type="MORE", aesthetic="minimal")
    result = feedback_flow.apply_feedback_and_rerank(7, [valid])
    assert result.query_id == 7
    assert stored_feedback == [valid]
    assert seen_histories[-1] == [valid]


def test_build_intent_vector_prefers_current_pool_over_global_lookup(monkeypatch):
    anchor = np.asarray(_one_hot(DINO_DIM, 2), dtype=float)
    pool_embedding = _one_hot(DINO_DIM, 0)
    stale_global_embedding = _one_hot(DINO_DIM, 1)

    global_calls = 0

    def fake_global_lookup(url: str) -> SearchItem:
        nonlocal global_calls
        global_calls += 1
        return SearchItem(title="stale", url=url, embedding=stale_global_embedding)

    monkeypatch.setattr(scoring, "get_item_by_url", fake_global_lookup)

    pool_items = [SearchItem(title="fresh", url="https://vinted/item-1", embedding=pool_embedding)]
    fb = [RerankFeedback(item_url="https://vinted/item-1", feedback_type="MORE")]

    intent = scoring.build_intent_vector(anchor, fb, items=pool_items)
    assert global_calls == 0
    assert np.allclose(intent, np.asarray([pool_embedding]))

    # Fallback to global lookup when item is absent from the current pool.
    intent_fallback = scoring.build_intent_vector(
        anchor,
        [RerankFeedback(item_url="https://vinted/other", feedback_type="MORE")],
        items=pool_items,
    )
    assert global_calls == 1
    assert np.allclose(intent_fallback, np.asarray([stale_global_embedding]))


def test_rerank_scopes_visual_feedback_to_current_pool(monkeypatch):
    pool_items = [
        SearchItem(title="a", url="u1", image_url="i1.jpg", embedding=_one_hot(DINO_DIM, 0)),
        SearchItem(title="b", url="u2", image_url="i2.jpg", embedding=_one_hot(DINO_DIM, 1)),
    ]

    # Global table returns u2's vector for u1 — if rerank used global lookup, u2 would win.
    monkeypatch.setattr(
        scoring,
        "get_item_by_url",
        lambda url: SearchItem(title="stale", url=url, embedding=_one_hot(DINO_DIM, 1)),
    )
    monkeypatch.setattr(rerank_module, "visual_anchor", lambda upload_id, batch: np.asarray(_one_hot(DINO_DIM, 2)))

    reranked = rerank_module.rerank(
        pool_items,
        [RerankFeedback(item_url="u1", feedback_type="MORE")],
        query_id=7,
        upload_id=1,
    )
    assert reranked[0].url == "u1"
    assert reranked[0].rerank_score > reranked[1].rerank_score


def test_concurrent_should_skip_first_fetch_skips_only_once(monkeypatch):
    state: dict[int, tuple[int, bool]] = {7: (1, False)}
    monkeypatch.setattr(
        pool,
        "get_query_by_id",
        lambda query_id: QueryDTO(id=query_id, search_keyword="dress", query_params="search_by_image_id=06_abc"),
    )

    def slow_get_state(query_id: int) -> tuple[int, bool]:
        val = state.get(query_id, (1, False))
        # Widen the read-modify-write window to catch an unlocked race.
        time.sleep(0.02)
        return val

    monkeypatch.setattr(pool, "get_page_state_by_query_id", slow_get_state)
    monkeypatch.setattr(
        pool,
        "set_page_state_for_query_id",
        lambda query_id, cursor, skipped: state.__setitem__(query_id, (cursor, bool(skipped))),
    )

    monkeypatch.setattr(
        pool, "fetch_image_search_page", lambda params: pytest.fail("concurrent first fetch must not scrape")
    )
    barrier = threading.Barrier(4)
    results: list[object] = []
    results_lock = threading.Lock()

    def worker():
        barrier.wait()
        res = pool.fetch_more_for_query(7, respect_first_skip=True)
        with results_lock:
            results.append(res)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(results) == 4
    assert all(r.added == 0 and r.exhausted is False for r in results)
    assert state[7] == (1, True)


def test_pool_locks_are_refcounted_and_cleaned_up():
    pool._locks.clear()
    try:
        with pool._query_lock(0, blocking=False) as acquired:
            assert acquired is True
            assert 0 in pool._locks
            with pool._query_lock(0, blocking=False) as overlapping:
                assert overlapping is False
            for query_id in range(1, 50):
                with pool._query_lock(query_id, blocking=False) as ok:
                    assert ok is True
            assert list(pool._locks.keys()) == [0]
        assert pool._locks == {}
    finally:
        pool._locks.clear()


def test_clip_vectors_caches_and_locks_are_bounded(monkeypatch):
    clip_vectors._anchor_cache.clear()
    clip_vectors._locks.clear()
    try:
        monkeypatch.setattr(
            clip_vectors,
            "get_clip_embedding_by_upload_id",
            lambda upload_id: np.full(CLIP_DIM, float(upload_id), dtype=float),
        )
        for upload_id in range(clip_vectors._MAX_CACHE_ENTRIES + 50):
            vec = clip_vectors.get_anchor_clip_embedding(upload_id)
            assert vec is not None
        assert len(clip_vectors._anchor_cache) <= clip_vectors._MAX_CACHE_ENTRIES
        assert 0 not in clip_vectors._anchor_cache

        with clip_vectors._query_lock(0):
            assert 0 in clip_vectors._locks
            for query_id in range(1, 50):
                with clip_vectors._query_lock(query_id):
                    pass
            assert list(clip_vectors._locks.keys()) == [0]
        assert clip_vectors._locks == {}
    finally:
        clip_vectors._anchor_cache.clear()
        clip_vectors._locks.clear()


def test_aesthetic_axis_cache_is_bounded(monkeypatch):
    import service.ml.identifier as identifier

    aesthetic_scoring._axis_cache.clear()
    try:
        monkeypatch.setattr(
            identifier,
            "get_text_embeddings",
            lambda texts: np.array([[1.0, 0.0] for _ in texts], dtype=float),
        )
        for i in range(aesthetic_scoring._MAX_AXIS_CACHE + 50):
            aesthetic_scoring.get_aesthetic_axis(f"style-{i}")
        assert len(aesthetic_scoring._axis_cache) <= aesthetic_scoring._MAX_AXIS_CACHE
    finally:
        aesthetic_scoring._axis_cache.clear()
