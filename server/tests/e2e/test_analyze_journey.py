"""E2E: POST /analyze through the real app stack (stubbed Vinted, fake ML, temp DB)."""

from api.tokens import hash_token
from tests.e2e.flow_recorder import flow_title

SUITE_TITLE = "Analyze"
ANALYSIS_KEYS = {"archetype", "classified_tags", "colour_archetype", "colour_classified_tags", "category_archetype"}


def _analyze(client, png_bytes, seed="anchor", content_type="image/png"):
    return client.post("/analyze", files={"file": (f"{seed}.png", png_bytes(seed), content_type)})


@flow_title("Analyze reference photo and create session")
def test_analyze_returns_a_token_and_analysis(client, db, vinted, fake_ml, png_bytes):
    response = _analyze(client, png_bytes)

    assert response.status_code == 200
    body = response.json()
    assert body["token"].startswith("rs_")
    assert set(body["analysis"]) >= ANALYSIS_KEYS

    # DB side effects: upload row with both anchor vectors + the native image id,
    # clip tags, and the session row pointing at the upload.
    uploads = db("SELECT id, embedding, clip_embedding, search_by_image_id FROM user_uploads")
    assert len(uploads) == 1
    assert uploads[0][1] is not None and uploads[0][2] is not None
    assert uploads[0][3] == "06_stub"
    assert db("SELECT COUNT(*) FROM clip_tags WHERE upload_id = 1")[0][0] > 0
    sessions = db("SELECT token_hash, upload_id, query_id FROM sessions")
    assert sessions == [(hash_token(body["token"]), 1, None)]

    # The real curl_cffi upload path hit the stub with the original bytes (multipart body).
    assert len(vinted.uploads) == 1
    assert png_bytes("anchor") in vinted.uploads[0][0]
    assert vinted.uploads[0][1] == "multipart/form-data; boundary=..." or "multipart/form-data" in vinted.uploads[0][1]


@flow_title("Skip Vinted image upload when keyword seed mode is enabled")
def test_analyze_in_keyword_mode_skips_the_native_upload(client, db, vinted, fake_ml, png_bytes, monkeypatch):
    monkeypatch.setenv("RS_SEED_MODE", "keyword")

    response = _analyze(client, png_bytes)

    assert response.status_code == 200
    assert vinted.uploads == []
    assert db("SELECT search_by_image_id FROM user_uploads")[0][0] is None


@flow_title("Continue analysis cleanly if Vinted image upload fails")
def test_analyze_native_upload_failure_is_best_effort(client, db, vinted, fake_ml, png_bytes):
    vinted.upload_status = 403

    response = _analyze(client, png_bytes)

    assert response.status_code == 200
    assert db("SELECT search_by_image_id FROM user_uploads")[0][0] is None


@flow_title("Reject photo analysis request when no file is uploaded")
def test_analyze_requires_a_file(client):
    response = client.post("/analyze")

    assert response.status_code == 422
