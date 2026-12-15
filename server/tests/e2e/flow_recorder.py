"""Lightweight seam recorder that turns server E2E test runs into Mermaid sequence diagrams.

Hooks only test-harness seams (TestClient HTTP, VintedStub, fake ML models, and SQLite
connections during requests). Zero production code is modified.
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PARTICIPANT_ORDER = ("Client", "FastAPI", "Vinted", "DINOv2", "FashionCLIP", "SQLite")

SUITE_TITLES = {
    "test_analyze_journey": "Analyze",
    "test_search_journeys": "Initial search",
    "test_feedback_journeys": "Feedback, paging & undo",
    "test_failure_journeys": "Failures & recovery",
    "test_concurrent_users": "Concurrent users",
}

_SQL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("INSERT", re.compile(r"^\s*INSERT\s+(?:OR\s+\w+\s+)?INTO\s+[`\"'\[]?(\w+)", re.IGNORECASE)),
    ("UPDATE", re.compile(r"^\s*UPDATE\s+(?:OR\s+\w+\s+)?[`\"'\[]?(\w+)", re.IGNORECASE)),
    ("DELETE", re.compile(r"^\s*DELETE\s+FROM\s+[`\"'\[]?(\w+)", re.IGNORECASE)),
    ("SELECT", re.compile(r"^\s*SELECT\b.*?\bFROM\s+[`\"'\[]?(\w+)", re.IGNORECASE | re.DOTALL)),
)

_IGNORED_TABLES = {"alembic_version", "sqlite_master", "sqlite_sequence"}

_SETUP_PATHS_BY_SUITE: dict[str, set[str]] = {
    "test_search_journeys": {"/analyze"},
    "test_feedback_journeys": {"/analyze", "/fetch_initial", "/search_keyword"},
}


def _extract_request_path(label: str) -> str:
    parts = label.split()
    if len(parts) >= 2:
        return parts[1].split("?", 1)[0]
    return ""


def build_stages(events: list[FlowEvent], suite: str) -> list[dict[str, Any]]:
    """Group flat events into per-HTTP-request stages and mark leading setup stages."""
    stages: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    for event in events:
        if event.src == "Client" and event.dst == "FastAPI" and not event.dashed:
            if current is not None:
                stages.append(current)
            current = {
                "index": len(stages),
                "label": _sanitize_label(event.format_label()),
                "path": _extract_request_path(event.format_label()),
                "status": "",
                "is_setup": False,
                "events": [],
            }
        if current is None:
            current = {
                "index": len(stages),
                "label": _sanitize_label(event.format_label()),
                "path": "",
                "status": "",
                "is_setup": False,
                "events": [],
            }
        event_dict: dict[str, Any] = {
            "src": event.src,
            "dst": event.dst,
            "label": _sanitize_label(event.format_label()),
            "dashed": event.dashed,
        }
        if event.details:
            event_dict["details"] = event.details[:6]
            if len(event.details) > 6:
                event_dict["details"].append(f"… +{len(event.details) - 6} more")
        current["events"].append(event_dict)
        if event.src == "FastAPI" and event.dst == "Client" and event.dashed:
            current["status"] = _sanitize_label(event.format_label())

    if current is not None:
        stages.append(current)

    setup_paths = _SETUP_PATHS_BY_SUITE.get(suite, set())
    if setup_paths and len(stages) > 1:
        # Mark leading setup requests only if at least one non-setup stage follows.
        leading = 0
        for stage in stages:
            if stage["path"] in setup_paths:
                leading += 1
            else:
                break
        if 0 < leading < len(stages):
            for idx in range(leading):
                stages[idx]["is_setup"] = True

    return stages


def _sanitize_label(text: str) -> str:
    return re.sub(r"\s+", " ", text).replace(";", ",").replace("#", "num ").strip()


def _safe_filename(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("._") or "flow"


def classify_flow(test_name: str, stages: list[dict[str, Any]]) -> str:
    """Infer a product/test category automatically from test name and recorded HTTP/Vinted hops."""
    lower = test_name.lower()
    if any(k in lower for k in ("perf", "latency", "capacity", "benchmark")):
        return "performance"
    if any(k in lower for k in ("isolated", "isolation", "security")):
        return "security"

    tested_stages = [s for s in stages if not s.get("is_setup")] or stages
    http_statuses = []
    vinted_failed = False
    for stage in tested_stages:
        status_str = stage.get("status", "")
        code_str = status_str.split(" ", 1)[0]
        if code_str.isdigit():
            http_statuses.append(int(code_str))
        for ev in stage.get("events", []):
            if ev.get("src") == "Vinted" and ev.get("dashed"):
                v_code = ev.get("label", "").split(" ", 1)[0]
                if v_code.isdigit() and int(v_code) >= 400:
                    vinted_failed = True

    if any(code >= 500 for code in http_statuses):
        return "error"
    if all(400 <= code < 500 for code in http_statuses) and http_statuses:
        return "validation"
    if any(k in lower for k in ("reject", "requires", "validates", "stale")):
        return "validation"
    if vinted_failed or any(k in lower for k in ("fallback", "best_effort", "keyword_mode", "keyword_seed_mode")):
        return "fallback"
    return "main flow"


FRIENDLY_TEST_TITLES = {
    "test_analyze_returns_a_token_and_analysis": "Analyze reference photo and create session",
    "test_analyze_in_keyword_mode_skips_the_native_upload": "Skip Vinted image upload when keyword seed mode is enabled",
    "test_analyze_native_upload_failure_is_best_effort": "Continue analysis cleanly if Vinted image upload fails",
    "test_analyze_requires_a_file": "Reject photo analysis request when no file is uploaded",
    "test_fetch_initial_native_orders_by_vinted_score_and_persists_the_full_pool": "Image search ranks by Vinted similarity and saves pool",
    "test_fetch_initial_falls_back_to_keyword_when_native_fails": "Fall back to keyword search when Vinted image search fails",
    "test_search_keyword_mints_a_token_without_an_upload": "Keyword-only search creates session and saves pool",
    "test_fetch_initial_uses_the_keyword_scraper_in_keyword_seed_mode": "Use keyword scraper when keyword seed mode is enabled",
    "test_keyword_catalog_non_200_returns_502": "Return 502 error when Vinted keyword catalog blocks request",
    "test_session_endpoints_reject_a_missing_or_unknown_token": "Reject requests with missing or unknown session token (401)",
    "test_fetch_initial_rejects_a_session_without_an_upload": "Reject image search on a keyword-only session (401)",
    "test_stale_query_returns_404": "Return 404 when session points to a missing query",
    "test_fetch_initial_validates_required_fields": "Reject image search with missing required fields (422)",
    "test_rerank_persists_feedback_and_returns_the_reranked_pool": "Rating an item saves feedback and reranks results",
    "test_trait_feedback_runs_the_trait_lane": "Trait adjustment steers results along physical trait lane",
    "test_first_fetch_more_reuses_the_pool_then_pages_two_to_four": "Fetch-more reuses initial pool first, then loads pages 2–4",
    "test_undo_removes_the_last_event_without_fetching": "Undo removes last rating and reranks without fetching",
    "test_feedback_last_previews_the_most_recent_event": "Preview most recent rating for undo",
    "test_trait_profile_returns_pool_axes": "Load trait-axis debug radar for pool and item",
    "test_tokens_are_isolated_between_sessions": "Isolate ratings and undo history between different sessions",
    "test_fetch_initial_skips_failed_and_corrupt_cdn_images": "Skip failed or corrupt thumbnails during image search",
    "test_fetch_initial_survives_total_cdn_failure": "Return empty results when all image-search thumbnails fail",
    "test_search_keyword_skips_failed_cdn_images_and_survives_total_cdn_failure": "Handle partial and total thumbnail failures during keyword search",
    "test_fetch_more_skips_failed_cdn_images": "Skip failed or corrupt thumbnails when loading more results",
    "test_fetch_initial_returns_502_when_native_and_keyword_fallback_both_fail": "Return 502 when both image search and keyword fallback fail",
    "test_analyze_rejects_oversized_upload": "Reject photo upload exceeding maximum size (413)",
    "test_analyze_rejects_wrong_content_type": "Reject unsupported non-image upload type (415)",
    "test_analyze_rejects_empty_and_corrupt_images": "Reject empty or corrupt image uploads (422)",
    "test_analyze_ml_failure_returns_500_without_orphaned_session": "Return 500 on analysis failure without creating an orphaned session",
    "test_rerank_batch_rejects_empty_feedback_and_invalid_concept": "Reject empty batch feedback or unknown trait concept (422)",
    "test_rerank_batch_rejects_session_without_query": "Reject reranking before an initial search has run (401)",
    "test_rerank_batch_failure_leaves_no_poison_pill_feedback": "Keep ratings clean if reranking crashes so the next rating succeeds",
    "test_fetch_more_upstream_failure_is_fail_soft_and_preserves_page_cursor": "Fail soft when next page errors and retry the same page on recovery",
    "test_search_rate_limit_returns_429_with_retry_after": "Enforce search rate limit with 429 and Retry-After header",
    "test_invalid_tokens_do_not_consume_global_heavy_rate_limit": "Reject invalid tokens without spending the global search quota",
    "test_empty_pool_trait_profile_returns_404_and_rerank_batch_returns_empty_pool": "Handle trait profile (404) and rerank (empty pool) after 0-item search",
    "test_special_character_keyword_survives_search_and_fetch_more": "Preserve special characters in keywords across search and pagination",
    "test_multiple_users_search_rerank_fetch_more_and_undo_concurrently": "Five concurrent users search, rate, load more, and undo without cross-talk",
    "test_health_and_other_users_stay_responsive_during_slow_search": "Keep health checks and other users' ratings responsive during a slow search",
}


def humanize_test_name(name: str) -> str:
    if name in FRIENDLY_TEST_TITLES:
        return FRIENDLY_TEST_TITLES[name]
    stem = name.removeprefix("test_")
    words = stem.replace("_", " ").strip()
    return words[:1].upper() + words[1:] if words else name


def humanize_suite_name(file_stem: str) -> str:
    if file_stem in SUITE_TITLES:
        return SUITE_TITLES[file_stem]
    stem = file_stem.removeprefix("test_").replace("_", " ").strip()
    return stem[:1].upper() + stem[1:] if stem else file_stem


def parse_sql_operation(sql: str) -> tuple[str, str] | None:
    """Return ``(verb, table)`` for data queries, or ``None`` for pragmas/tx/migrations."""
    stripped = sql.strip()
    if not stripped:
        return None
    for verb, pattern in _SQL_PATTERNS:
        match = pattern.search(stripped)
        if match:
            table = match.group(1)
            if table.lower() in _IGNORED_TABLES:
                return None
            return verb, table
    return None


def summarize_http_request(
    method: str, url: str, *, json_body: Any = None, files: Any = None, params: Any = None
) -> str:
    path = str(url).split("?", 1)[0]
    hints: list[str] = []
    if files:
        hints.append("image")
    if isinstance(json_body, dict):
        if json_body.get("concept"):
            hints.append(f"concept={json_body['concept']}")
        if json_body.get("aesthetic"):
            hints.append(f"aesthetic={json_body['aesthetic']}")
        if isinstance(json_body.get("feedback"), list) and json_body["feedback"]:
            first = json_body["feedback"][0]
            if isinstance(first, dict):
                if first.get("aesthetic"):
                    hints.append(f"aesthetic={first['aesthetic']}")
                elif first.get("concept"):
                    hints.append(f"concept={first['concept']}")
                elif first.get("feedback_type"):
                    hints.append(str(first["feedback_type"]))
        elif json_body.get("feedback_type"):
            hints.append(str(json_body["feedback_type"]))
    if isinstance(params, dict) and params.get("item_url") or "?" in str(url) and "item_url=" in str(url):
        hints.append("with item_url")
    suffix = f" ({', '.join(hints)})" if hints else ""
    return f"{method.upper()} {path}{suffix}"


def summarize_http_response(response: Any) -> str:
    status = getattr(response, "status_code", "?")
    hints: list[str] = []
    try:
        data = response.json()
    except Exception:
        data = None
    if isinstance(data, dict):
        if "analysis" in data and "token" in data:
            hints.append("token + analysis")
        elif isinstance(data.get("pool"), list):
            hints.append(f"{len(data['pool'])} items")
        elif "mean" in data and "count" in data:
            hints.append(f"axes ({data['count']} items)")
        elif "feedback_type" in data:
            hints.append(f"last={data['feedback_type']}")
        elif "added" in data and "exhausted" in data:
            label = f"+{data['added']} items"
            if data["exhausted"]:
                label += ", exhausted"
            hints.append(label)
    suffix = f" ({', '.join(hints)})" if hints else ""
    return f"{status}{suffix}"


def _truncate_detail(text: str, limit: int = 260) -> str:
    compact = re.sub(r"\s+", " ", text).strip()
    if len(compact) <= limit:
        return compact
    return compact[: limit - 1] + "…"


def _sanitize_row_value(col: str, val: Any) -> Any:
    if val is None:
        return None
    if isinstance(val, (bytes, bytearray, memoryview)):
        return f"<{len(val)} bytes>"
    if isinstance(val, str):
        if "embedding" in col.lower() and len(val) > 40:
            return "<vector>"
        if len(val) > 80:
            return val[:79] + "…"
    return val


def format_sql_rows_detail(table: str, rows: list[Any], columns: list[str]) -> str:
    if not rows:
        return f"{table}: 0 rows"
    previews: list[str] = []
    for row in rows[:3]:
        if columns:
            mapping = {col: _sanitize_row_value(col, row[i]) for i, col in enumerate(columns)}
            previews.append(_truncate_detail(json.dumps(mapping, default=str), 220))
        else:
            previews.append(_truncate_detail(str(tuple(row)), 220))
    if len(rows) > 3:
        previews.append(f"… +{len(rows) - 3} more rows")
    return f"{table} ({len(rows)} row{'s' if len(rows) != 1 else ''}):\n" + "\n".join(previews)


def format_http_request_detail(
    method: str,
    url: str,
    *,
    json_body: Any = None,
    files: Any = None,
    params: Any = None,
) -> str:
    parts = [f"{method.upper()} {url}"]
    if params:
        parts.append(f"params: {json.dumps(params, default=str)}")
    if files:
        file_names = list(files.keys()) if isinstance(files, dict) else ["file"]
        parts.append(f"multipart files: {', '.join(file_names)}")
    if json_body is not None:
        parts.append(_truncate_detail(json.dumps(json_body, default=str), 300))
    return "\n".join(parts)


def format_http_response_detail(response: Any) -> str:
    status = getattr(response, "status_code", "?")
    try:
        data = response.json()
    except Exception:
        return f"HTTP {status}"
    if isinstance(data, dict):
        summary = {}
        for k, v in data.items():
            if k == "pool" and isinstance(v, list):
                summary[k] = f"[{len(v)} items]"
            elif k == "token" and isinstance(v, str):
                summary[k] = v[:10] + "…" if len(v) > 10 else v
            else:
                summary[k] = v
        return f"HTTP {status}\n{_truncate_detail(json.dumps(summary, default=str), 300)}"
    return f"HTTP {status}"


@dataclass
class FlowEvent:
    src: str
    dst: str
    label: str
    dashed: bool = False
    merge_key: tuple[Any, ...] | None = None
    count: int = 1
    items: list[str] | None = None
    details: list[str] | None = None

    def format_label(self) -> str:
        if self.merge_key is not None and self.merge_key[0] == "ml":
            _, _, action = self.merge_key
            if self.items:
                parts = list(dict.fromkeys(self.items))
                return " + ".join(parts)
            return f"{action} ({self.count})"
        if self.merge_key is not None and self.merge_key[0] == "sql_select":
            tables = list(dict.fromkeys(self.items or []))
            return f"SELECT {', '.join(tables)}"
        if self.merge_key is not None and self.merge_key[0] == "sql":
            _, verb, table = self.merge_key
            if self.count == 1:
                return f"{verb} {table}"
            return f"{verb} {table} (x{self.count})"
        return self.label


class FlowRecorder:
    """Thread-safe per-test event collector with adjacent-hop coalescing."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.events: list[FlowEvent] = []
        self._in_request = 0

    @property
    def in_request(self) -> bool:
        with self._lock:
            return self._in_request > 0

    def begin_request(self) -> None:
        with self._lock:
            self._in_request += 1

    def end_request(self) -> None:
        with self._lock:
            self._in_request = max(0, self._in_request - 1)

    def record(
        self,
        src: str,
        dst: str,
        label: str,
        *,
        dashed: bool = False,
        merge_key: tuple[Any, ...] | None = None,
        count: int = 1,
        item: str | None = None,
        detail: str | None = None,
    ) -> None:
        clean_label = _sanitize_label(label)
        with self._lock:
            if merge_key is not None and self.events:
                prev = self.events[-1]
                if prev.src == src and prev.dst == dst and prev.dashed == dashed and prev.merge_key == merge_key:
                    prev.count += count
                    if item is not None:
                        if prev.items is None:
                            prev.items = []
                        prev.items.append(item)
                    if detail is not None:
                        if prev.details is None:
                            prev.details = []
                        prev.details.append(detail)
                    return
            self.events.append(
                FlowEvent(
                    src=src,
                    dst=dst,
                    label=clean_label,
                    dashed=dashed,
                    merge_key=merge_key,
                    count=count,
                    items=[item] if item is not None else None,
                    details=[detail] if detail is not None else None,
                )
            )

    def record_sql_write(self, sql: str, rowcount: int, lastrowid: int | None = None) -> None:
        if not self.in_request:
            return
        parsed = parse_sql_operation(sql)
        if parsed is None:
            return
        verb, table = parsed
        raw_sql = _truncate_detail(sql, 240)
        past = {"INSERT": "inserted", "UPDATE": "updated", "DELETE": "deleted"}.get(verb, "affected")
        rows_affected = max(0, rowcount) if rowcount is not None and rowcount >= 0 else 1
        resp_detail = f"{rows_affected} row(s) {past}"
        if verb == "INSERT" and lastrowid:
            resp_detail += f" (lastrowid={lastrowid})"
        self.record(
            "FastAPI",
            "SQLite",
            f"{verb} {table}",
            merge_key=("sql", verb, table),
            count=max(1, rows_affected),
            detail=f"{raw_sql}\n→ {resp_detail}",
        )

    def record_sql_select_result(self, sql: str, table: str, rows: list[Any], columns: list[str]) -> None:
        if not self.in_request:
            return
        raw_sql = _truncate_detail(sql, 240)
        rows_detail = format_sql_rows_detail(table, rows, columns)
        self.record(
            "FastAPI",
            "SQLite",
            f"SELECT {table}",
            merge_key=("sql_select",),
            item=table,
            detail=f"{raw_sql}\n→ {rows_detail}",
        )

    def record_ml(self, model_name: str, action: str, count: int = 1, *, dim: int | None = None) -> None:
        if not self.in_request:
            return
        resp_detail = f"returned shape=({count}, {dim}), dtype=float32" if dim else f"returned {count} vectors"
        if model_name == "FashionCLIP":
            self.record(
                "FastAPI",
                model_name,
                f"{action} ({count})",
                merge_key=("ml", model_name, "classify"),
                count=count,
                item=action,
                detail=f"FashionCLIP {action}: {count} item(s)\n→ {resp_detail}",
            )
            return
        self.record(
            "FastAPI",
            model_name,
            f"{action} ({count})",
            merge_key=("ml", model_name, action),
            count=count,
            detail=f"{model_name} {action}: {count} image(s)\n→ {resp_detail}",
        )

    def snapshot_events(self) -> list[FlowEvent]:
        with self._lock:
            return list(self.events)

    def participants(self) -> list[str]:
        with self._lock:
            seen = set()
            for event in self.events:
                seen.add(event.src)
                seen.add(event.dst)
            return [p for p in PARTICIPANT_ORDER if p in seen]

    def to_mermaid(self) -> str:
        with self._lock:
            seen = set()
            for event in self.events:
                seen.add(event.src)
                seen.add(event.dst)
            lines = ["sequenceDiagram"]
            for participant in (p for p in PARTICIPANT_ORDER if p in seen):
                lines.append(f"    participant {participant}")
            for event in self.events:
                arrow = "-->>" if event.dashed else "->>"
                lines.append(f"    {event.src}{arrow}{event.dst}: {_sanitize_label(event.format_label())}")
            return "\n".join(lines) + "\n"


