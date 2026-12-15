from types import SimpleNamespace

import pytest

import service.vinted.native_search as native
from service.feedback.seed_mode import get_seed_mode

RSC_HTML = r"""<html><body><script>self.__next_f.push([1,"{\"id\":1,\"productItem\":{\"title\":\"Blue dress\",\"url\":\"/items/1-blue\",\"thumbnailUrl\":\"//images1.vinted.net/1.jpg\"},\"catalogTracking\":{\"contentSource\":\"search_by_image\",\"searchScore\":27.5}},\"id\":2,\"productItem\":{\"title\":\"No score\",\"url\":\"/items/2-plain\",\"thumbnailUrl\":\"https://images1.vinted.net/2.jpg\"},\"catalogTracking\":{\"contentSource\":\"search_by_image\"}},\"pagination\":{\"current_page\":1,\"per_page\":96,\"total_pages\":2}}"]);</script></body></html>"""


def test_parse_catalog_html_extracts_items_score_and_pagination():
    page = native.parse_catalog_html(RSC_HTML)

    assert page.total_pages == 2
    assert {item.url for item in page.items} == {
        "https://www.vinted.co.uk/items/1-blue",
        "https://www.vinted.co.uk/items/2-plain",
    }
    scored = next(i for i in page.items if i.url.endswith("1-blue"))
    plain = next(i for i in page.items if i.url.endswith("2-plain"))
    assert scored.title == "Blue dress"
    assert scored.image_url == "https://images1.vinted.net/1.jpg"
    assert scored.data["vinted_search_score"] == 27.5
    assert scored.similarity_score is None  # DINO sets this later; Vinted never does
    assert "vinted_search_score" not in plain.data


def test_parse_catalog_html_deduplicates_and_handles_empty_payload():
    doubled = RSC_HTML + RSC_HTML
    assert len(native.parse_catalog_html(doubled).items) == 2
    assert native.parse_catalog_html("<html>no results</html>").items == set()


class FakeResponse:
    def __init__(self, status=200, text="", json_data=None):
        self.status_code = status
        self.text = text
        self._json = json_data

    def json(self):
        return self._json


class FakeMime:
    def __init__(self):
        self.parts = []
        self.closed = False

    def addpart(self, **kwargs):
        self.parts.append(kwargs)

    def close(self):
        self.closed = True


class FakeSession:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        return self.responses.pop(0)

    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        return self.responses.pop(0)


def _patch_session(monkeypatch, session):
    monkeypatch.setattr(native, "requests", SimpleNamespace(Session=lambda: session))


def test_upload_query_image_posts_photo_type_and_returns_id(monkeypatch):
    session = FakeSession([FakeResponse(), FakeResponse(json_data={"id": "06_abc"})])
    _patch_session(monkeypatch, session)
    mime = FakeMime()
    monkeypatch.setattr(native.curl_cffi, "CurlMime", lambda: mime)

    image_id = native.upload_query_image(b"bytes", "image/webp")

    assert image_id == "06_abc"
    assert session.calls[0][1] == "https://www.vinted.co.uk/"
    method, url, kwargs = session.calls[1]
    assert method == "POST"
    assert url == "https://api.vinted.co.uk/images/public/api/v2/images"
    assert kwargs["data"] == {"photo_type": "query_image"}
    assert "files" not in kwargs
    assert kwargs["multipart"] is mime
    assert mime.parts == [
        {
            "name": "stream",
            "filename": "search-by-image-crop.webp",
            "content_type": "image/webp",
            "data": b"bytes",
        }
    ]
    assert mime.closed
    assert kwargs["impersonate"] == "chrome124"


def test_upload_query_image_rejects_bad_status_and_missing_id(monkeypatch):
    session = FakeSession([FakeResponse(), FakeResponse(status=403)])
    _patch_session(monkeypatch, session)
    with pytest.raises(native.NativeSearchError):
        native.upload_query_image(b"bytes")

    session = FakeSession([FakeResponse(), FakeResponse(json_data={})])
    _patch_session(monkeypatch, session)
    with pytest.raises(native.NativeSearchError):
        native.upload_query_image(b"bytes")


def test_fetch_image_search_page_uses_fresh_guest_session(monkeypatch):
    session = FakeSession([FakeResponse(), FakeResponse(text=RSC_HTML)])
    _patch_session(monkeypatch, session)

    page = native.fetch_image_search_page("search_by_image_id=06_abc&page=2")

    assert len(page.items) == 2
    method, url, kwargs = session.calls[1]
    assert method == "GET"
    assert url == "https://www.vinted.co.uk/catalog?search_by_image_id=06_abc&page=2"
    assert kwargs["impersonate"] == "chrome124"


def test_fetch_image_search_page_treats_empty_or_error_as_failure(monkeypatch):
    session = FakeSession([FakeResponse(), FakeResponse(status=502)])
    _patch_session(monkeypatch, session)
    with pytest.raises(native.NativeSearchError):
        native.fetch_image_search_page("search_by_image_id=06_abc")

    session = FakeSession([FakeResponse(), FakeResponse(text="<html>empty</html>")])
    _patch_session(monkeypatch, session)
    with pytest.raises(native.NativeSearchError):
        native.fetch_image_search_page("search_by_image_id=06_abc")


def test_seed_mode_is_read_per_call(monkeypatch):
    monkeypatch.delenv("RS_SEED_MODE", raising=False)
    assert get_seed_mode() == "native"
    monkeypatch.setenv("RS_SEED_MODE", "KEYWORD")
    assert get_seed_mode() == "keyword"
    monkeypatch.setenv("RS_SEED_MODE", "unknown")
    assert get_seed_mode() == "native"
