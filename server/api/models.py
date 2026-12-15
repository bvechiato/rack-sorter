from typing import Literal

from pydantic import BaseModel, Field

from service.feedback.traits import Trait


class FetchInitialRequest(BaseModel):
    """Image-seeded search: the upload is resolved from the session token header."""

    keyword: str
    selectedSizes: str
    selectedCategory: str
    selectedColors: str
    maxPrice: str
    selectedConditions: str
    excludedBrands: list[str] = Field(default_factory=list, max_length=20)


class KeywordSearchRequest(BaseModel):
    """Keyword-only search: no upload field exists, so no image anchor can leak in."""

    keyword: str
    selectedSizes: str
    selectedCategory: str
    selectedColors: str
    maxPrice: str
    selectedConditions: str
    excludedBrands: list[str] = Field(default_factory=list, max_length=20)


class ItemResponse(BaseModel):
    title: str
    url: str
    image_url: str
    similarity_score: float
    rerank_score: float | None = None
    brand: str | None = None


class FetchInitialResponse(BaseModel):
    """Internal service result: services are keyed by query id, never by token."""

    pool: list[ItemResponse]
    query_id: int


class SessionResponse(BaseModel):
    """Public response: the client gets a token, never a numeric session id."""

    pool: list[ItemResponse]
    token: str


class AnalyseResponse(BaseModel):
    archetype: str
    classified_tags: list[str]
    colour_archetype: str
    colour_classified_tags: list[str]
    category_archetype: str


class AnalyseAnchorImageResponse(BaseModel):
    token: str
    analysis: AnalyseResponse


class RerankRequest(BaseModel):
    """A feedback request scoped by the session token header, not by client ids."""

    item_url: str
    feedback_type: Literal["MORE", "LESS"]
    concept: Trait | None = None


class FeedbackEvent(BaseModel):
    """One queued trait/visual/aesthetic/brand choice, sent via POST /rerank_batch.

    For aesthetic events (``aesthetic`` set) and brand events (``brand`` set) the lane
    is global rather than tied to a clicked item: ``MORE`` enables / restores and
    ``LESS`` disables / excludes.
    """

    item_url: str
    feedback_type: Literal["MORE", "LESS"]
    concept: Trait | None = None
    aesthetic: str | None = None
    brand: str | None = Field(default=None, max_length=50)


class BatchRerankRequest(BaseModel):
    # Applied as one unit: one rerank is returned so the client refreshes exactly once
    # no matter how many traits were queued.
    feedback: list[FeedbackEvent] = Field(min_length=1)


class FetchMoreResponse(BaseModel):
    """Result of pulling one extra catalogue page into a session's stored pool."""

    added: int
    exhausted: bool


class UndoFeedbackRequest(BaseModel):
    """Empty body kept for wire compatibility with POST /undo_feedback."""


class TraitProfileResponse(BaseModel):
    """Raw axis projections plus the pool spread the scorer standardises against."""

    count: int
    mean: dict[str, float]
    std: dict[str, float]
    anchor: dict[str, float]
    item: dict[str, float] | None = None
