"""Anchor selection for image vs keyword searches (no models, no network)."""

import numpy as np
import pytest

import service.feedback.anchors as anchors
from dtos import SearchItem
from service.ml.clip_vectors import CLIP_DIM
from service.search.scoring import DINO_DIM


def _one_hot(dim: int, index: int, sign: float = 1.0) -> list[float]:
    vector = np.zeros(dim)
    vector[index] = sign
    return vector.tolist()


def _item(url: str, embedding=None, clip_embedding=None) -> SearchItem:
    return SearchItem(title=url, url=url, embedding=embedding, clip_embedding=clip_embedding)


def test_visual_anchor_uses_the_upload_vector(monkeypatch):
    seen = []
    vector = _one_hot(DINO_DIM, 0)

    def fake_get(uid):
        seen.append(uid)
        return vector

    monkeypatch.setattr(anchors, "get_embedding_by_upload_id", fake_get)

    anchor = anchors.visual_anchor(7, [])

    assert seen == [7]
    assert np.allclose(anchor, np.asarray(vector).reshape(1, -1))


def test_visual_anchor_rejects_a_wrong_dimensional_upload_vector(monkeypatch):
    monkeypatch.setattr(anchors, "get_embedding_by_upload_id", lambda uid: [1.0, 0.0])

    with pytest.raises(ValueError, match="DINO anchor"):
        anchors.visual_anchor(7, [])


def test_visual_anchor_without_upload_is_the_normalised_pool_mean():
    items = [
        _item("e0", embedding=_one_hot(DINO_DIM, 0)),
        _item("e1", embedding=_one_hot(DINO_DIM, 1)),
    ]

    anchor = anchors.visual_anchor(None, items)

    expected = np.zeros(DINO_DIM)
    expected[0] = expected[1] = 1 / np.sqrt(2)
    assert np.allclose(anchor, expected.reshape(1, -1))


def test_visual_anchor_ignores_missing_and_malformed_pool_vectors():
    items = [
        _item("valid", embedding=_one_hot(DINO_DIM, 0)),
        _item("short", embedding=[1.0, 0.0]),
        _item("zero", embedding=np.zeros(DINO_DIM).tolist()),
        _item("none", embedding=None),
    ]

    anchor = anchors.visual_anchor(None, items)

    assert np.allclose(anchor, np.asarray(_one_hot(DINO_DIM, 0)).reshape(1, -1))


def test_trait_anchor_uses_the_upload_clip_vector(monkeypatch):
    vector = _one_hot(CLIP_DIM, 1)
    monkeypatch.setattr(anchors, "get_anchor_clip_embedding", lambda uid: vector)

    anchor = anchors.trait_anchor(7, [])

    assert np.allclose(anchor, np.asarray(vector).reshape(1, -1))


def test_trait_anchor_rejects_a_wrong_dimensional_upload_vector(monkeypatch):
    monkeypatch.setattr(anchors, "get_anchor_clip_embedding", lambda uid: [1.0, 0.0])

    with pytest.raises(ValueError, match="CLIP anchor"):
        anchors.trait_anchor(7, [])


def test_trait_anchor_without_upload_is_the_normalised_pool_mean():
    items = [
        _item("e0", clip_embedding=_one_hot(CLIP_DIM, 0)),
        _item("e1", clip_embedding=_one_hot(CLIP_DIM, 1)),
    ]

    anchor = anchors.trait_anchor(None, items)

    expected = np.zeros(CLIP_DIM)
    expected[0] = expected[1] = 1 / np.sqrt(2)
    assert np.allclose(anchor, expected.reshape(1, -1))


def test_visual_anchor_without_usable_vectors_is_neutral():
    anchor = anchors.visual_anchor(None, [_item("empty")])

    assert np.allclose(anchor, np.zeros((1, DINO_DIM)))


def test_trait_anchor_without_usable_vectors_fails_loudly():
    with pytest.raises(ValueError, match="no usable CLIP vectors"):
        anchors.trait_anchor(None, [_item("empty")])
