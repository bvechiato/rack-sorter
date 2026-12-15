"""Analysis orchestration: vectors and persistence happen before the native seed upload."""

import service.ml.identifier as identifier
import service.search.anchor as anchor
import service.session.analysis_flow as flow

ANALYSIS = {
    "archetype": "dress",
    "classified_tags": ["dress"],
    "colour_archetype": "blue",
    "colour_classified_tags": ["blue"],
    "category_archetype": "dresses",
}


class _Vector:
    def squeeze(self):
        return self

    def numpy(self):
        return self

    def tolist(self):
        return [0.1]


def test_analyze_upload_persists_vectors_then_prepares_native_seed(monkeypatch):
    calls = []
    monkeypatch.setattr(identifier, "extract_tags_from_image", lambda contents: ANALYSIS)
    monkeypatch.setattr(anchor, "process_and_normalise", lambda contents: _Vector())
    monkeypatch.setattr(identifier, "get_single_clip_embedding", lambda contents: _Vector())
    monkeypatch.setattr(flow, "save_user_upload", lambda contents, payload, dino, clip: calls.append("saved") or 7)
    monkeypatch.setattr(
        flow,
        "prepare_native_seed",
        lambda upload_id, contents, content_type: calls.append((upload_id, content_type)),
    )

    upload_id, payload = flow.analyze_upload(b"bytes", "image/webp")

    assert upload_id == 7
    assert payload == ANALYSIS
    assert calls == ["saved", (7, "image/webp")]
