"""Enforce the AGENTS.md no-import-time-side-effects rule across all server modules.

Importing any module under ``server/`` must never open a SQLite connection, load an ML
model/processor/ONNX session, or perform an HTTP/network request. Those belong in
``main.lifespan`` or lazy getters.
"""

from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
import traceback
from pathlib import Path

SERVER_ROOT = Path(__file__).resolve().parent.parent
EXCLUDED_TOP_DIRS = frozenset(
    {
        "tests",
        "migrations",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        "dist",
        "build",
    }
)


class ImportSideEffectError(RuntimeError):
    """Raised when a guarded DB, ML, or network call runs during module import."""


def discover_server_modules(root: Path = SERVER_ROOT) -> list[str]:
    """Return dotted names for all non-test, non-migration Python modules under ``server/``."""
    modules: list[str] = []
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root)
        if any(part.startswith(".") or part in EXCLUDED_TOP_DIRS for part in rel.parts):
            continue
        if rel.name == "__init__.py":
            if rel.parent.parts:
                modules.append(".".join(rel.parent.parts))
        else:
            modules.append(".".join((*rel.parent.parts, rel.stem)))
    return modules


def _make_guard(target: str, violations: list[dict[str, str]], *, as_classmethod: bool = False):
    def _blocked(*args, **kwargs):
        violation = {
            "target": target,
            "stack": "".join(traceback.format_stack(limit=8)),
        }
        violations.append(violation)
        raise ImportSideEffectError(f"Forbidden import-time call to {target}")

    return classmethod(_blocked) if as_classmethod else _blocked


def _install_guards(violations: list[dict[str, str]]) -> list[str]:
    """Monkeypatch DB, ML loader, and HTTP entry points before importing server modules."""
    import http.client
    import sqlite3
    import urllib.request

    guarded: list[str] = []

    def patch(obj: object, attr: str, label: str, *, as_classmethod: bool = False) -> None:
        if hasattr(obj, attr):
            setattr(obj, attr, _make_guard(label, violations, as_classmethod=as_classmethod))
            guarded.append(label)

    # 1. Database connections
    patch(sqlite3, "connect", "sqlite3.connect")

    # 2. Stdlib HTTP / network calls
    patch(urllib.request, "urlopen", "urllib.request.urlopen")
    patch(urllib.request.OpenerDirector, "open", "urllib.request.OpenerDirector.open")
    patch(http.client.HTTPConnection, "connect", "http.client.HTTPConnection.connect")
    patch(http.client.HTTPSConnection, "connect", "http.client.HTTPSConnection.connect")

    # 3. Third-party HTTP clients (optional imports so minimal environments still work)
    try:
        import requests
    except ImportError:
        requests = None
    if requests is not None:
        patch(requests.Session, "request", "requests.Session.request")
        patch(requests, "request", "requests.request")
        patch(requests, "get", "requests.get")
        patch(requests, "post", "requests.post")

    try:
        import httpx
    except ImportError:
        httpx = None
    if httpx is not None:
        patch(httpx.Client, "send", "httpx.Client.send")
        patch(httpx.AsyncClient, "send", "httpx.AsyncClient.send")
        patch(httpx, "request", "httpx.request")
        patch(httpx, "get", "httpx.get")
        patch(httpx, "post", "httpx.post")

    try:
        from curl_cffi import requests as curl_requests
    except ImportError:
        curl_requests = None
    if curl_requests is not None:
        patch(curl_requests.Session, "request", "curl_cffi.requests.Session.request")
        patch(curl_requests, "request", "curl_cffi.requests.request")
        patch(curl_requests, "get", "curl_cffi.requests.get")
        patch(curl_requests, "post", "curl_cffi.requests.post")

    # 4. ML model / processor / ONNX session construction
    try:
        import transformers
    except ImportError:
        transformers = None
    if transformers is not None:
        for cls_name in (
            "AutoModel",
            "AutoImageProcessor",
            "AutoProcessor",
            "AutoTokenizer",
            "CLIPModel",
            "CLIPProcessor",
            "PreTrainedModel",
            "ProcessorMixin",
        ):
            cls = getattr(transformers, cls_name, None)
            if cls is not None:
                patch(cls, "from_pretrained", f"transformers.{cls_name}.from_pretrained", as_classmethod=True)

    try:
        import onnxruntime
    except ImportError:
        onnxruntime = None
    if onnxruntime is not None:
        patch(onnxruntime, "InferenceSession", "onnxruntime.InferenceSession")

    return guarded


