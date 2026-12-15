import os
import sys
from pathlib import Path

import pytest

# Ensure the `server` package root is on sys.path so tests can import `repository` and `service`.
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import api.limits as limits  # noqa: E402
import service.vinted.vinted_gate as vinted_gate  # noqa: E402


def pytest_addoption(parser):
    parser.addoption(
        "--emit-flows",
        action="store",
        default=None,
        help="Directory to write Mermaid sequence diagrams and flows.json for E2E tests.",
    )


def pytest_configure(config):
    emit_dir = config.getoption("--emit-flows")
    if emit_dir:
        from tests.e2e.flow_recorder import FlowCollector

        config._flow_collector = FlowCollector(Path(emit_dir))
    else:
        config._flow_collector = None


def pytest_sessionfinish(session, exitstatus):
    collector = getattr(session.config, "_flow_collector", None)
    if collector is not None and exitstatus == 0:
        collector.write()


@pytest.fixture(autouse=True)
def no_vinted_delay(monkeypatch):
    """Keep the hermetic suites fast; production uses the configured 2-second gap."""
    monkeypatch.setattr(vinted_gate, "MIN_INTERVAL_SECONDS", 0.0)


@pytest.fixture(autouse=True)
def no_rate_limits(monkeypatch):
    """Limit tests set their own values; ordinary tests must not share a bucket."""
    for buckets in (limits.IP_LIMITS, limits.TOKEN_LIMITS, limits.GLOBAL_LIMITS):
        for name in buckets:
            monkeypatch.setitem(buckets, name, 1_000_000)
    limits._hits.clear()
    yield
    limits._hits.clear()
