import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


@dataclass(eq=False)
class SearchItem:
    title: str
    url: str
    image_url: Optional[str] = None
    embedding: Optional[List[float]] = None
    clip_embedding: Optional[List[float]] = None
    similarity_score: Optional[float] = None
    rerank_score: Optional[float] = None
    data: Dict[str, Any] = field(default_factory=dict)

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "SearchItem":
        title = d.get("title")
        url = d.get("url")
        image_url = d.get("image_url")
        embedding = d.get("embedding")
        clip_embedding = d.get("clip_embedding")
        data = {k: v for k, v in d.items() if k not in {"title", "url", "image_url", "embedding", "clip_embedding"}}
        return SearchItem(
            title=title,
            url=url,
            image_url=image_url,
            embedding=embedding,
            clip_embedding=clip_embedding,
            data=data,
        )

    def to_dict(self) -> Dict[str, Any]:
        base = {"title": self.title, "url": self.url}
        if self.image_url is not None:
            base["image_url"] = self.image_url
        if self.embedding is not None:
            base["embedding"] = self.embedding
        base.update(self.data)
        return base

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)

    @staticmethod
    def from_json(s: str) -> "SearchItem":
        return SearchItem.from_dict(json.loads(s))


@dataclass
class RerankFeedback:
    item_url: str
    feedback_type: str
    concept: Optional[str] = None
    aesthetic: Optional[str] = None

    @staticmethod
    def from_row(row: Tuple) -> "RerankFeedback":
        if len(row) == 4:
            return RerankFeedback(item_url=row[0], feedback_type=row[1], concept=row[2], aesthetic=row[3])
        if len(row) == 3:
            return RerankFeedback(item_url=row[0], feedback_type=row[1], concept=row[2])
        else:
            return RerankFeedback(item_url=row[0], feedback_type=row[1])


@dataclass
class QueryDTO:
    id: int
    search_keyword: str
    query_params: Optional[str] = None
    upload_id: Optional[int] = None

    @staticmethod
    def from_row(row: Tuple) -> "QueryDTO":
        upload_id = row[3] if len(row) > 3 else None
        return QueryDTO(id=row[0], search_keyword=row[1], query_params=row[2], upload_id=upload_id)


@dataclass
class UserUpload:
    id: int
    image_path: str

    @staticmethod
    def from_row(row: Tuple) -> "UserUpload":
        return UserUpload(id=row[0], image_path=row[1])


@dataclass
class SessionDTO:
    id: int
    token_hash: str
    upload_id: Optional[int] = None
    query_id: Optional[int] = None
    page_cursor: int = 1
    first_fetch_skipped: int = 0
    created_at: Optional[str] = None
    last_seen_at: Optional[str] = None
    revoked_at: Optional[str] = None

    @staticmethod
    def from_row(row) -> "SessionDTO":
        return SessionDTO(
            id=row["id"],
            token_hash=row["token_hash"],
            upload_id=row["upload_id"],
            query_id=row["query_id"],
            page_cursor=row["page_cursor"],
            first_fetch_skipped=row["first_fetch_skipped"],
            created_at=row["created_at"],
            last_seen_at=row["last_seen_at"],
            revoked_at=row["revoked_at"],
        )
