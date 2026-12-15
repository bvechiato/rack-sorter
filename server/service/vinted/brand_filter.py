"""Brand extraction and exclusion matching for Vinted catalog items.

Brand exclusions are applied as a lossless display/rerank filter: the full scraped
pool stays stored in SQLite so adding, removing, or undoing a brand exclusion
immediately refills or restores items without re-scraping Vinted.
"""

import re
from collections.abc import Sequence

from dtos import RerankFeedback, SearchItem

MAX_EXCLUDED_BRANDS = 20
MAX_BRAND_LENGTH = 50

_NON_ALNUM = re.compile(r"[^a-z0-9\s]")
_WHITESPACE = re.compile(r"\s+")
_ALT_BRAND = re.compile(r"\bbrand:\s*([^,]+)", re.IGNORECASE)


def normalize_brand(value: str | None) -> str:
    """Lowercase and strip punctuation/extra spaces (e.g. 'H&M' -> 'hm')."""
    if not value:
        return ""
    cleaned = _NON_ALNUM.sub("", value.lower())
    return _WHITESPACE.sub(" ", cleaned).strip()


def extract_brand_from_alt(alt_text: str | None) -> str | None:
    """Extract the structured brand from Vinted's accessibilityLabel / img alt text."""
    if not alt_text:
        return None
    match = _ALT_BRAND.search(alt_text)
    if not match:
        return None
    brand = match.group(1).strip()
    return brand or None


def sanitize_excluded_brands(brands: Sequence[str] | None) -> list[str]:
    """Trim, deduplicate by normalised form, and enforce length/count caps."""
    if not brands:
        return []
    result: list[str] = []
    seen: set[str] = set()
    for raw in brands:
        if not isinstance(raw, str):
            continue
        cleaned = raw.strip()[:MAX_BRAND_LENGTH].strip()
        norm = normalize_brand(cleaned)
        if not norm or norm in seen:
            continue
        seen.add(norm)
        result.append(cleaned)
        if len(result) >= MAX_EXCLUDED_BRANDS:
            break
    return result


def active_excluded_brands(brand_feedback: Sequence[RerankFeedback]) -> list[str]:
    """Resolve append-only brand feedback with last-write-wins (LESS=excluded, MORE=restored)."""
    latest: dict[str, RerankFeedback] = {}
    for fb in brand_feedback:
        norm = normalize_brand(fb.brand)
        if not norm:
            continue
        latest.pop(norm, None)
        latest[norm] = fb
    return [fb.brand.strip() for fb in latest.values() if fb.brand and fb.feedback_type == "LESS"]


def _matches_normalized(item: SearchItem, needles: Sequence[str]) -> bool:
    brand_norm = normalize_brand(item.data.get("brand") if isinstance(item.data, dict) else None)
    title_norm = normalize_brand(item.title)
    for needle in needles:
        if brand_norm and (brand_norm == needle or brand_norm.startswith(f"{needle} ") or f" {needle}" in brand_norm):
            return True
        if title_norm and re.search(rf"(?:^|\s){re.escape(needle)}(?:\s|$)", title_norm):
            return True
    return False


def filter_excluded_brands(items: Sequence[SearchItem], excluded_brands: Sequence[str]) -> list[SearchItem]:
    """Return items that do not match any excluded brand (structured brand or whole-word title)."""
    needles = [norm for b in excluded_brands if (norm := normalize_brand(b))]
    if not needles:
        return list(items)
    return [item for item in items if not _matches_normalized(item, needles)]