class FlowCollector:
    """Session-level accumulator that writes `.mmd` files and `flows.json`."""

    def __init__(self, out_dir: Path) -> None:
        self.out_dir = out_dir
        self._records: list[dict[str, Any]] = []

    def add(
        self,
        *,
        file_stem: str,
        test_name: str,
        nodeid: str,
        docstring: str | None,
        recorder: FlowRecorder,
    ) -> None:
        events = recorder.snapshot_events()
        if not events:
            return
        stages = build_stages(events, file_stem)
        self._records.append(
            {
                "id": f"{file_stem}__{test_name}",
                "suite": file_stem,
                "suite_title": humanize_suite_name(file_stem),
                "test_name": test_name,
                "title": humanize_test_name(test_name),
                "category": classify_flow(test_name, stages),
                "docstring": (docstring or "").strip(),
                "nodeid": nodeid,
                "participants": recorder.participants(),
                "event_count": len(events),
                "stages": stages,
                "mermaid": recorder.to_mermaid(),
            }
        )

    def write(self) -> Path:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        suites_by_id: dict[str, dict[str, Any]] = {}
        for item in self._records:
            suite_id = item["suite"]
            suite = suites_by_id.setdefault(
                suite_id,
                {
                    "id": suite_id,
                    "title": item["suite_title"],
                    "flows": [],
                },
            )
            mmd_rel = f"{_safe_filename(suite_id)}/{_safe_filename(item['test_name'])}.mmd"
            mmd_path = self.out_dir / mmd_rel
            mmd_path.parent.mkdir(parents=True, exist_ok=True)
            mmd_path.write_text(item["mermaid"], encoding="utf-8")
            suite["flows"].append(
                {
                    "id": item["id"],
                    "name": item["test_name"],
                    "title": item["title"],
                    "category": item["category"],
                    "docstring": item["docstring"],
                    "nodeid": item["nodeid"],
                    "participants": item["participants"],
                    "event_count": item["event_count"],
                    "stages": item["stages"],
                    "mmd_path": mmd_rel,
                    "mermaid": item["mermaid"],
                }
            )

        manifest = {
            "schema_version": 1,
            "kind": "backend-e2e",
            "suite_count": len(suites_by_id),
            "flow_count": len(self._records),
            "suites": list(suites_by_id.values()),
        }
        manifest_path = self.out_dir / "flows.json"
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        return manifest_path
