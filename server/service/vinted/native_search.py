"""Vinted native image search: guest session, query-image upload, catalog parsing.

Sessions are created per call so guest cookies never leak across uploads or restarts.
The keyword scraper in ``service.vinted.scraper`` remains the deprecated fallback.
"""

import logging
import os
import re
from dataclasses import dataclass

import curl_cffi
from curl_cffi import requests

from dtos import SearchItem
from service.vinted.brand_filter import extract_brand_from_alt
from service.vinted.vinted_gate import throttle

logger = logging.getLogger(__name__)

# Hosts are overridable so hermetic tests can point at a local stub server.
VINTED_HOST = os.getenv("RS_VINTED_HOST", "https://www.vinted.co.uk")
API_HOST = os.getenv("RS_VINTED_API_HOST", "https://api.vinted.co.uk")
IMPERSONATE = "chrome124"
UPLOAD_PATH = "/images/public/api/v2/images"
CATALOG_PATH = "/catalog"
TIMEOUT = 20
MAX_ITEMS = 150

_ITEM_START = re.compile(r'"productItem":\{')
_TITLE = re.compile(r'"title":"([^"]*)"')
_URL = re.compile(r'"url":"(/items/[^"]+)"')
_THUMBNAIL = re.compile(r'"thumbnailUrl":"([^"]+)"')
_SCORE = re.compile(r'"searchScore":(\d+(?:\.\d+)?)')
_FIRST_LINE = re.compile(r'"firstLine":"([^"]*)"')
_ACCESSIBILITY_LABEL = re.compile(r'"accessibilityLabel":"([^"]*)"')
_TOTAL_PAGES = re.compile(r'"total_pages":(\d+)')


class NativeSearchError(RuntimeError):
    """The native path could not produce a usable page of results."""


@dataclass
class NativePage:
    items: set[SearchItem]
    total_pages: int | None = None


def close_session(session: requests.Session) -> None:
    """Close a session if it exposes ``close()`` (test fakes may omit it)."""
    close = getattr(session, "close", None)
    if callable(close):
        close()


def create_guest_session() -> requests.Session:
    """Mint anonymous cookies with a homepage GET; upload and catalog need them."""
    session: requests.Session = requests.Session()
    try:
        throttle()
        response = session.get(f"{VINTED_HOST}/", impersonate=IMPERSONATE, timeout=TIMEOUT)
        if response.status_code != 200:
            raise NativeSearchError(f"Vinted guest session failed ({response.status_code})")
    except BaseException:
        close_session(session)
        raise
    return session


def upload_query_image(image_bytes: bytes, content_type: str = "image/jpeg") -> str:
    """Upload the reference photo and return its ``search_by_image_id``."""
    extension = {"image/png": "png", "image/webp": "webp"}.get(content_type, "jpg")
    session = create_guest_session()
    try:
        # curl_cffi has no requests-style `files=`; its CurlMime must be closed explicitly.
        multipart = curl_cffi.CurlMime()
        multipart.addpart(
            name="stream",
            filename=f"search-by-image-crop.{extension}",
            content_type=content_type,
            data=image_bytes,
        )
        try:
            throttle()
            response = session.post(
                f"{API_HOST}{UPLOAD_PATH}",
                headers={"Platform": "web", "X-Next-App": "marketplace-web", "Locale": "en-GB"},
                multipart=multipart,
                data={"photo_type": "query_image"},
                impersonate=IMPERSONATE,
                timeout=TIMEOUT,
            )
        finally:
            multipart.close()
        if response.status_code != 200:
            raise NativeSearchError(f"Vinted query-image upload failed ({response.status_code})")
        try:
            image_id = response.json()["id"]
        except (ValueError, KeyError, TypeError) as exc:
            raise NativeSearchError("Vinted upload response had no image id") from exc
        if not image_id:
            raise NativeSearchError("Vinted upload response had no image id")
        return image_id
    finally:
        close_session(session)


def fetch_image_search_page(params: str) -> NativePage:
    """Fetch one catalog page of image-search results and parse its RSC payload."""
    session = create_guest_session()
    try:
        throttle()
        response = session.get(
            f"{VINTED_HOST}{CATALOG_PATH}?{params}",
            headers={"Accept-Language": "en-GB,en;q=0.9"},
            impersonate=IMPERSONATE,
            timeout=TIMEOUT,
        )
        if response.status_code != 200:
            raise NativeSearchError(f"Vinted image-search catalog failed ({response.status_code})")

        page = parse_catalog_html(response.text)
        if not page.items:
            raise NativeSearchError("Vinted image-search catalog contained no usable items")
        return page
    finally:
        close_session(session)


def parse_catalog_html(html: str) -> NativePage:
    """Extract ranked listings from the escaped Next.js RSC payload in catalog HTML."""
    payload = html.replace('\\"', '"').replace("\\/", "/")

    items: set[SearchItem] = set()
    seen_urls: set[str] = set()
    starts = [match.start() for match in _ITEM_START.finditer(payload)]
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else len(payload)
        chunk = payload[start:end]

        url_match = _URL.search(chunk)
        if not url_match:
            continue
        url = f"{VINTED_HOST}{url_match.group(1)}"
        if url in seen_urls:
            continue

        title_match = _TITLE.search(chunk)
        image_match = _THUMBNAIL.search(chunk)
        score_match = _SCORE.search(chunk)
        first_line_match = _FIRST_LINE.search(chunk)
        alt_match = _ACCESSIBILITY_LABEL.search(chunk)
        image_url = normalise_image_url(image_match.group(1)) if image_match else None

        data: dict[str, object] = {}
        if score_match:
            # Ordinal, non-comparable across responses: metadata only, never a rank.
            data["vinted_search_score"] = float(score_match.group(1))
        brand = first_line_match.group(1).strip() if first_line_match else ""
        if not brand or brand == "$undefined":
            brand = extract_brand_from_alt(alt_match.group(1)) or "" if alt_match else ""
        if brand:
            data["brand"] = brand
        items.add(
            SearchItem(
                title=title_match.group(1) if title_match else "Secondhand Item",
                url=url,
                image_url=image_url,
                data=data,
            )
        )
        seen_urls.add(url)
        if len(items) >= MAX_ITEMS:
            break

    pages = _TOTAL_PAGES.search(payload)
    return NativePage(items=items, total_pages=int(pages.group(1)) if pages else None)


def normalise_image_url(url: str) -> str:
    if url.startswith("//"):
        return f"https:{url}"
    return url
