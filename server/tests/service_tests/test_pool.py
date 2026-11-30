import pytest

from dtos import QueryDTO, SearchItem
from service import pool
from service.native_search import NativePage


def _item(url: str) -> SearchItem:
    return SearchItem(title=url, url=url, image_url=f"{url}.jpg")


@pytest.fixture(autouse=True)
def clean_cursor():
    pool._page_cursor.clear()
    pool._first_fetch_skipped.clear()
    yield
    pool._page_cursor.clear()
    pool._first_fetch_skipped.clear()


def _stub_query(monkeypatch, params="search_text=blouse"):
    monkeypatch.setattr(
        pool,
        "get_query_by_upload_id",
        lambda upload_id: QueryDTO(id=7, search_keyword="blouse", query_params=params),
    )


def test_first_fetch_is_skipped_only_once_for_native_queries(monkeypatch):
    _stub_query(monkeypatch, params="search_by_image_id=06_abc")

    assert pool.should_skip_first_fetch(42) is True
    assert pool.should_skip_first_fetch(42) is False


def test_keyword_queries_never_skip_a_fetch(monkeypatch):
    _stub_query(monkeypatch, params="search_text=blouse")

    assert pool.should_skip_first_fetch(42) is False
    assert pool.should_skip_first_fetch(42) is False


def test_first_fetch_check_is_fail_soft_before_the_query_write(monkeypatch):
    def _missing(upload_id):
        raise ValueError("no query yet")

    monkeypatch.setattr(pool, "get_query_by_upload_id", _missing)

    assert pool.should_skip_first_fetch(42) is False


def test_new_search_restores_the_first_fetch_skip(monkeypatch):
    _stub_query(monkeypatch, params="search_by_image_id=06_abc")
    assert pool.should_skip_first_fetch(42) is True

    pool.reset_page_cursor(42)

    assert pool.should_skip_first_fetch(42) is True


def test_fetch_more_merges_only_unseen_items(monkeypatch):
    _stub_query(monkeypatch)
    monkeypatch.setattr(pool, "get_item_urls_for_query", lambda query_id: {"a", "b"})
    scraped = {_item("b"), _item("c"), _item("d")}  # SearchItems hash by identity
    monkeypatch.setattr(pool, "scrape_vinted_pool", lambda params: scraped)
    monkeypatch.setattr(pool, "process_and_rank_pool", lambda items, uid: list(items))

    written = {}

    def fake_insert(query_id, items):
        written["query_id"] = query_id
        written["urls"] = {item.url for item in items}

    monkeypatch.setattr(pool, "insert_search_items", fake_insert)

    count = pool.fetch_more_for_upload(42)

    assert count == 2
    assert written["query_id"] == 7
    assert written["urls"] == {"c", "d"}


def test_fetch_more_advances_the_page(monkeypatch):
    _stub_query(monkeypatch)
    monkeypatch.setattr(pool, "get_item_urls_for_query", lambda query_id: set())
    monkeypatch.setattr(pool, "process_and_rank_pool", lambda items, uid: list(items))
    monkeypatch.setattr(pool, "insert_search_items", lambda query_id, items: None)

    seen = []
    monkeypatch.setattr(
        pool,
        "scrape_vinted_pool",
        lambda params: seen.append(params) or {_item(f"x{len(seen)}")},
    )

    pool.fetch_more_for_upload(42)
    pool.fetch_more_for_upload(42)

    assert seen[0].endswith("&page=2")
    assert seen[1].endswith("&page=3")


def test_fetch_more_stops_at_the_page_cap(monkeypatch):
    _stub_query(monkeypatch)
    monkeypatch.setattr(
        pool, "scrape_vinted_pool", lambda params: pytest.fail("scraper must not be called past the cap")
    )
    pool._page_cursor[42] = pool.MAX_PAGE

    assert pool.fetch_more_for_upload(42) == 0


def test_fetch_more_without_query_params_is_a_logged_noop(monkeypatch):
    _stub_query(monkeypatch, params=None)
    monkeypatch.setattr(pool, "scrape_vinted_pool", lambda params: pytest.fail("nothing to scrape without params"))

    assert pool.fetch_more_for_upload(42) == 0


def test_fetch_more_duplicate_page_adds_nothing(monkeypatch):
    _stub_query(monkeypatch)
    monkeypatch.setattr(pool, "get_item_urls_for_query", lambda query_id: {"a"})
    monkeypatch.setattr(pool, "scrape_vinted_pool", lambda params: {_item("a")})
    monkeypatch.setattr(pool, "insert_search_items", lambda query_id, items: pytest.fail("no new rows to insert"))

    assert pool.fetch_more_for_upload(42) == 0
    # The cursor still moves so the next feedback asks for a different page.
    assert pool._page_cursor[42] == 2


def test_fetch_more_uses_native_page_for_image_seeded_query(monkeypatch):
    _stub_query(monkeypatch, params="search_by_image_id=06_abc")
    monkeypatch.setattr(pool, "get_item_urls_for_query", lambda query_id: set())
    monkeypatch.setattr(pool, "process_and_rank_pool", lambda items, uid: list(items))
    monkeypatch.setattr(pool, "insert_search_items", lambda query_id, items: None)
    seen = []

    def fake_native(params):
        seen.append(params)
        return NativePage(items={_item(f"n{len(seen)}")}, total_pages=10)

    monkeypatch.setattr(pool, "fetch_image_search_page", fake_native)
    monkeypatch.setattr(pool, "scrape_vinted_pool", lambda params: pytest.fail("keyword scraper must not run"))

    assert pool.fetch_more_for_upload(42) == 1
    assert seen == ["search_by_image_id=06_abc&page=2"]


def test_fetch_more_stops_at_native_total_pages(monkeypatch):
    _stub_query(monkeypatch, params="search_by_image_id=06_abc")
    pool._page_cursor[42] = 2
    monkeypatch.setattr(
        pool,
        "fetch_image_search_page",
        lambda params: NativePage(items={_item("x")}, total_pages=2),
    )
    monkeypatch.setattr(pool, "insert_search_items", lambda query_id, items: pytest.fail("no page past total_pages"))

    assert pool.fetch_more_for_upload(42) == 0
