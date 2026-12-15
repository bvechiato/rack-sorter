import logging

import numpy as np
import pytest

from dtos import SearchItem
from service.feedback import anchors, profile
from service.ml.clip_vectors import CLIP_DIM


def _axes():
    # Six 2-d axes; only the first two are asserted on.
    return {
        key: np.array([1.0, 0.0]) if i == 0 else np.array([0.0, 1.0]) for i, key in enumerate(profile.traits.TRAIT_KEYS)
    }


def _items():
    return [
        SearchItem(title="right", url="right", clip_embedding=[1.0, 0.0], embedding=[0.0, 1.0]),
        SearchItem(title="up", url="up", clip_embedding=[0.0, 1.0], embedding=[0.0, 1.0]),
        SearchItem(title="left", url="left", clip_embedding=[-1.0, 0.0], embedding=[0.0, 1.0]),
    ]


def _stub_pool(monkeypatch, items):
    monkeypatch.setattr(profile, "get_results_by_query_id", lambda query_id: items)
    monkeypatch.setattr(profile, "ensure_clip_embeddings", lambda items, query_id: (0, 0))


def _clip_axis(index, sign=1.0):
    axis = np.zeros(CLIP_DIM)
    axis[index] = sign
    return axis


def _clip_axes():
    return {key: _clip_axis(index) for index, key in enumerate(profile.traits.TRAIT_KEYS)}


def _clip_items():
    return [
        SearchItem(title="forward", url="forward", clip_embedding=_clip_axis(0).tolist()),
        SearchItem(title="other", url="other", clip_embedding=_clip_axis(1).tolist()),
    ]


def test_profile_reports_pool_spread_anchor_and_item(monkeypatch):
    monkeypatch.setattr(profile.traits, "get_trait_axes", _axes)
    monkeypatch.setattr(profile, "trait_anchor", lambda upload_id, items: np.array([[0.0, 1.0]]))
    _stub_pool(monkeypatch, _items())

    result = profile.build_trait_profile(7, item_url="right", upload_id=1)

    assert result["count"] == 3
    assert result["mean"]["sleeves"] == pytest.approx(0.0)
    assert result["std"]["sleeves"] == pytest.approx(np.sqrt(2 / 3))
    # Anchor points along the second axis, so it is neutral on the first.
    assert result["anchor"]["sleeves"] == pytest.approx(0.0)
    assert result["item"]["sleeves"] == pytest.approx(1.0)


def test_profile_only_returns_item_scores_when_the_url_is_in_the_pool(monkeypatch):
    monkeypatch.setattr(profile.traits, "get_trait_axes", _axes)
    monkeypatch.setattr(profile, "trait_anchor", lambda upload_id, items: np.array([[0.0, 1.0]]))
    _stub_pool(monkeypatch, _items())

    assert profile.build_trait_profile(7, item_url="missing", upload_id=1)["item"] is None
    assert profile.build_trait_profile(7, upload_id=1)["item"] is None


def test_profile_fails_loudly_without_vectors(monkeypatch):
    monkeypatch.setattr(profile.traits, "get_trait_axes", _axes)
    monkeypatch.setattr(profile, "trait_anchor", lambda upload_id, items: np.array([[0.0, 1.0]]))
    _stub_pool(
        monkeypatch,
        [SearchItem(title="x", url="x", clip_embedding=None)],
    )

    with pytest.raises(ValueError, match="no candidates with CLIP vectors"):
        profile.build_trait_profile(7, upload_id=1)


def test_keyword_profile_uses_pool_mean_clip_anchor_and_query_keyed_backfill(monkeypatch):
    """No upload: the radar's anchor is the normalised mean of the stored pool vectors."""

    def one_hot(index, sign=1.0):
        vector = np.zeros(CLIP_DIM)
        vector[index] = sign
        return vector.tolist()

    items = [
        SearchItem(title="forward", url="forward", clip_embedding=one_hot(0)),
        SearchItem(title="orthogonal", url="orthogonal", clip_embedding=one_hot(1)),
        SearchItem(title="backward", url="backward", clip_embedding=one_hot(0, sign=-1.0)),
    ]
    axes_512 = {
        "sleeves": np.asarray(one_hot(0)),
        "neckline": np.asarray(one_hot(1)),
        "length": np.zeros(CLIP_DIM),
        "pattern": np.zeros(CLIP_DIM),
        "fit": np.zeros(CLIP_DIM),
    }
    monkeypatch.setattr(profile.traits, "get_trait_axes", lambda: axes_512)
    monkeypatch.setattr(profile, "get_results_by_query_id", lambda query_id: items)
    seen = {}

    def capture_backfill(batch, query_id):
        seen["backfill_query_id"] = query_id
        return 0, 0

    monkeypatch.setattr(profile, "ensure_clip_embeddings", capture_backfill)

    result = profile.build_trait_profile(7, upload_id=None)

    assert seen["backfill_query_id"] == 7
    # e0 + e1 - e0 points along e1: neutral on sleeves, fully positive on neckline.
    assert result["anchor"]["sleeves"] == pytest.approx(0.0)
    assert result["anchor"]["neckline"] == pytest.approx(1.0)
    assert np.allclose(anchors.trait_anchor(None, items), np.asarray(one_hot(1)).reshape(1, -1))


def test_missing_image_anchor_clip_uses_a_neutral_zero_anchor(monkeypatch, caplog):
    """A missing/degenerate photo vector must not take the debug radar down."""
    monkeypatch.setattr(profile.traits, "get_trait_axes", _clip_axes)

    def missing_anchor(upload_id, items):
        raise ValueError(f"anchor CLIP embedding unavailable for upload {upload_id}")

    monkeypatch.setattr(profile, "trait_anchor", missing_anchor)
    _stub_pool(monkeypatch, _clip_items())

    with caplog.at_level(logging.WARNING, logger="service.feedback.profile"):
        result = profile.build_trait_profile(7, upload_id=1)

    assert result["count"] == 2
    assert all(value == pytest.approx(0.0) for value in result["anchor"].values())
    assert "neutral origin" in caplog.text


def test_cancelling_keyword_pool_clip_vectors_use_a_neutral_zero_anchor(monkeypatch):
    """Opposing pool vectors average to zero; the radar still returns zeros, not a crash."""
    monkeypatch.setattr(profile.traits, "get_trait_axes", _clip_axes)
    items = [
        SearchItem(title="forward", url="forward", clip_embedding=_clip_axis(0).tolist()),
        SearchItem(title="backward", url="backward", clip_embedding=_clip_axis(0, sign=-1.0).tolist()),
    ]
    _stub_pool(monkeypatch, items)

    result = profile.build_trait_profile(7, upload_id=None)

    assert result["count"] == 2
    assert all(value == pytest.approx(0.0) for value in result["anchor"].values())


def test_profile_still_fails_without_any_candidate_clip_vectors(monkeypatch):
    """The neutral-anchor fallback does not excuse a pool with no vectors to score."""
    monkeypatch.setattr(profile.traits, "get_trait_axes", _clip_axes)
    monkeypatch.setattr(profile, "trait_anchor", lambda upload_id, items: np.zeros((1, CLIP_DIM)))
    _stub_pool(monkeypatch, [SearchItem(title="x", url="x", clip_embedding=None)])

    with pytest.raises(ValueError, match="no candidates with CLIP vectors"):
        profile.build_trait_profile(7, upload_id=None)
