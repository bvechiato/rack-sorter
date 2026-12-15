import logging
from unittest.mock import MagicMock

import numpy as np
import pytest

import service.feedback.anchors as anchors
import service.feedback.rerank as ve
import service.search.scoring as scoring
from dtos import RerankFeedback, SearchItem
from service.ml.clip_vectors import CLIP_DIM
from service.search.scoring import DINO_DIM


def _one_hot(dim: int, index: int, sign: float = 1.0) -> list[float]:
    vector = np.zeros(dim)
    vector[index] = sign
    return vector.tolist()


def _diagonal(dim: int) -> list[float]:
    vector = np.zeros(dim)
    vector[0] = vector[1] = 1 / np.sqrt(2)
    return vector.tolist()


def test_build_intent_vector_with_feedback(monkeypatch):
    # anchor embedding
    anchor = np.ones(4)

    # feedback history contains two items; monkeypatch repository.get_item_by_url
    def fake_get_item_by_url(url):
        if url == "u_pos":
            return SearchItem(title="pos", url=url, embedding=[1.0, 1.0, 1.0, 1.0])
        return SearchItem(title="neg", url=url, embedding=[-1.0, -1.0, -1.0, -1.0])

    monkeypatch.setattr(scoring, "get_item_by_url", fake_get_item_by_url)

    feedback_history = [
        RerankFeedback(item_url="u_pos", feedback_type="MORE"),
        RerankFeedback(item_url="u_neg", feedback_type="LESS"),
    ]

    intent = ve.build_intent_vector(anchor, feedback_history)
    assert intent.shape == (1, 4)


def test_rerank_simple(monkeypatch):
    prev = [
        SearchItem(title="a", url="u1", embedding=[1, 0, 0], similarity_score=0.5),
        SearchItem(title="b", url="u2", embedding=[0, 1, 0], similarity_score=0.9),
    ]
    monkeypatch.setattr(ve, "build_intent_vector", lambda anchor, fb, items=None: np.array([[1.0, 0.0, 0.0]]))
    monkeypatch.setattr(ve, "visual_anchor", lambda upload_id, items: np.array([[1.0, 0.0, 0.0]]))

    reranked = ve.rerank(prev, [], query_id=7, upload_id=1)

    assert len(reranked) == 2
    assert reranked[0].embedding == [1, 0, 0]


def test_rerank_with_feedback_history(monkeypatch):
    items = [
        SearchItem(title="a", url="u1", image_url="i1", embedding=_one_hot(DINO_DIM, 0), similarity_score=0.5),
        SearchItem(title="b", url="u2", image_url="i2", embedding=_one_hot(DINO_DIM, 1), similarity_score=0.9),
    ]

    def fake_get_item_by_url(url):
        if url == "u1":
            return SearchItem(title="a", url=url, embedding=_one_hot(DINO_DIM, 0))
        return SearchItem(title="b", url=url, embedding=_one_hot(DINO_DIM, 1))

    monkeypatch.setattr(scoring, "get_item_by_url", fake_get_item_by_url)
    monkeypatch.setattr(ve, "visual_anchor", lambda upload_id, batch: np.asarray([_one_hot(DINO_DIM, 0)]))

    reranked = ve.rerank(items, [RerankFeedback(item_url="u1", feedback_type="MORE")], query_id=7, upload_id=1)

    assert reranked[0].url == "u1"
    assert reranked[0].rerank_score >= reranked[1].rerank_score


def test_keyword_rerank_without_feedback_uses_the_pool_mean_as_anchor(monkeypatch):
    """With no upload, the neutral DINO anchor is the normalised pool mean."""
    items = [
        SearchItem(title="a", url="a", embedding=_one_hot(DINO_DIM, 0)),
        SearchItem(title="b", url="b", embedding=_one_hot(DINO_DIM, 1)),
        SearchItem(title="diagonal", url="c", embedding=_diagonal(DINO_DIM)),
    ]
    captured = {}

    def capture_anchor(upload_id, batch):
        captured["upload_id"] = upload_id
        return anchors.visual_anchor(upload_id, batch)

    monkeypatch.setattr(ve, "visual_anchor", capture_anchor)

    reranked = ve.rerank(items, [], query_id=7, upload_id=None)

    assert captured["upload_id"] is None
    # The mean of e0, e1 and (e0+e1)/sqrt2 points along the diagonal.
    assert reranked[0].url == "c"
    assert reranked[0].rerank_score == pytest.approx(1.0)
    assert reranked[1].rerank_score == pytest.approx(reranked[2].rerank_score)


