import numpy as np
import torch

import service.ml.identifier as identifier


class FakeImage:
    def convert(self, _mode):
        return self


class FakeProcessor:
    def __call__(self, **kwargs):
        return {"text": kwargs.get("text"), "images": kwargs.get("images")}


class FakeModel:
    def __init__(self):
        self.text_calls = 0
        self.logit_scale = torch.tensor(0.0)

    def get_text_features(self, **_inputs):
        self.text_calls += 1
        return torch.tensor([[1.0, 0.0], [0.0, 1.0]], dtype=torch.float32)


def test_zero_shot_classification_filters_below_threshold(monkeypatch):
    monkeypatch.setattr(identifier, "rank_candidates_by_text", lambda image, tags: np.array([0.6, 0.2, 0.1, 0.1]))

    result = identifier.zero_shot_classification(FakeImage(), ["shirt", "pants", "jacket", "coat"], limit=3)

    assert result["archetype"] == "shirt"
    assert result["classified_tags"] == ["shirt", "pants", "jacket"]


def test_zero_shot_classification_deduplicates_candidates(monkeypatch):
    monkeypatch.setattr(identifier, "rank_candidates_by_text", lambda image, tags: np.array([0.9, 0.9, 0.5, 0.5]))

    result = identifier.zero_shot_classification(FakeImage(), ["shirt", "shirt", "jacket", "jacket"], limit=4)

    assert result["classified_tags"] == ["shirt", "jacket"]
    assert len(set(identifier.CANDIDATE_TAGS)) == len(identifier.CANDIDATE_TAGS)


def test_text_embeddings_are_cached_per_label_tuple(monkeypatch):
    model = FakeModel()
    monkeypatch.setattr(identifier, "processor", FakeProcessor())
    monkeypatch.setattr(identifier, "model", model)
    monkeypatch.setattr(identifier, "_text_embeddings_cache", {})

    first = identifier.get_text_embeddings(["a", "b"])
    second = identifier.get_text_embeddings(["a", "b"])
    identifier.get_text_embeddings(["different"])

    assert np.array_equal(first, second)
    assert model.text_calls == 2  # two distinct vocabularies, not three calls


def test_extract_tags_from_image_builds_expected_payload(monkeypatch):
    monkeypatch.setattr(identifier.Image, "open", lambda _image: FakeImage())

    def fake_zero_shot_classification(image, candidate_tags, limit=5):
        if candidate_tags == list(identifier.CATEGORY_HIERARCHY.keys()):
            return {"archetype": "Outerwear", "classified_tags": ["Outerwear"]}
        if candidate_tags == ["All clothes"]:
            return {"archetype": "Coat", "classified_tags": ["Coat"]}
        if candidate_tags == identifier.CANDIDATE_TAGS:
            return {"archetype": "shirt", "classified_tags": ["shirt"]}
        return {"archetype": "blue", "classified_tags": ["blue"]}

    monkeypatch.setattr(identifier, "zero_shot_classification", fake_zero_shot_classification)

    payload = identifier.extract_tags_from_image(b"fake-bytes")

    assert payload["archetype"] == "shirt"
    assert payload["category_archetype"] == "Coat"
    assert payload["colour_archetype"] == "blue"
