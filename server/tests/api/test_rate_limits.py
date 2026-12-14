"""HTTP wiring and bucket semantics for the in-process limiter (#74)."""

from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image

import api.limits as limits
from api.routes import analyze
from main import app

client = TestClient(app)

ANALYSIS = {
    "archetype": "dress",
    "classified_tags": ["dress"],
    "colour_archetype": "blue",
    "colour_classified_tags": ["blue"],
    "category_archetype": "dresses",
}


def _png() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (4, 4), "blue").save(buffer, format="PNG")
    return buffer.getvalue()


def _request(ip="1.2.3.4", token=None):
    headers = {"x-session-token": token} if token else {}
    return SimpleNamespace(client=SimpleNamespace(host=ip), headers=headers)


@pytest.fixture
def analyze_calls(monkeypatch):
    calls = []

    def fake_analyze(contents, content_type):
        calls.append((contents, content_type))
        return 7, ANALYSIS

    monkeypatch.setattr(analyze, "analyze_upload", fake_analyze)
    monkeypatch.setattr(analyze, "new_token", lambda: "rs_test_token")
    monkeypatch.setattr(analyze, "create_session", lambda *a, **k: None)
    return calls


def test_analyze_returns_429_with_retry_after_after_threshold(monkeypatch, analyze_calls):
    monkeypatch.setitem(limits.IP_LIMITS, "analyze", 1)
    file = {"file": ("photo.png", _png(), "image/png")}

    first = client.post("/analyze", files=file)
    second = client.post("/analyze", files=file)

    assert first.status_code == 200
    assert second.status_code == 429
    assert "try again in" in second.json()["detail"].lower()
    retry_after = int(second.headers["Retry-After"])
    assert 1 <= retry_after <= 60
    assert len(analyze_calls) == 1  # rejected call never reaches the model


def test_health_is_never_limited(monkeypatch):
    monkeypatch.setitem(limits.GLOBAL_LIMITS, "light", 1)

    for _ in range(20):
        assert client.get("/health").status_code == 200


def test_per_ip_buckets_are_independent(monkeypatch):
    monkeypatch.setitem(limits.IP_LIMITS, "analyze", 1)

    assert limits._check(_request("1.2.3.4"), "analyze") is None
    assert limits._check(_request("5.6.7.8"), "analyze") is None
    with pytest.raises(HTTPException) as exc:
        limits._check(_request("1.2.3.4"), "analyze")
    assert exc.value.status_code == 429


def test_per_token_buckets_are_independent(monkeypatch):
    monkeypatch.setitem(limits.TOKEN_LIMITS, "analyze", 1)

    limits._check(_request(token="rs_token_a"), "analyze")
    limits._check(_request(token="rs_token_b"), "analyze")
    with pytest.raises(HTTPException):
        limits._check(_request(token="rs_token_a"), "analyze")

    assert all("rs_token_a" not in key and "rs_token_b" not in key for key in limits._hits)


def test_global_heavy_bucket_is_shared_between_search_and_fetch_rerank(monkeypatch):
    monkeypatch.setitem(limits.GLOBAL_LIMITS, "heavy", 1)

    limits._check(_request("1.2.3.4"), "search", heavy=True)
    with pytest.raises(HTTPException):
        limits._check(_request("9.9.9.9"), "rerank", heavy=True)


def test_fetch_more_rerank_shares_the_search_bucket(monkeypatch):
    seen = []
    monkeypatch.setattr(limits, "_check", lambda request, kind, *, heavy: seen.append((kind, heavy)))

    class JsonRequest:
        def __init__(self, fetch_more):
            self.client = SimpleNamespace(host="1.2.3.4")
            self.headers = {}
            self.fetch_more = fetch_more

        async def json(self):
            return {"fetch_more": self.fetch_more}

    import asyncio

    asyncio.run(limits.limit_rerank(JsonRequest(True)))
    asyncio.run(limits.limit_rerank(JsonRequest(False)))

    assert seen == [("search", True), ("rerank", False)]


def test_rejected_call_does_not_spend_other_buckets(monkeypatch):
    monkeypatch.setitem(limits.GLOBAL_LIMITS, "heavy", 1)

    limits._check(_request("1.2.3.4"), "search", heavy=True)
    with pytest.raises(HTTPException):
        limits._check(_request("5.6.7.8"), "search", heavy=True)

    # The rejected call spent no IP slot, so it can go through once the global cap lifts.
    monkeypatch.setitem(limits.GLOBAL_LIMITS, "heavy", 2)
    assert limits._check(_request("5.6.7.8"), "search", heavy=True) is None


def test_sliding_window_blocks_a_boundary_burst(monkeypatch):
    monkeypatch.setitem(limits.IP_LIMITS, "search", 1)
    clock = {"now": 0.0}
    monkeypatch.setattr(limits.time, "monotonic", lambda: clock["now"])
    request = _request("1.2.3.4")

    limits._check(request, "search", heavy=True)
    clock["now"] = 30.0
    with pytest.raises(HTTPException) as exc:
        limits._check(request, "search", heavy=True)
    assert 1 <= int(exc.value.headers["Retry-After"]) <= 60
    clock["now"] = 61.0
    assert limits._check(request, "search", heavy=True) is None


def test_forwarded_header_is_used_only_when_trusted(monkeypatch):
    request = SimpleNamespace(
        client=SimpleNamespace(host="10.0.0.1"),
        headers={"x-forwarded-for": "203.0.113.7, 10.0.0.1"},
    )

    monkeypatch.setattr(limits, "TRUST_PROXY_HEADERS", False)
    assert limits._client_ip(request) == "10.0.0.1"

    monkeypatch.setattr(limits, "TRUST_PROXY_HEADERS", True)
    assert limits._client_ip(request) == "203.0.113.7"

    request.headers = {}
    assert limits._client_ip(request) == "10.0.0.1"
