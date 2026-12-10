import os
import sys

import pytest

# Ensure the `server` package root is on sys.path so tests can import `repository` and `service`.
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import service.vinted_gate as vinted_gate  # noqa: E402


@pytest.fixture(autouse=True)
def no_vinted_delay(monkeypatch):
    """Keep the hermetic suites fast; production uses the configured 2-second gap."""
    monkeypatch.setattr(vinted_gate, "MIN_INTERVAL_SECONDS", 0.0)
