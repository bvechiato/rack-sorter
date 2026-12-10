"""Global spacer for outbound Vinted API/scrape calls.

Every guest-session GET, query-image upload and catalog page goes through here, so
calls from different users and endpoints are spaced apart process-wide. Image CDN
downloads are deliberately not gated: at 96 images per search a 2-second gap would
add minutes to a request.
"""

import threading
import time

from config import VINTED_MIN_INTERVAL_SECONDS

MIN_INTERVAL_SECONDS = VINTED_MIN_INTERVAL_SECONDS

_lock = threading.Lock()
_next_allowed = 0.0


def throttle() -> None:
    """Wait until the next outbound Vinted call is allowed, then claim that slot."""
    global _next_allowed
    with _lock:
        now = time.monotonic()
        wait = _next_allowed - now
        if wait > 0:
            time.sleep(wait)
            now = time.monotonic()
        _next_allowed = now + MIN_INTERVAL_SECONDS
