from unittest.mock import MagicMock

from dtos import SearchItem
from service import background_clip as mod


def test_backfill_stores_clip_vectors_for_every_downloaded_item(monkeypatch):
    items = [SearchItem(title=f"i{n}", url=f"u{n}", image_url=f"u{n}.jpg") for n in range(3)]
    monkeypatch.setattr(mod, "get_results_by_query_id", lambda query_id: items)
    monkeypatch.setattr(mod, "_download_images", lambda items: [(item, b"bytes") for item in items])

    def fake_run_clip(successful, downloaded):
        for item, _blob in downloaded:
            item.clip_embedding = [0.1, 0.2]

    monkeypatch.setattr(mod, "_run_clip", fake_run_clip)
    stored = MagicMock()
    monkeypatch.setattr(mod, "update_item_clip_embedding", stored)

    mod.backfill_clip_for_query(7)

    assert stored.call_count == 3
    stored.assert_any_call("u0", [0.1, 0.2])


def test_backfill_skips_items_that_already_have_vectors(monkeypatch):
    items = [
        SearchItem(title="a", url="a", image_url="a.jpg", clip_embedding=[1.0, 0.0]),
        SearchItem(title="b", url="b", image_url="b.jpg"),
    ]
    monkeypatch.setattr(mod, "get_results_by_query_id", lambda query_id: items)
    seen = []
    monkeypatch.setattr(mod, "_download_images", lambda to_fetch: seen.append(list(to_fetch)) or [])
    monkeypatch.setattr(mod, "_run_clip", lambda successful, batch: None)

    mod.backfill_clip_for_query(7)

    assert [item.url for item in seen[0]] == ["b"]


def test_backfill_is_fail_soft(monkeypatch):
    monkeypatch.setattr(
        mod, "get_results_by_query_id", MagicMock(side_effect=RuntimeError("db down"))
    )

    mod.backfill_clip_for_query(7)  # must not raise from a BackgroundTask
