import logging

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Request

from api.limits import check_search_limit, limit_light, limit_rerank, limit_rerank_batch, limit_search
from api.mapper import to_ItemResponse
from api.models import (
    BatchRerankRequest,
    FetchInitialRequest,
    FetchMoreResponse,
    KeywordSearchRequest,
    RerankRequest,
    SessionResponse,
    TraitProfileResponse,
    UndoFeedbackRequest,
)
from api.tokens import hash_token, new_token
from dtos import RerankFeedback, SessionDTO
from service.eval_db import save_query_to_db
from service.feedback.display import display_items
from service.feedback.feedback_flow import (
    InvalidFeedbackError,
    apply_feedback_and_rerank,
    fetch_more_pool,
    get_last_feedback,
    seed_brand_exclusions,
    undo_feedback_and_rerank,
)
from service.feedback.pool import reset_page_cursor
from service.feedback.profile import EmptyTraitProfileError, build_trait_profile
from service.session.background_clip import backfill_clip_for_query
from service.session.seed_flow import build_ranked_pool
from service.session.session import (
    UnknownTokenError,
    attach_query,
    create_session,
    get_query_by_id,
    get_session_by_token_hash,
)

logger = logging.getLogger(__name__)

router = APIRouter()


def _require_token(session_token: str | None) -> str:
    """Validate that a session token header was provided and narrow its type."""
    if not session_token:
        raise HTTPException(status_code=401, detail="session token is required")
    return session_token


def _get_session(session_token: str | None) -> SessionDTO:
    """Resolve the only credential the API accepts. No client ids are trusted."""
    token = _require_token(session_token)
    try:
        return get_session_by_token_hash(hash_token(token))
    except UnknownTokenError:
        raise HTTPException(status_code=401, detail="invalid or revoked session token") from None


