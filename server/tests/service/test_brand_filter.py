"""Unit tests for brand extraction, exclusion matching, and the brand feedback lane."""

import numpy as np

from dtos import RerankFeedback, SearchItem
from service.feedback import rerank as rerank_mod
from service.vinted import native_search
from service.vinted.brand_filter import (
    active_excluded_brands,
    extract_brand_from_alt,
    filter_excluded_brands,
    normalize_brand,
    sanitize_excluded_brands,
)


def _item(title: str, brand: str | None = None, url: str = "https://www.vinted.co.uk/items/1") -> SearchItem:
    data = {"brand": brand} if brand is not None else {}
    return SearchItem(title=title, url=url, image_url="https://images1.vinted.net/1.jpg", data=data)


def test_normalize_brand_strips_punctuation_and_extra_spaces():
    assert normalize_brand("H&M") == "hm"
    assert normalize_brand("  SHEIN   Curve ") == "shein curve"
    assert normalize_brand("Levi's") == "levis"
    assert normalize_brand(None) == ""


def test_extract_brand_from_alt_parses_vinted_accessibility_label():
    alt = "Off White/cream jacket, brand: Shein, condition: Very good, size: S / UK 8-10, 6.00 £"
    assert extract_brand_from_alt(alt) == "Shein"
    assert extract_brand_from_alt("Vintage jacket, condition: Good") is None
    assert extract_brand_from_alt(None) is None


def test_sanitize_excluded_brands_deduplicates_and_caps():
    cleaned = sanitize_excluded_brands([" Shein ", "SHEIN", "H&M", "h&m", "   ", "!!!"])
    assert cleaned == ["Shein", "H&M"]
    many = [f"Brand {i}" for i in range(30)]
    assert len(sanitize_excluded_brands(many)) == 20


def test_active_excluded_brands_uses_last_write_wins():
    history = [
        RerankFeedback(item_url="", feedback_type="LESS", brand="Shein"),
        RerankFeedback(item_url="", feedback_type="LESS", brand="Primark"),
        RerankFeedback(item_url="", feedback_type="MORE", brand="shein"),
        RerankFeedback(item_url="", feedback_type="LESS", brand="Temu"),
    ]
    assert active_excluded_brands(history) == ["Primark", "Temu"]


def test_filter_excluded_brands_matches_structured_prefix_punctuation_and_whole_word_title():
    items = [
        _item("Cropped biker jacket", brand="Shein", url="u1"),
        _item("Oversized moto jacket", brand="SHEIN Curve", url="u2"),
        _item("Shein style faux leather jacket", brand="Unbranded", url="u3"),
        _item("Boxy grained jacket", brand="H&M", url="u4"),
        _item("Halloween costume cape", brand="Unbranded", url="u5"),
        _item("Clean-collar leather jacket", brand="COS", url="u6"),
        _item("Balfern leather jacket", brand="AllSaints", url="u7"),
    ]

    kept = filter_excluded_brands(items, ["shein", "hm", "cos"])
    assert [i.url for i in kept] == ["u5", "u7"]


def test_parse_catalog_html_extracts_brand_from_first_line_and_alt_fallback():
    html = (
        '<html><body><script>self.__next_f.push([1,"'
        '{\\"id\\":1,\\"productItem\\":{\\"title\\":\\"Black jacket\\",\\"url\\":\\"/items/1-black\\",'
        '\\"thumbnailUrl\\":\\"https://images1.vinted.net/1.jpg\\",'
        '\\"itemBox\\":{\\"firstLine\\":\\"PrettyLittleThing\\",\\"accessibilityLabel\\":\\"Black jacket, brand: PrettyLittleThing\\"}}},'
        '{\\"id\\":2,\\"productItem\\":{\\"title\\":\\"Denim coat\\",\\"url\\":\\"/items/2-denim\\",'
        '\\"thumbnailUrl\\":\\"https://images1.vinted.net/2.jpg\\",'
        '\\"itemBox\\":{\\"firstLine\\":\\"$undefined\\",\\"accessibilityLabel\\":\\"Denim coat, brand: Zara, size: M\\"}}}'
        '"]);</script></body></html>'
    )
    page = native_search.parse_catalog_html(html)
    by_url = {item.url: item for item in page.items}
    assert by_url["https://www.vinted.co.uk/items/1-black"].data["brand"] == "PrettyLittleThing"
    assert by_url["https://www.vinted.co.uk/items/2-denim"].data["brand"] == "Zara"


def test_rerank_brand_lane_filters_without_running_clip(monkeypatch):
    emb = np.ones(4, dtype=np.float32).tolist()
    items = [
        SearchItem(title="Jacket A", url="u1", image_url="i1", embedding=emb, data={"brand": "Shein"}),
        SearchItem(title="Jacket B", url="u2", image_url="i2", embedding=emb, data={"brand": "AllSaints"}),
    ]

    def fail_if_clip_called(*args, **kwargs):
        raise AssertionError("Brand-only feedback must not trigger CLIP embeddings")

    monkeypatch.setattr(rerank_mod, "ensure_clip_embeddings", fail_if_clip_called)

    excluded = rerank_mod.rerank(
        items,
        [RerankFeedback(item_url="", feedback_type="LESS", brand="Shein")],
        query_id=1,
        upload_id=None,
    )
    assert [i.url for i in excluded] == ["u2"]

    restored = rerank_mod.rerank(
        items,
        [
            RerankFeedback(item_url="", feedback_type="LESS", brand="Shein"),
            RerankFeedback(item_url="", feedback_type="MORE", brand="Shein"),
        ],
        query_id=1,
        upload_id=None,
    )
    assert {i.url for i in restored} == {"u1", "u2"}
