from api.models import ItemResponse


def to_ItemResponse(items) -> list[ItemResponse]:
    serialized = []
    for item in items:
        if isinstance(item, dict):
            title = item.get("title", "")
            url = item.get("url", "")
            image_url = item.get("image_url", "") or ""
            similarity_score = item.get("similarity_score", item.get("rerank_score", 0.0))
            rerank_score = item.get("rerank_score")
            brand = item.get("brand")
        else:
            title = getattr(item, "title", "")
            url = getattr(item, "url", "")
            image_url = getattr(item, "image_url", "") or ""
            similarity_score = getattr(item, "similarity_score", None)
            rerank_score = getattr(item, "rerank_score", None)
            if similarity_score is None:
                similarity_score = rerank_score
            data = getattr(item, "data", None)
            brand = data.get("brand") if isinstance(data, dict) else None

        serialized.append(
            ItemResponse(
                title=title,
                url=url,
                image_url=image_url,
                similarity_score=float(similarity_score or 0.0),
                rerank_score=float(rerank_score) if rerank_score is not None else None,
                brand=brand if isinstance(brand, str) and brand else None,
            )
        )
    return serialized
