"""Opt-in manual check of Vinted native image search (never run by CI).

Usage:
    RS_ALLOW_LIVE_VINTED=1 python3 scripts/verify_native_image_search.py photo.jpg

This makes real guest-session, upload and catalog requests to Vinted. Keep volume low
and treat the output as a manual verification, not a test.
"""

import os
import sys
from pathlib import Path

if os.getenv("RS_ALLOW_LIVE_VINTED") != "1":
    raise SystemExit("Set RS_ALLOW_LIVE_VINTED=1 to allow live Vinted requests")

SERVER_DIR = Path(__file__).resolve().parents[1] / "server"
sys.path.insert(0, str(SERVER_DIR))

from service.native_search import fetch_image_search_page, upload_query_image  # noqa: E402


def main(image_path: str) -> None:
    image_id = upload_query_image(Path(image_path).read_bytes())
    print(f"Uploaded query image: {image_id}")

    page = fetch_image_search_page(f"search_by_image_id={image_id}")
    ranked = sorted(
        page.items,
        key=lambda item: item.data.get("vinted_search_score", float("-inf")),
        reverse=True,
    )
    print(f"Items: {len(ranked)}; Vinted pages: {page.total_pages}")
    for item in ranked[:10]:
        score = item.data.get("vinted_search_score", "n/a")
        print(f"{score:>6}  {item.title[:60]:<60} {item.url}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(sys.argv[1])
