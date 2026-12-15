"""Deprecated keyword-based Vinted scraper.

Native image search (``service.vinted.native_search``) is the primary seed source. This
module stays intact as the fallback if image uploads stop working, and for
``RS_SEED_MODE=keyword``. Do not delete it.
"""

import logging
import os
import re
from urllib.parse import quote_plus

from bs4 import BeautifulSoup
from curl_cffi import requests
from fastapi import HTTPException

from dtos import SearchItem
from service.vinted.brand_filter import extract_brand_from_alt
from service.vinted.vinted_gate import throttle

logger = logging.getLogger(__name__)

# Overridable for the hermetic E2E stub server; defaults to production Vinted.
VINTED_HOST = os.getenv("RS_VINTED_HOST", "https://www.vinted.co.uk")

# Match any Vinted CDN image host (e.g. images1.vinted.net, images2.vinted.net, images.vinted.net).
_VINTED_IMAGE_URL = re.compile(r"^(?:https?:)?//(?:[a-z0-9-]+\.)*vinted\.net/", re.IGNORECASE)


def build_query_params(request, include_keyword: bool = True) -> str:
    """Translate a fetch_initial request into Vinted catalog query params.

    ``include_keyword=False`` omits ``search_text`` for the native image route,
    which ranks by the uploaded photo instead of a keyword.
    """
    keyword = quote_plus(str(request.keyword))
    from service.static.CONSTANTS import COLOUR_MAP, VINTED_CATEGORY_MAP

    catalog_id = VINTED_CATEGORY_MAP.get(request.selectedCategory, "")
    colour_ids: list[str] = []
    for c_name in request.selectedColors.split(","):
        # "Clear" is the client's "no colour filter" sentinel, not a real Vinted colour.
        if c_name != "Clear":
            mapped = COLOUR_MAP.get(c_name)
            if mapped:
                colour_ids.extend(mapped)

    params = []
    if include_keyword:
        params.append(f"search_text={keyword}")
    if catalog_id:
        params.append(f"catalog[]={quote_plus(str(catalog_id))}")
    for c_id in colour_ids:
        params.append(f"color_ids[]={quote_plus(str(c_id))}")
    if request.selectedSizes:
        for size_id in request.selectedSizes.split(","):
            if size_id:
                params.append(f"size_ids[]={quote_plus(size_id)}")
    if request.maxPrice:
        params.extend((f"price_to={quote_plus(str(request.maxPrice))}", "currency=GBP"))
    if request.selectedConditions:
        for cid in request.selectedConditions.split(","):
            if cid:
                params.append(f"status_ids[]={quote_plus(cid)}")
    return "&".join(params)


def scrape_vinted_pool(query_params: str) -> list[SearchItem]:
    """Scrape keyword-filtered catalog HTML, preserving Vinted's parse order.

    Kept working for ``RS_SEED_MODE=keyword``, native seeding failures and keyword-only
    searches. A list (with a set only for dedupe) makes the first-24 window deterministic.
    """

    url = f"{VINTED_HOST}/catalog?&{query_params}"

    logger.debug("Target Scraping URL Generated: %s", url)

    headers = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
        "Accept-Language": "en-GB,en;q=0.9",
        "Connection": "keep-alive",
    }

    try:
        throttle()
        response = requests.get(url, headers=headers, impersonate="chrome124", timeout=10)

        if response.status_code != 200:
            logger.error(f"\nVinted responded with bad status: {response.status_code} \n {response.text}")
            raise HTTPException(status_code=502, detail="Vinted protection wall blocked request")

        soup = BeautifulSoup(response.text, "html.parser")
        items_pool: list[SearchItem] = []
        seen_urls: set[str] = set()

        for item_div in soup.find_all("div", class_=re.compile(r"feed-grid__item|item-box")):
            img_tag = item_div.find("img")
            link_tag = item_div.find("a", href=True)

            if img_tag and link_tag:
                img_url = img_tag.get("src") or img_tag.get("data-src")
                href = link_tag["href"]
                title = img_tag.get("alt", "Secondhand Item")

                if img_url and _VINTED_IMAGE_URL.search(img_url):
                    normalised_img_url = f"https:{img_url}" if img_url.startswith("//") else img_url
                    full_href = href if href.startswith("http") else f"{VINTED_HOST}{href}"

                    if full_href in seen_urls:
                        continue

                    seen_urls.add(full_href)
                    brand = extract_brand_from_alt(title)
                    data = {"brand": brand} if brand else {}
                    items_pool.append(SearchItem(title=title, url=full_href, image_url=normalised_img_url, data=data))
            if len(items_pool) >= 150:
                break

        if items_pool:
            logger.info("Collected %d unique, deduplicated items.", len(items_pool))
        else:
            logger.warning(
                "Vinted keyword scrape returned 0 items (possible protection wall or no matches): %s",
                query_params,
            )
        return items_pool

    except HTTPException as http_err:
        raise http_err
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Scraper sub-system error: {str(e)}") from e
