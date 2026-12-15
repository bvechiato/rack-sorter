"""Unit tests for the E2E flow sequence-diagram recorder and manifest writer."""

import json

from tests.e2e.flow_recorder import (
    FlowCollector,
    FlowRecorder,
    build_stages,
    classify_flow,
    format_sql_rows_detail,
    humanize_suite_name,
    humanize_test_name,
    parse_sql_operation,
    summarize_http_request,
)


def test_parse_sql_operation_extracts_data_verbs_and_ignores_noise():
    assert parse_sql_operation("INSERT INTO user_uploads (id) VALUES (?)") == ("INSERT", "user_uploads")
    assert parse_sql_operation("INSERT OR REPLACE INTO search_items (url) VALUES (?)") == ("INSERT", "search_items")
    assert parse_sql_operation("UPDATE sessions SET query_id = ? WHERE token_hash = ?") == ("UPDATE", "sessions")
    assert parse_sql_operation("DELETE FROM rerank_feedback WHERE id = ?") == ("DELETE", "rerank_feedback")
    assert parse_sql_operation("SELECT id, url FROM search_items WHERE query_id = ?") == ("SELECT", "search_items")
    assert parse_sql_operation("PRAGMA foreign_keys = ON") is None
    assert parse_sql_operation("BEGIN") is None
    assert parse_sql_operation("SELECT version_num FROM alembic_version") is None


def test_recorder_coalesces_adjacent_sql_and_ml_hops():
    rec = FlowRecorder()
    rec.record("Client", "FastAPI", summarize_http_request("POST", "/fetch_initial", json_body={"fetch_more": True}))
    rec.begin_request()
    rec.record_sql_select_result("SELECT id FROM sessions WHERE token_hash = ?", "sessions", [(1,)], ["id"])
    rec.record_sql_select_result("SELECT id FROM user_uploads WHERE id = ?", "user_uploads", [(1,)], ["id"])
    rec.record_ml("DINOv2", "encode images", 3, dim=768)
    rec.record_ml("DINOv2", "encode images", 2, dim=768)
    rec.record_sql_write("INSERT INTO search_items (url) VALUES (?)", rowcount=1, lastrowid=1)
    rec.record_sql_write("INSERT INTO search_items (url) VALUES (?)", rowcount=1, lastrowid=2)
    rec.end_request()
    rec.record("FastAPI", "Client", "200 (5 items)", dashed=True)

    # SQL outside an active HTTP request (e.g. test assertion db(...)) is ignored.
    rec.record_sql_select_result("SELECT COUNT(*) FROM search_items", "search_items", [(2,)], ["cnt"])

    mermaid = rec.to_mermaid()
    assert mermaid.startswith("sequenceDiagram\n")
    assert "participant Client" in mermaid
    assert "participant DINOv2" in mermaid
    assert "participant Vinted" not in mermaid
    assert "FastAPI->>SQLite: SELECT sessions, user_uploads" in mermaid
    assert "FastAPI->>DINOv2: encode images (5)" in mermaid
    assert "FastAPI->>SQLite: INSERT search_items (x2)" in mermaid


def test_format_sql_rows_detail_redacts_vectors_and_bytes():
    detail = format_sql_rows_detail(
        "user_uploads",
        [(1, "[" + "0.1, " * 30 + "]", b"\x00\x01\x02")],
        ["id", "embedding", "raw_blob"],
    )
    assert "<vector>" in detail
    assert "<3 bytes>" in detail


def test_classify_flow_categories():
    assert (
        classify_flow("test_analyze_returns_a_token", [{"is_setup": False, "status": "200", "events": []}])
        == "main flow"
    )
    assert (
        classify_flow("test_analyze_requires_a_file", [{"is_setup": False, "status": "422", "events": []}])
        == "validation"
    )
    assert (
        classify_flow("test_keyword_non_200_returns_502", [{"is_setup": False, "status": "502", "events": []}])
        == "error"
    )
    assert classify_flow("test_tokens_are_isolated", [{"is_setup": False, "status": "200", "events": []}]) == "security"
    assert (
        classify_flow(
            "test_native_falls_back",
            [{"is_setup": False, "status": "200", "events": [{"src": "Vinted", "dashed": True, "label": "500"}]}],
        )
        == "fallback"
    )


def test_collector_writes_mmd_files_and_manifest(tmp_path):
    rec = FlowRecorder()
    rec.record("Client", "FastAPI", "POST /analyze (image)")
    rec.record("FastAPI", "Client", "422", dashed=True)

    collector = FlowCollector(tmp_path)
    collector.add(
        file_stem="test_analyze_journey",
        test_name="test_analyze_requires_a_file",
        nodeid="tests/e2e/test_analyze_journey.py::test_analyze_requires_a_file",
        docstring="Rejects missing file.",
        recorder=rec,
        suite_title="Analyze",
        title="Reject photo analysis request when no file is uploaded",
    )
    manifest_path = collector.write()

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["schema_version"] == 1
    assert manifest["kind"] == "backend-e2e"
    assert manifest["suite_count"] == 1
    assert manifest["flow_count"] == 1
    assert manifest["suites"][0]["title"] == "Analyze"
    flow = manifest["suites"][0]["flows"][0]
    assert flow["title"] == "Reject photo analysis request when no file is uploaded"
    assert (tmp_path / flow["mmd_path"]).exists()
    assert humanize_test_name("test_undo_removes_last") == "Undo removes last"
    assert humanize_suite_name("test_search_journeys") == "Search journeys"


def test_build_stages_marks_leading_setup_requests_for_feedback_suite():
    rec = FlowRecorder()
    rec.record("Client", "FastAPI", "POST /analyze (image)")
    rec.record("FastAPI", "Client", "200 (token + analysis)", dashed=True)
    rec.record("Client", "FastAPI", "POST /fetch_initial")
    rec.record("FastAPI", "Client", "200 (5 items)", dashed=True)
    rec.record("Client", "FastAPI", "POST /undo_feedback")
    rec.record("FastAPI", "Client", "200 (5 items)", dashed=True)

    stages = build_stages(rec.snapshot_events(), setup_paths={"/analyze", "/fetch_initial", "/search_keyword"})
    assert [s["is_setup"] for s in stages] == [True, True, False]
    assert stages[2]["label"] == "POST /undo_feedback"

    analyze_stages = build_stages(rec.snapshot_events())
    assert [s["is_setup"] for s in analyze_stages] == [False, False, False]
