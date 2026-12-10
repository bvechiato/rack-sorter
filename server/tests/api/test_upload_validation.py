"""POST /analyze validates uploads before any analysis work runs."""

import asyncio
from io import BytesIO

import pytest
from fastapi import HTTPException, UploadFile
from fastapi.testclient import TestClient
from PIL import Image
from starlette.datastructures import Headers

import api.validation as validation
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


@pytest.fixture
def seen(monkeypatch):
    """Stub the expensive path; record what it receives."""
    seen = {}

    def fake_analyze(contents, content_type):
        seen["contents"] = contents
        seen["content_type"] = content_type
        return 7, ANALYSIS

    monkeypatch.setattr(analyze, "analyze_upload", fake_analyze)
    monkeypatch.setattr(analyze, "new_token", lambda: "rs_test_token")
    monkeypatch.setattr(analyze, "create_session", lambda *args, **kwargs: None)
    return seen


def _post(data: bytes, content_type: str = "image/png"):
    return client.post("/analyze", files={"file": ("photo.png", data, content_type)})


def test_analyze_accepts_a_valid_image(seen):
    image = _png()

    response = _post(image)

    assert response.status_code == 200
    assert response.json()["token"] == "rs_test_token"
    assert seen == {"contents": image, "content_type": "image/png"}


def test_analyze_rejects_an_oversized_upload(monkeypatch, seen):
    monkeypatch.setattr(validation, "MAX_UPLOAD_BYTES", 16)

    response = _post(_png())

    assert response.status_code == 413
    assert seen == {}


def test_analyze_rejects_a_non_image_content_type(seen):
    response = _post(b"hello", "text/plain")

    assert response.status_code == 415
    assert seen == {}


def test_analyze_rejects_bytes_that_are_not_an_image(seen):
    response = _post(b"not an image")

    assert response.status_code == 422
    assert seen == {}


def test_analyze_rejects_an_empty_upload(seen):
    response = _post(b"")

    assert response.status_code == 422
    assert seen == {}


def test_read_stops_at_the_cap_when_size_is_unknown(monkeypatch):
    """No size header: the bounded read still refuses an oversized body."""
    monkeypatch.setattr(validation, "MAX_UPLOAD_BYTES", 8)
    upload = UploadFile(
        file=BytesIO(b"x" * 32),
        filename="big.png",
        headers=Headers({"content-type": "image/png"}),
    )

    with pytest.raises(HTTPException) as exc:
        asyncio.run(validation.read_validated_image(upload))

    assert exc.value.status_code == 413
