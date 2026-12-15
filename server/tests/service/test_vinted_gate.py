"""Global spacer for outbound Vinted calls, and its use at every call site."""

import contextlib
from types import SimpleNamespace

import service.vinted.native_search as native
import service.vinted.scraper as scraper
import service.vinted.vinted_gate as gate


class _Clock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def test_throttle_spaces_calls_globally(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(gate, "MIN_INTERVAL_SECONDS", 2.0)
    monkeypatch.setattr(gate, "_next_allowed", 0.0)
    monkeypatch.setattr(gate.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(gate.time, "sleep", clock.sleep)

    gate.throttle()
    gate.throttle()
    gate.throttle()

    assert clock.sleeps == [2.0, 2.0]


def test_zero_interval_does_not_sleep(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(gate, "MIN_INTERVAL_SECONDS", 0.0)
    monkeypatch.setattr(gate, "_next_allowed", 0.0)
    monkeypatch.setattr(gate.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(gate.time, "sleep", clock.sleep)

    gate.throttle()
    gate.throttle()

    assert clock.sleeps == []


def test_every_outbound_call_site_uses_the_gate(monkeypatch):
    calls = []
    monkeypatch.setattr(native, "throttle", lambda: calls.append("native"))
    monkeypatch.setattr(scraper, "throttle", lambda: calls.append("scraper"))

    class Response:
        status_code = 200
        text = "<html></html>"

        def json(self):
            return {"id": "06_stub"}

    class Session:
        def get(self, *_args, **_kwargs):
            return Response()

        def post(self, *_args, **_kwargs):
            return Response()

    class Mime:
        def addpart(self, **_kwargs):
            pass

        def close(self):
            pass

    monkeypatch.setattr(native, "requests", SimpleNamespace(Session=lambda: Session()))
    monkeypatch.setattr(native.curl_cffi, "CurlMime", lambda: Mime())
    monkeypatch.setattr(scraper, "requests", SimpleNamespace(get=lambda *_a, **_k: Response()))

    native.create_guest_session()  # guest homepage GET
    native.upload_query_image(b"bytes")  # guest GET + image upload POST
    with contextlib.suppress(native.NativeSearchError):
        native.fetch_image_search_page("q=1")  # guest GET + catalog GET (empty stub HTML; gate ran first)
    scraper.scrape_vinted_pool("q=1")  # keyword catalog GET

    assert calls == ["native"] * 5 + ["scraper"]