def test_keyword_more_less_intent_is_built_from_the_pool_mean(monkeypatch):
    """MORE/LESS steer from the pool mean when there is no upload vector."""
    items = [
        SearchItem(title="a", url="a", embedding=_one_hot(DINO_DIM, 0)),
        SearchItem(title="b", url="b", embedding=_one_hot(DINO_DIM, 1)),
    ]
    by_url = {item.url: item for item in items}
    monkeypatch.setattr(
        scoring,
        "get_item_by_url",
        lambda url: SearchItem(title=url, url=url, embedding=by_url[url].embedding),
    )
    captured = {}

    def capture_anchor(upload_id, batch):
        captured["upload_id"] = upload_id
        return anchors.visual_anchor(upload_id, batch)

    monkeypatch.setattr(ve, "visual_anchor", capture_anchor)

    history = [
        RerankFeedback(item_url="a", feedback_type="MORE"),
        RerankFeedback(item_url="b", feedback_type="LESS"),
    ]
    reranked = ve.rerank(items, history, query_id=7, upload_id=None)

    assert captured["upload_id"] is None
    assert [item.url for item in reranked] == ["a", "b"]
    assert reranked[0].rerank_score > reranked[1].rerank_score


def test_keyword_trait_direction_comes_from_the_pool_mean_clip_vector(monkeypatch):
    """Trait steering compares the clicked CLIP vector with the pool mean, not an upload."""
    axis = np.asarray(_one_hot(CLIP_DIM, 0))
    items = [
        SearchItem(
            title="forward",
            url="forward",
            embedding=_diagonal(DINO_DIM),
            clip_embedding=_one_hot(CLIP_DIM, 0),
        ),
        SearchItem(
            title="middle",
            url="middle",
            embedding=_diagonal(DINO_DIM),
            clip_embedding=_one_hot(CLIP_DIM, 1),
        ),
        SearchItem(
            title="backward",
            url="backward",
            embedding=_diagonal(DINO_DIM),
            clip_embedding=_one_hot(CLIP_DIM, 0, sign=-1.0),
        ),
    ]
    captured = {}

    def capture_trait_anchor(upload_id, batch):
        captured["upload_id"] = upload_id
        return anchors.trait_anchor(upload_id, batch)

    monkeypatch.setattr(ve, "visual_anchor", anchors.visual_anchor)
    monkeypatch.setattr(ve, "trait_anchor", capture_trait_anchor)
    monkeypatch.setattr(ve.traits, "get_trait_axes", lambda: {"sleeves": axis})

    history = [RerankFeedback(item_url="forward", feedback_type="MORE", concept="sleeves")]
    reranked = ve.rerank(items, history, query_id=7, upload_id=None)

    # The pool mean is e1, so the clicked e0 vector is "more sleeves" on that axis.
    assert captured["upload_id"] is None
    assert reranked[0].url == "forward"
    assert reranked[-1].url == "backward"
    assert reranked[0].rerank_score > reranked[1].rerank_score


def test_trait_feedback_is_skipped_when_the_clip_anchor_is_missing(monkeypatch, caplog):
    """A missing CLIP anchor drops only the trait lane, not the whole rerank."""
    items = [
        SearchItem(
            title="diagonal",
            url="diagonal",
            embedding=_diagonal(DINO_DIM),
            clip_embedding=_one_hot(CLIP_DIM, 0),
        ),
        SearchItem(
            title="aligned",
            url="aligned",
            embedding=_one_hot(DINO_DIM, 0),
            clip_embedding=_one_hot(CLIP_DIM, 1),
        ),
    ]
    monkeypatch.setattr(
        ve,
        "visual_anchor",
        lambda upload_id, batch: np.asarray([_one_hot(DINO_DIM, 0)]),
    )
    monkeypatch.setattr(ve, "ensure_clip_embeddings", lambda batch, query_id: (0, 0))
    monkeypatch.setattr(
        ve,
        "trait_anchor",
        lambda upload_id, batch: (_ for _ in ()).throw(ValueError("anchor CLIP embedding unavailable for upload 1")),
    )
    monkeypatch.setattr(ve.traits, "get_trait_axes", lambda: {"sleeves": np.asarray(_one_hot(CLIP_DIM, 0))})
    trait_modifiers = MagicMock()
    monkeypatch.setattr(ve, "apply_trait_modifiers", trait_modifiers)

    history = [RerankFeedback(item_url="diagonal", feedback_type="MORE", concept="sleeves")]
    with caplog.at_level(logging.WARNING, logger="service.feedback.rerank"):
        reranked = ve.rerank(items, history, query_id=7, upload_id=1)

    trait_modifiers.assert_not_called()
    assert "Trait feedback ignored" in caplog.text
    # The visual lane still ranks against the upload's DINO anchor.
    assert [item.url for item in reranked] == ["aligned", "diagonal"]
    assert reranked[0].rerank_score == pytest.approx(1.0)