def _resolve_session(session_token: str | None) -> tuple[int, int | None]:
    """Return the session's query id and its upload id from the query row.

    The upload id always comes from the query row, never from the request, so a
    keyword session cannot inherit an image anchor.
    """
    session = _get_session(session_token)
    if session.query_id is None:
        raise HTTPException(status_code=401, detail="session has no search query")
    try:
        query = get_query_by_id(session.query_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    return query.id, query.upload_id


@router.post("/fetch_initial")
def fetch_initial(
    http_request: Request,
    bg_tasks: BackgroundTasks,
    request: FetchInitialRequest,
    x_session_token: str | None = Header(default=None, alias="X-Session-Token"),
) -> SessionResponse:
    token = _require_token(x_session_token)
    session = _get_session(token)
    if session.upload_id is None:
        raise HTTPException(status_code=401, detail="session has no upload")
    check_search_limit(http_request)

    processed_items, query_params = build_ranked_pool(request, upload_id=session.upload_id)
    logger.info("Constructed Query Parameters: %s", query_params)
    query_id = save_query_to_db(session.upload_id, request.keyword.replace(" ", "+"), query_params, processed_items)
    attach_query(session.id, query_id)
    bg_tasks.add_task(backfill_clip_for_query, query_id)
    reset_page_cursor(query_id)
    eligible = seed_brand_exclusions(query_id, processed_items, request.excludedBrands)
    visible = display_items(eligible, query_params, order_by_vinted=True)
    return SessionResponse(pool=to_ItemResponse(visible), token=token)


@router.post("/search_keyword", dependencies=[Depends(limit_search)])
def search_keyword(bg_tasks: BackgroundTasks, request: KeywordSearchRequest) -> SessionResponse:
    """Keyword-only search: no upload exists, so ranking uses pool-mean anchors."""
    processed_items, query_params = build_ranked_pool(request, keyword_mode=True)
    logger.info("Constructed keyword Query Parameters: %s", query_params)
    query_id = save_query_to_db(None, request.keyword.replace(" ", "+"), query_params, processed_items)
    token = new_token()
    create_session(hash_token(token), query_id=query_id)
    bg_tasks.add_task(backfill_clip_for_query, query_id)
    reset_page_cursor(query_id)
    eligible = seed_brand_exclusions(query_id, processed_items, request.excludedBrands)
    visible = display_items(eligible, query_params, order_by_vinted=False)
    return SessionResponse(pool=to_ItemResponse(visible), token=token)


@router.post("/rerank", dependencies=[Depends(limit_rerank)])
def rerank_pool(
    request: RerankRequest,
    x_session_token: str | None = Header(default=None, alias="X-Session-Token"),
):
    token = _require_token(x_session_token)
    session_id, upload_id = _resolve_session(token)
    logger.info(
        "Received rerank request: TYPE=%s ON=%s %s Query=%s Upload=%s",
        request.feedback_type,
        request.concept,
        request.item_url,
        session_id,
        upload_id,
    )
    try:
        result = apply_feedback_and_rerank(
            session_id,
            [
                RerankFeedback(
                    item_url=request.item_url,
                    feedback_type=request.feedback_type,
                    concept=request.concept,
                )
            ],
            upload_id=upload_id,
        )
        return SessionResponse(pool=to_ItemResponse(result.pool), token=token)
    except InvalidFeedbackError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Reranking crashed: {str(e)}") from e


@router.post("/rerank_batch", dependencies=[Depends(limit_rerank_batch)])
def rerank_batch(
    request: BatchRerankRequest,
    x_session_token: str | None = Header(default=None, alias="X-Session-Token"),
):
    token = _require_token(x_session_token)
    session_id, upload_id = _resolve_session(token)
    logger.info("Received batch rerank: %d event(s) for query %s", len(request.feedback), session_id)
    try:
        events = [
            RerankFeedback(
                item_url=event.item_url,
                feedback_type=event.feedback_type,
                concept=event.concept,
                aesthetic=event.aesthetic,
                brand=event.brand,
            )
            for event in request.feedback
        ]
        result = apply_feedback_and_rerank(session_id, events, upload_id=upload_id)
        return SessionResponse(pool=to_ItemResponse(result.pool), token=token)
    except InvalidFeedbackError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Reranking crashed: {str(e)}") from e


@router.post("/fetch_more")
def fetch_more(
    http_request: Request,
    bg_tasks: BackgroundTasks,
    x_session_token: str | None = Header(default=None, alias="X-Session-Token"),
) -> FetchMoreResponse:
    """Append one extra catalogue page to the session's stored pool."""
    session_id, _upload_id = _resolve_session(x_session_token)
    check_search_limit(http_request)
    result = fetch_more_pool(
        session_id,
        schedule_clip_backfill=lambda: bg_tasks.add_task(backfill_clip_for_query, session_id),
    )
    return FetchMoreResponse(added=result.added, exhausted=result.exhausted)


@router.get("/trait-profile", dependencies=[Depends(limit_light)])
def trait_profile(
    item_url: str | None = Query(default=None),
    x_session_token: str | None = Header(default=None, alias="X-Session-Token"),
) -> TraitProfileResponse:
    """Debug view: where the anchor and the current top results sit on every trait axis."""
    session_id, resolved_upload_id = _resolve_session(x_session_token)
    try:
        return TraitProfileResponse(**build_trait_profile(session_id, item_url=item_url, upload_id=resolved_upload_id))
    except EmptyTraitProfileError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Trait profile failed: {str(e)}") from e


@router.post("/undo_feedback", dependencies=[Depends(limit_light)])
def undo_feedback(
    request: UndoFeedbackRequest,
    x_session_token: str | None = Header(default=None, alias="X-Session-Token"),
):
    """Remove the last feedback event for a session and re-rank without fetching."""
    token = _require_token(x_session_token)
    session_id, upload_id = _resolve_session(token)
    logger.info("Received undo feedback for query %s", session_id)
    try:
        result = undo_feedback_and_rerank(session_id, upload_id=upload_id)
        return SessionResponse(pool=to_ItemResponse(result.pool), token=token)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Undo failed: {str(e)}") from e


@router.get("/feedback/last", dependencies=[Depends(limit_light)])
def last_feedback(x_session_token: str | None = Header(default=None, alias="X-Session-Token")):
    """Return the most recent feedback event for a session (undo preview), or 404."""
    session_id, _upload_id = _resolve_session(x_session_token)
    fb = get_last_feedback(session_id)
    if fb is None:
        raise HTTPException(status_code=404, detail="no feedback to undo")
    return {
        "item_url": fb.item_url,
        "feedback_type": fb.feedback_type,
        "concept": fb.concept,
        "aesthetic": fb.aesthetic,
        "brand": fb.brand,
    }
