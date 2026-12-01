from types import SimpleNamespace

import service.scraper as scraper
from dtos import SearchItem


def make_response(text, status=200):
    return SimpleNamespace(status_code=status, text=text)


def test_scrape_vinted_pool_basic(monkeypatch):
    # Minimal HTML containing two item divs
    html = """
    <html><body>
      <div class="feed-grid__item"><a href="/itm/1"><img src="https://images1.vinted.net/1.jpg" alt="A"/></a></div>
      <div class="item-box"><a href="https://www.vinted.co.uk/itm/2"><img data-src="https://images1.vinted.net/2.jpg" alt="B"/></a></div>
    </body></html>
    """

    class FakeRequests:
        def get(self, url, headers=None, impersonate=None, timeout=None):
            return make_response(html, 200)

    monkeypatch.setattr(scraper, "requests", FakeRequests())
    items = scraper.scrape_vinted_pool("q=1")
    assert isinstance(items, list)
    assert len(items) == 2
    assert all(isinstance(item, SearchItem) for item in items)
    assert any(item.image_url.startswith("https://images1.vinted.net") for item in items)


def test_scrape_vinted_pool_preserves_parse_order(monkeypatch):
    """Parse order is the contract the first-24 display window relies on."""
    html = """
    <html><body>
      <div class="feed-grid__item"><a href="/itm/3"><img src="https://images1.vinted.net/3.jpg" alt="C"/></a></div>
      <div class="feed-grid__item"><a href="/itm/1"><img src="https://images1.vinted.net/1.jpg" alt="A"/></a></div>
      <div class="item-box"><a href="/itm/2"><img src="https://images1.vinted.net/2.jpg" alt="B"/></a></div>
    </body></html>
    """

    class FakeRequests:
        def get(self, url, headers=None, impersonate=None, timeout=None):
            return make_response(html, 200)

    monkeypatch.setattr(scraper, "requests", FakeRequests())
    items = scraper.scrape_vinted_pool("q=1")

    assert [item.title for item in items] == ["C", "A", "B"]
    assert [item.url for item in items] == [
        "https://www.vinted.co.uk/itm/3",
        "https://www.vinted.co.uk/itm/1",
        "https://www.vinted.co.uk/itm/2",
    ]


def test_scraper_handles_bad_status(monkeypatch):
    class BadResp:
        status_code = 403
        text = "blocked"

    class FakeRequests:
        def get(self, url, headers=None, impersonate=None, timeout=None):
            return BadResp()

    monkeypatch.setattr(scraper, "requests", FakeRequests())
    from fastapi import HTTPException

    try:
        scraper.scrape_vinted_pool("q=1")
        assert False, "should raise"
    except HTTPException:
        pass


def test_scraper_deduplicates_and_filters_non_vinted_images(monkeypatch):
    html = """
    <html><body>
      <div class="feed-grid__item"><a href="/itm/1"><img src="https://images1.vinted.net/1.jpg" alt="A"/></a></div>
      <div class="item-box"><a href="https://www.vinted.co.uk/itm/1"><img data-src="https://images1.vinted.net/1.jpg" alt="A"/></a></div>
      <div class="item-box"><a href="/itm/2"><img src="https://example.com/2.jpg" alt="B"/></a></div>
    </body></html>
    """

    class FakeRequests:
        def get(self, url, headers=None, impersonate=None, timeout=None):
            return make_response(html, 200)

    monkeypatch.setattr(scraper, "requests", FakeRequests())
    items = scraper.scrape_vinted_pool("q=1")

    assert len(items) == 1
    first_item = items[0]
    assert first_item.url == "https://www.vinted.co.uk/itm/1"
    assert first_item.title == "A"


def test_build_query_params_can_omit_keyword_for_native_path():
    request = SimpleNamespace(
        keyword="blue dress",
        selectedCategory="",
        selectedColors="",
        selectedSizes="",
        maxPrice="50",
        selectedConditions="",
    )

    assert scraper.build_query_params(request) == "search_text=blue+dress&price_to=50&currency=GBP"
    assert scraper.build_query_params(request, include_keyword=False) == "price_to=50&currency=GBP"
