import logging

import pytest

from service.timing import timed


def test_timed_logs_elapsed_and_fields(caplog):
    logger = logging.getLogger("test.timing")
    with caplog.at_level(logging.INFO, logger="test.timing"):
        with timed(logger, "phase", items=3):
            pass
    assert "phase elapsed=" in caplog.text
    assert "items=3" in caplog.text


def test_timed_logs_elapsed_even_on_error(caplog):
    logger = logging.getLogger("test.timing")
    with caplog.at_level(logging.INFO, logger="test.timing"):
        with pytest.raises(ValueError):
            with timed(logger, "broken"):
                raise ValueError("boom")
    assert "broken elapsed=" in caplog.text

