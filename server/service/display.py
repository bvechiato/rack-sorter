"""Display cap for the native image-search flow.

The stored pool is untouched: only what crosses the HTTP boundary is capped. The
keyword fallback keeps returning the whole pool as before.
"""

from dtos import SearchItem

DISPLAY_LIMIT = 24


def is_native_query(query_params: str | None) -> bool:
    """Stored query params identify the native image-search path."""
    return bool(query_params and "search_by_image_id=" in query_params)


def _vinted_score(item: SearchItem) -> float:
    """Vinted's ordinal score, used only to pick the first visible window."""
    value = getattr(item, "data", {}).get("vinted_search_score")
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("-inf")


def display_items(items, query_params: str | None, *, order_by_vinted: bool = False) -> list[SearchItem]:
    """Cap native results at DISPLAY_LIMIT; leave keyword results as-is.

    ``order_by_vinted`` is used only for the initial response: reranked items already
    carry the local DINO-based order and must not be re-sorted by Vinted's score.
    """
    if not is_native_query(query_params):
        return list(items)
    if order_by_vinted:
        items = sorted(items, key=_vinted_score, reverse=True)
    return list(items)[:DISPLAY_LIMIT]
