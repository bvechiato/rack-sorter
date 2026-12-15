"""Parallel fetching of candidate listing images from the Vinted CDN."""

import logging
import threading
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor

import cloudscraper

from dtos import SearchItem

logger = logging.getLogger(__name__)

IMAGE_DOWNLOAD_WORKERS = 8

scrapers = threading.local()


def get_image_scraper():
    """One cloudscraper per worker thread; created lazily, never at import time."""
    scraper = getattr(scrapers, "scraper", None)
    if scraper is None:
        scraper = cloudscraper.create_scraper()
        scrapers.scraper = scraper
    return scraper


def fetch_image_bytes_from_url(url: str) -> bytes | None:
    try:
        response = get_image_scraper().get(url, timeout=3)
    except Exception as e:
        logger.warning("Failed to fetch image from %s: %s", url, e)
        return None
    if response.status_code != 200:
        logger.warning("Failed to fetch image from %s, status code: %s", url, response.status_code)
        return None
    return response.content


def fetch_image_bytes_from_item(item: SearchItem) -> bytes | None:
    if not item.image_url:
        logger.warning("No image URL found for item: %s", item.title)
        return None
    return fetch_image_bytes_from_url(item.image_url)


def download_images(items: Iterable[SearchItem]) -> list[tuple[SearchItem, bytes]]:
    """Fetch image bytes in parallel, preserving input order; skip failed downloads."""
    item_list = list(items)
    with ThreadPoolExecutor(max_workers=IMAGE_DOWNLOAD_WORKERS) as executor:
        images = list(executor.map(fetch_image_bytes_from_item, item_list))
    downloaded = []
    for item, image in zip(item_list, images, strict=True):
        if image is None:
            logger.warning("Skipping item, image not found")
            continue
        downloaded.append((item, image))
    return downloaded
