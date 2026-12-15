import pytest

from dtos import FetchMoreResult, QueryDTO, SearchItem
from service.feedback import pool
from service.vinted.native_search import NativePage


def _item(url: str) -> SearchItem:
    return SearchItem(title=url, url=url, image_url=f"{url}.jpg")


@pytest.fixture(autouse=True)
def session_state(monkeypatch):
    """In-memory stand-in for the sessions table's page state."""
    state: dict[int, tuple[int, bool]] = {}
    monkeypatch.setattr(pool, "get_page_state_by_query_id", lambda query_id: state.get(query_id, (1, False)))
    monkeypatch.setattr(
        pool,
        "set_page_state_for_query_id",
        lambda query_id, cursor, skipped: state.__setitem__(query_id, (cursor, bool(skipped))),
    )
    return state


def _stub_query(monkeypatch, params="search_text=blouse", upload_id=None):
    monkeypatch.setattr(
        pool,
        "get_query_by_id",
        lambda query_id: QueryDTO(id=query_id, search_keyword="blouse", query_params=params, upload_id=upload_id),
    )


def _stub_rank(monkeypatch):
    monkeypatch.setattr(pool, "process_and_rank_pool", lambda items, upload_id=None, keyword_mode=False: list(items))


def test_first_fetch_is_skipped_only_once_for_native_queries(monkeypatch):
    _stub_query(monkeypatch, params="search_by_image_id=06_abc")
    fetched: list[str] = []
    monkeypatch.setattr(
        pool,
        "fetch_image_search_page",
        lambda params: fetched.append(params) or NativePage(items={_item("p2")}, total_pages=4),
    )
    monkeypatch.setattr(pool, "get_item_urls_for_query", lambda query_id: set())
    monkeypatch.setattr(pool, "insert_search_items", lambda query_id, items: None)
    _stub_rank(monkeypatch)

    first = pool.fetch_more_for_query(7, respect_first_skip=True)
    second = pool.fetch_more_for_query(7, respect_first_skip=True)

    assert first == FetchMoreResult(added=0, exhausted=False)
    assert second == FetchMoreResult(added=1, exhausted=False)
    assert len(fetched) == 1


def test_keyword_queries_never_skip_a_fetch(monkeypatch):
    _stub_query(monkeypatch, params="search_text=blouse")
    monkeypatch.setattr(pool, "scrape_vinted_pool", lambda params: [_item("p2")])
    monkeypatch.setattr(pool, "get_item_urls_for_query", lambda query_id: set())
    monkeypatch.setattr(pool, "insert_search_items", lambda query_id, items: None)
    _stub_rank(monkeypatch)

    first = pool.fetch_more_for_query(7, respect_first_skip=True)

    assert first == FetchMoreResult(added=1, exhausted=False)


def test_new_search_restores_the_first_fetch_skip(monkeypatch):
    _stub_query(monkeypatch, params="search_by_image_id=06_abc")
    monkeypatch.setattr(pool, "fetch_image_search_page", lambda params: pytest.fail("should skip first fetch"))

    assert pool.fetch_more_for_query(7, respect_first_skip=True) == FetchMoreResult(added=0, exhausted=False)

    pool.reset_page_cursor(7)

    assert pool.fetch_more_for_query(7, respect_first_skip=True) == FetchMoreResult(added=0, exhausted=False)


def test_fetch_more_merges_only_unseen_items(monkeypatch):
    _stub_query(monkeypatch)
    monkeypatch.setattr(pool, "get_item_urls_for_query", lambda query_id: {"a", "b"})
    scraped = [_item("b"), _item("c"), _item("d")]
    monkeypatch.setattr(pool, "scrape_vinted_pool", lambda params: scraped)
    _stub_rank(monkeypatch)

    written = {}

    def fake_insert(query_id, items):
        written["query_id"] = query_id
        written["urls"] = {item.url for item in items}

    monkeypatch.setattr(pool, "insert_search_items", fake_insert)

    result = pool.fetch_more_for_query(7)

    assert result == FetchMoreResult(added=2, exhausted=False)
    assert written["query_id"] == 7
    assert written["urls"] == {"c", "d"}


def test_fetch_more_keeps_scraped_order_for_the_fresh_slice(monkeypatch):
    """A page merged into an existing pool keeps Vinted's order, not a set's order."""
    _stub_query(monkeypatch)
    monkeypatch.setattr(pool, "get_item_urls_for_query", lambda query_id: {"b"})
    monkeypatch.setattr(
        pool,
        "scrape_vinted_pool",
        lambda params: [_item("a"), _item("b"), _item("c"), _item("d")],
    )
    seen = []

    def capture_rank(items, upload_id=None, keyword_mode=False):
        seen.extend(item.url for item in items)
        assert isinstance(items, list)
        return list(items)

    monkeypatch.setattr(pool, "process_and_rank_pool", capture_rank)
    monkeypatch.setattr(pool, "insert_search_items", lambda query_id, items: None)

    assert pool.fetch_more_for_query(7) == FetchMoreResult(added=3, exhausted=False)
    assert seen == ["a", "c", "d"]


