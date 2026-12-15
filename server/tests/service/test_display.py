from dtos import SearchItem
from service.feedback.display import DISPLAY_LIMIT, display_items, is_native_query


def _item(n: int, score: float | None = None) -> SearchItem:
    data = {} if score is None else {"vinted_search_score": score}
    return SearchItem(title=f"item {n}", url=f"u{n}", similarity_score=float(n), data=data)


def test_is_native_query():
    assert is_native_query("search_by_image_id=06_abc&catalog[]=12") is True
    assert is_native_query("search_text=blue+dress") is False
    assert is_native_query(None) is False


def test_initial_display_sorts_by_vinted_score_and_caps():
    items = [_item(n, score=float(30 - n)) for n in range(30)]

    visible = display_items(items, "search_by_image_id=06_abc", order_by_vinted=True)

    assert len(visible) == DISPLAY_LIMIT == 24
    assert [item.url for item in visible] == [f"u{n}" for n in range(24)]


def test_scoreless_items_sort_last():
    items = [_item(0), _item(1, score=3.0)]

    visible = display_items(items, "search_by_image_id=06_abc", order_by_vinted=True)

    assert [item.url for item in visible] == ["u1", "u0"]


def test_rerank_display_keeps_local_order():
    items = [_item(n, score=float(n)) for n in range(30)]

    visible = display_items(items, "search_by_image_id=06_abc")

    assert [item.url for item in visible] == [f"u{n}" for n in range(24)]


def test_keyword_results_are_capped_in_scrape_order():
    # Vinted scores run the opposite way: a native re-sort would change the window.
    items = [_item(n, score=float(30 - n)) for n in range(30)]

    visible = display_items(items, "search_text=blue+dress", order_by_vinted=False)

    assert len(visible) == DISPLAY_LIMIT == 24
    assert [item.url for item in visible] == [f"u{n}" for n in range(24)]
