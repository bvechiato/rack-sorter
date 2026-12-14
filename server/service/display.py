"""Display cap for every search response.

The stored pool is untouched: only what crosses the HTTP boundary is capped, so
feedback and page fetches still rerank the whole pool. Native initial responses are
ordered by Vinted's ordinal score before the cap; keyword responses keep scrape or
rerank order.
"""

from dtos import SearchItem

DISPLAY_LIMIT = 24


def is_native_query(query_params: str | None) -> bool:
    """Stored query params identify the native image-search path."""
    return bool(query_params and "search_by_image_id=" in query_params)


def _vinted_score(item: SearchItem) -> float:
    """Vinted's ordinal score, used only to pick the first visible window."""
    value = getattr(item, "data", {}).get("vinted_search_score")
    if value is None:
        return float("-inf")
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("-inf")


def display_items(items, query_params: str | None, *, order_by_vinted: bool = False) -> list[SearchItem]:
    """Return at most DISPLAY_LIMIT items in the current order.

    ``order_by_vinted`` is used only for the initial native response: reranked items
    already carry the local DINO-based order and must not be re-sorted by Vinted's
    score. Keyword responses keep their scrape order before feedback and rerank order
    afterwards.
    """
    visible = list(items)
    if order_by_vinted and is_native_query(query_params):
        visible = sorted(visible, key=_vinted_score, reverse=True)
    return visible[:DISPLAY_LIMIT]