def _run_subprocess_check(report_path: Path) -> int:
    violations: list[dict[str, str]] = []
    guarded = _install_guards(violations)

    if str(SERVER_ROOT) not in sys.path:
        sys.path.insert(0, str(SERVER_ROOT))

    modules = discover_server_modules(SERVER_ROOT)
    import_errors: list[dict[str, str]] = []

    for mod_name in modules:
        before_count = len(violations)
        try:
            importlib.import_module(mod_name)
        except ImportSideEffectError as exc:
            for item in violations[before_count:]:
                item.setdefault("module", mod_name)
            if len(violations) == before_count:
                violations.append({"module": mod_name, "target": str(exc), "stack": traceback.format_exc()})
        except Exception as exc:
            import_errors.append(
                {
                    "module": mod_name,
                    "error": f"{type(exc).__name__}: {exc}",
                    "traceback": traceback.format_exc(),
                }
            )

    report_path.write_text(
        json.dumps(
            {
                "modules": modules,
                "guarded": guarded,
                "violations": violations,
                "import_errors": import_errors,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return 1 if (violations or import_errors) else 0


def test_server_modules_have_no_import_time_side_effects(tmp_path: Path) -> None:
    """Every server module imports cleanly in a fresh interpreter with no DB, ML, or HTTP calls."""
    discovered = discover_server_modules()
    expected_core = {
        "config",
        "dtos",
        "main",
        "api.routes.analyze",
        "api.routes.health",
        "api.routes.search",
        "model.repository.db",
        "service.search.anchor",
        "service.ml.dino_backend",
        "service.ml.identifier",
        "service.ml.image_fetcher",
        "service.vinted.native_search",
        "service.search.visual_rank",
    }
    missing = expected_core - set(discovered)
    assert not missing, f"Module discovery missed expected server modules: {sorted(missing)}"

    report_path = tmp_path / "import_side_effects_report.json"
    env = os.environ.copy()
    env.setdefault("RS_WARM_MODELS", "0")

    proc = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), str(report_path)],
        cwd=str(SERVER_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert report_path.exists(), (
        f"Import guard subprocess exited with code {proc.returncode} without writing report.\n"
        f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["modules"] == discovered
    assert not report["violations"], "Import-time side effects detected:\n" + json.dumps(report["violations"], indent=2)
    assert not report["import_errors"], "Unexpected errors while importing server modules:\n" + json.dumps(
        report["import_errors"], indent=2
    )
    assert proc.returncode == 0


def test_import_guards_block_forbidden_calls() -> None:
    """Self-check that the guard harness actually raises ImportSideEffectError on forbidden calls."""
    import pytest

    violations: list[dict[str, str]] = []
    sqlite_guard = _make_guard("sqlite3.connect", violations)
    urlopen_guard = _make_guard("urllib.request.urlopen", violations)
    model_guard = _make_guard("transformers.AutoModel.from_pretrained", violations, as_classmethod=True)

    for fn in (sqlite_guard, urlopen_guard):
        with pytest.raises(ImportSideEffectError):
            fn(":memory:")

    class _DummyModel:
        from_pretrained = model_guard

    with pytest.raises(ImportSideEffectError):
        _DummyModel.from_pretrained("dummy/model")

    assert [v["target"] for v in violations] == [
        "sqlite3.connect",
        "urllib.request.urlopen",
        "transformers.AutoModel.from_pretrained",
    ]


if __name__ == "__main__":
    raise SystemExit(_run_subprocess_check(Path(sys.argv[1])))
