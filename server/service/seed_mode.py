"""Seed-mode switch, read per request so flipping it needs no rebuild.

``RS_SEED_MODE=keyword`` forces the deprecated keyword scraper; anything else uses
native image search. A runtime toggle without a restart is deliberately deferred.
"""

import logging
import os

logger = logging.getLogger(__name__)

VALID_MODES = ("native", "keyword")


def get_seed_mode() -> str:
    mode = os.getenv("RS_SEED_MODE", "native").strip().lower()
    if mode not in VALID_MODES:
        logger.warning("Unknown RS_SEED_MODE=%r; using native", mode)
        return "native"
    return mode
