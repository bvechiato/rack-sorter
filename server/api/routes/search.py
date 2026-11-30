import logging

from fastapi import APIRouter, BackgroundTasks, HTTPException

from api.models import (
    BatchRerankRequest,
    FeedbackEvent,
    FetchInitialRequest,
    FetchInitialResponse,
    RerankRequest,
    TraitProfileResponse,
    UndoFeedbackRequest,
)
from model.mapper import to_ItemResponse
from model.repository.feedback import get_last_feedback_for_upload
from service.background_clip import backfill_clip_for_upload
from service.display import display_items
from service.eval_db import save_query_to_db
from service.feedback_flow import apply_feedback_and_rerank, undo_feedback_and_rerank
from service.pool import reset_page_cursor
from service.profile import build_trait_profile
from service.seed_flow import build_ranked_pool

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post("/fetch_initial")
async def fetch_initial(bg_tasks: BackgroundTasks, request: FetchInitialRequest) -> FetchInitialResponse:
    processed_items, query_params = build_ranked_pool(request)
    logger.info("Constructed Query Parameters: %s", query_params)
    bg_tasks.add_task(
        save_query_to_db, request.uploadId, request.keyword.replace(" ", "+"), query_params, processed_items
    )
    # CLIP vectors are not needed for the first grid: encode them after the response.
    bg_tasks.add_task(backfill_clip_for_upload, request.uploadId)
    reset_page_cursor(request.uploadId)
    visible = display_items(processed_items, query_params, order_by_vinted=True)
    return FetchInitialResponse(pool=to_ItemResponse(visible))


@router.post("/rerank")
async def rerank_pool(request: RerankRequest, bg_tasks: BackgroundTasks):
    logger.info(
        "Received rerank request: TYPE=%s ON=%s %s Upload=%d",
        request.feedback_type,
        request.concept,
        request.item_url,
        request.upload_id,
    )
    try:
        return apply_feedback_and_rerank(
            request.upload_id,
            [
                FeedbackEvent(
                    item_url=request.item_url,
                    feedback_type=request.feedback_type,
                    concept=request.concept,
                )
            ],
            request.fetch_more,
            schedule_clip_backfill=lambda: bg_tasks.add_task(backfill_clip_for_upload, request.upload_id),
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Reranking crashed: {str(e)}")


@router.post("/rerank_batch")
async def rerank_batch(request: BatchRerankRequest, bg_tasks: BackgroundTasks):
    logger.info("Received batch rerank: %d event(s) for upload %d", len(request.feedback), request.upload_id)
    try:
        return apply_feedback_and_rerank(
            request.upload_id,
            request.feedback,
            request.fetch_more,
            schedule_clip_backfill=lambda: bg_tasks.add_task(backfill_clip_for_upload, request.upload_id),
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Reranking crashed: {str(e)}")


@router.get("/trait-profile")
async def trait_profile(upload_id: int, item_url: str | None = None) -> TraitProfileResponse:
    """Debug view: where the anchor and the current top results sit on every trait axis."""
    try:
        return TraitProfileResponse(**build_trait_profile(upload_id, item_url))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Trait profile failed: {str(e)}")


@router.post("/undo_feedback")
async def undo_feedback(request: UndoFeedbackRequest):
    """Remove the last feedback event for an upload and re-rank the pool.

    Undo never fetches more pages, so it stays cadence-neutral: add-then-undo does not
    consume a fetch-more slot.
    """
    logger.info("Received undo feedback for upload %d", request.upload_id)
    try:
        return undo_feedback_and_rerank(request.upload_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Undo failed: {str(e)}")


@router.get("/feedback/last")
async def last_feedback(upload_id: int):
    """Return the most recent feedback event for an upload (for an undo preview), or 404."""
    fb = get_last_feedback_for_upload(upload_id)
    if fb is None:
        raise HTTPException(status_code=404, detail="no feedback to undo")
    return {
        "item_url": fb.item_url,
        "feedback_type": fb.feedback_type,
        "concept": fb.concept,
        "aesthetic": fb.aesthetic,
    }
