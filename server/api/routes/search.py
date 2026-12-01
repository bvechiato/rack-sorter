import logging
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query

from api.models import (
    BatchRerankRequest,
    FeedbackEvent,
    FetchInitialRequest,
    FetchInitialResponse,
    KeywordSearchRequest,
    RerankRequest,
    TraitProfileResponse,
    UndoFeedbackRequest,
)
from model.mapper import to_ItemResponse
from model.repository.feedback import get_last_feedback_for_query
from model.repository.query import get_query_by_id, get_query_by_upload_id
from service.background_clip import backfill_clip_for_query
from service.display import display_items
from service.eval_db import save_query_to_db
from service.feedback_flow import apply_feedback_and_rerank, undo_feedback_and_rerank
from service.pool import reset_page_cursor
from service.profile import build_trait_profile
from service.seed_flow import build_ranked_pool

logger = logging.getLogger(__name__)

router = APIRouter()


def _resolve_session(query_id: Optional[int], upload_id: Optional[int]) -> tuple[int, Optional[int]]:
    """Resolve one search session from a query id (keyword) or an upload id (image).

    The upload id returned here always comes from the query row, never from the
    feedback request, so a keyword session cannot inherit an image anchor.
    """
    if query_id is not None:
        try:
            query = get_query_by_id(query_id)
        except ValueError as e:
            raise HTTPException(status_code=404, detail=str(e))
        return query.id, query.upload_id
    if upload_id is not None:
        try:
            query = get_query_by_upload_id(upload_id)
        except ValueError as e:
            raise HTTPException(status_code=404, detail=str(e))
        return query.id, upload_id
    raise HTTPException(status_code=422, detail="query_id or upload_id is required")


@router.post("/fetch_initial")
async def fetch_initial(bg_tasks: BackgroundTasks, request: FetchInitialRequest) -> FetchInitialResponse:
    if request.uploadId is None or request.uploadId <= 0:
        raise HTTPException(status_code=422, detail="a valid uploadId is required")

    processed_items, query_params = build_ranked_pool(request)
    logger.info("Constructed Query Parameters: %s", query_params)
    query_id = save_query_to_db(
        request.uploadId, request.keyword.replace(" ", "+"), query_params, processed_items
    )
    bg_tasks.add_task(backfill_clip_for_query, query_id)
    reset_page_cursor(query_id)
    visible = display_items(processed_items, query_params, order_by_vinted=True)
    return FetchInitialResponse(pool=to_ItemResponse(visible), query_id=query_id)


@router.post("/search_keyword")
async def search_keyword(bg_tasks: BackgroundTasks, request: KeywordSearchRequest) -> FetchInitialResponse:
    """Keyword-only search: no upload field exists, so ranking uses pool-mean anchors."""
    processed_items, query_params = build_ranked_pool(request, keyword_mode=True)
    logger.info("Constructed keyword Query Parameters: %s", query_params)
    query_id = save_query_to_db(None, request.keyword.replace(" ", "+"), query_params, processed_items)
    bg_tasks.add_task(backfill_clip_for_query, query_id)
    reset_page_cursor(query_id)
    visible = display_items(processed_items, query_params, order_by_vinted=False)
    return FetchInitialResponse(pool=to_ItemResponse(visible), query_id=query_id)


@router.post("/rerank")
async def rerank_pool(request: RerankRequest, bg_tasks: BackgroundTasks):
    session_id, upload_id = _resolve_session(request.query_id, request.upload_id)
    logger.info(
        "Received rerank request: TYPE=%s ON=%s %s Query=%s Upload=%s",
        request.feedback_type,
        request.concept,
        request.item_url,
        session_id,
        upload_id,
    )
    try:
        return apply_feedback_and_rerank(
            session_id,
            [
                FeedbackEvent(
                    item_url=request.item_url,
                    feedback_type=request.feedback_type,
                    concept=request.concept,
                )
            ],
            request.fetch_more,
            upload_id=upload_id,
            schedule_clip_backfill=lambda: bg_tasks.add_task(backfill_clip_for_query, session_id),
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Reranking crashed: {str(e)}")


@router.post("/rerank_batch")
async def rerank_batch(request: BatchRerankRequest, bg_tasks: BackgroundTasks):
    session_id, upload_id = _resolve_session(request.query_id, request.upload_id)
    logger.info("Received batch rerank: %d event(s) for query %s", len(request.feedback), session_id)
    try:
        return apply_feedback_and_rerank(
            session_id,
            request.feedback,
            request.fetch_more,
            upload_id=upload_id,
            schedule_clip_backfill=lambda: bg_tasks.add_task(backfill_clip_for_query, session_id),
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Reranking crashed: {str(e)}")


@router.get("/trait-profile")
async def trait_profile(
    query_id: Optional[int] = Query(default=None),
    upload_id: Optional[int] = Query(default=None),
    item_url: Optional[str] = Query(default=None),
) -> TraitProfileResponse:
    """Debug view: where the anchor and the current top results sit on every trait axis."""
    session_id, resolved_upload_id = _resolve_session(query_id, upload_id)
    try:
        return TraitProfileResponse(
            **build_trait_profile(session_id, item_url=item_url, upload_id=resolved_upload_id)
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Trait profile failed: {str(e)}")


@router.post("/undo_feedback")
async def undo_feedback(request: UndoFeedbackRequest):
    """Remove the last feedback event for a session and re-rank without fetching."""
    session_id, upload_id = _resolve_session(request.query_id, request.upload_id)
    logger.info("Received undo feedback for query %s", session_id)
    try:
        return undo_feedback_and_rerank(session_id, upload_id=upload_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Undo failed: {str(e)}")


@router.get("/feedback/last")
async def last_feedback(
    query_id: Optional[int] = Query(default=None),
    upload_id: Optional[int] = Query(default=None),
):
    """Return the most recent feedback event for a session (undo preview), or 404."""
    session_id, _upload_id = _resolve_session(query_id, upload_id)
    fb = get_last_feedback_for_query(session_id)
    if fb is None:
        raise HTTPException(status_code=404, detail="no feedback to undo")
    return {
        "item_url": fb.item_url,
        "feedback_type": fb.feedback_type,
        "concept": fb.concept,
        "aesthetic": fb.aesthetic,
    }