def test_fetch_more_advances_the_page_until_the_cap(monkeypatch):
    _stub_query(monkeypatch)
    monkeypatch.setattr(pool, "get_item_urls_for_query", lambda query_id: set())
    _stub_rank(monkeypatch)
    monkeypatch.setattr(pool, "insert_search_items", lambda query_id, items: None)

    seen = []
    monkeypatch.setattr(
        pool,
        "scrape_vinted_pool",
        lambda params: seen.append(params) or [_item(f"x{len(seen)}")],
    )

    assert [pool.fetch_more_for_query(7) for _ in range(4)] == [
        FetchMoreResult(added=1, exhausted=False),
        FetchMoreResult(added=1, exhausted=False),
        FetchMoreResult(added=1, exhausted=True),
        FetchMoreResult(added=0, exhausted=True),
    ]
    assert [params.rsplit("&page=", 1)[1] for params in seen] == ["2", "3", "4"]


def test_fetch_more_stops_at_the_page_cap(monkeypatch, session_state):
    _stub_query(monkeypatch)
    monkeypatch.setattr(
        pool, "scrape_vinted_pool", lambda params: pytest.fail("scraper must not be called past the cap")
    )
    assert pool.MAX_PAGE == 4
    session_state[7] = (pool.MAX_PAGE, False)

    assert pool.fetch_more_for_query(7) == FetchMoreResult(added=0, exhausted=True)


def test_fetch_more_without_query_params_is_a_logged_noop(monkeypatch):
    _stub_query(monkeypatch, params=None)
    monkeypatch.setattr(pool, "scrape_vinted_pool", lambda params: pytest.fail("nothing to scrape without params"))

    assert pool.fetch_more_for_query(7) == FetchMoreResult(added=0, exhausted=True)


def test_fetch_more_duplicate_page_adds_nothing(monkeypatch, session_state):
    _stub_query(monkeypatch)
    monkeypatch.setattr(pool, "get_item_urls_for_query", lambda query_id: {"a"})
    monkeypatch.setattr(pool, "scrape_vinted_pool", lambda params: [_item("a")])
    monkeypatch.setattr(pool, "insert_search_items", lambda query_id, items: pytest.fail("no new rows to insert"))

    assert pool.fetch_more_for_query(7) == FetchMoreResult(added=0, exhausted=False)
    # The cursor still moves so the next feedback asks for a different page.
    assert session_state[7][0] == 2


def test_fetch_more_uses_native_page_for_image_seeded_query(monkeypatch):
    _stub_query(monkeypatch, params="search_by_image_id=06_abc", upload_id=6)
    monkeypatch.setattr(pool, "get_item_urls_for_query", lambda query_id: set())
    _stub_rank(monkeypatch)
    monkeypatch.setattr(pool, "insert_search_items", lambda query_id, items: None)
    seen = []

    def fake_native(params):
        seen.append(params)
        return NativePage(items=[_item(f"n{len(seen)}")], total_pages=10)

    monkeypatch.setattr(pool, "fetch_image_search_page", fake_native)
    monkeypatch.setattr(pool, "scrape_vinted_pool", lambda params: pytest.fail("keyword scraper must not run"))

    assert pool.fetch_more_for_query(7) == FetchMoreResult(added=1, exhausted=False)
    assert seen == ["search_by_image_id=06_abc&page=2"]


def test_fetch_more_stops_at_native_total_pages(monkeypatch, session_state):
    _stub_query(monkeypatch, params="search_by_image_id=06_abc", upload_id=6)
    session_state[7] = (2, False)
    monkeypatch.setattr(
        pool,
        "fetch_image_search_page",
        lambda params: NativePage(items=[_item("x")], total_pages=2),
    )
    monkeypatch.setattr(pool, "insert_search_items", lambda query_id, items: pytest.fail("no page past total_pages"))

    assert pool.fetch_more_for_query(7) == FetchMoreResult(added=0, exhausted=True)


def test_fetch_more_skips_when_already_in_flight(monkeypatch):
    with pool._query_lock(99, blocking=False) as acquired:
        assert acquired is True
        assert pool.fetch_more_for_query(99) == FetchMoreResult(added=0, exhausted=False)


def test_fetch_more_passes_query_upload_and_keyword_mode_to_ranking(monkeypatch):
    """New pages inherit the query's seed mode: keyword pools have no upload anchor."""
    _stub_query(monkeypatch, params="search_text=blouse", upload_id=None)
    monkeypatch.setattr(pool, "get_item_urls_for_query", lambda query_id: set())
    monkeypatch.setattr(pool, "scrape_vinted_pool", lambda params: [_item("new")])
    monkeypatch.setattr(pool, "insert_search_items", lambda query_id, items: None)
    seen = {}

    def capture_rank(items, upload_id=None, keyword_mode=False):
        seen.update(upload_id=upload_id, keyword_mode=keyword_mode)
        return list(items)

    monkeypatch.setattr(pool, "process_and_rank_pool", capture_rank)

    pool.fetch_more_for_query(7)

    assert seen == {"upload_id": None, "keyword_mode": True}


def test_fetch_more_uses_the_upload_for_image_seeded_ranking(monkeypatch):
    _stub_query(monkeypatch, params="search_by_image_id=06_abc", upload_id=6)
    monkeypatch.setattr(pool, "get_item_urls_for_query", lambda query_id: set())
    monkeypatch.setattr(
        pool,
        "fetch_image_search_page",
        lambda params: NativePage(items=[_item("new")], total_pages=10),
    )
    monkeypatch.setattr(pool, "insert_search_items", lambda query_id, items: None)
    seen = {}

    def capture_rank(items, upload_id=None, keyword_mode=False):
        seen.update(upload_id=upload_id, keyword_mode=keyword_mode)
        return list(items)

    monkeypatch.setattr(pool, "process_and_rank_pool", capture_rank)

    pool.fetch_more_for_query(7)

    assert seen == {"upload_id": 6, "keyword_mode": False}
