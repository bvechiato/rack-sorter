from types import SimpleNamespace
from unittest.mock import MagicMock

from dtos import SearchItem
from service.session import background_clip as mod


def test_backfill_stores_clip_vectors_for_every_downloaded_item(monkeypatch):
    items = [SearchItem(title=f"i{n}", url=f"u{n}", image_url=f"u{n}.jpg") for n in range(3)]
    vec = [0.1] * 512
    monkeypatch.setattr(mod, "get_results_by_query_id", lambda query_id: items)
    fake_backend = SimpleNamespace(embed_clip_items=lambda to_embed: [vec for _ in to_embed])
    monkeypatch.setattr(mod, "get_ml_backend", lambda: fake_backend)
    stored = MagicMock()
    monkeypatch.setattr(mod, "update_item_clip_embedding", stored)

    mod.backfill_clip_for_query(7)

    assert stored.call_count == 3
    stored.assert_any_call("u0", vec)


def test_backfill_skips_items_that_already_have_vectors(monkeypatch):
    items = [
        SearchItem(title="a", url="a", image_url="a.jpg", clip_embedding=[1.0, 0.0]),
        SearchItem(title="b", url="b", image_url="b.jpg"),
    ]
    monkeypatch.setattr(mod, "get_results_by_query_id", lambda query_id: items)
    seen = []

    def fake_embed(to_embed):
        seen.append(list(to_embed))
        return [None for _ in to_embed]

    monkeypatch.setattr(mod, "get_ml_backend", lambda: SimpleNamespace(embed_clip_items=fake_embed))

    mod.backfill_clip_for_query(7)

    assert [item.url for item in seen[0]] == ["b"]


def test_backfill_is_fail_soft(monkeypatch):
    monkeypatch.setattr(mod, "get_results_by_query_id", MagicMock(side_effect=RuntimeError("db down")))

    mod.backfill_clip_for_query(7)  # must not raise from a BackgroundTask
