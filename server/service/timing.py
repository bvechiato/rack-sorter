"""Small helper for elapsed-time logs around slow phases."""

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager


@contextmanager
def timed(logger: logging.Logger, label: str, **fields: object) -> Iterator[None]:
    """Log ``label elapsed=Xs ...`` even if the phase raises."""
    start = time.perf_counter()
    try:
        yield
    finally:
        elapsed = time.perf_counter() - start
        detail = "".join(f" {key}={value}" for key, value in fields.items())
        logger.info("%s elapsed=%.3fs%s", label, elapsed, detail)
