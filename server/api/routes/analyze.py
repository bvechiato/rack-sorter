from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from starlette.concurrency import run_in_threadpool

from api.limits import limit_analyze
from api.models import AnalyseAnchorImageResponse, AnalyseResponse
from api.tokens import hash_token, new_token
from api.validation import read_validated_image
from service.session.analysis_flow import analyze_upload
from service.session.session import create_session

router = APIRouter()


def _run_analysis_and_create_session(contents: bytes, content_type: str) -> AnalyseAnchorImageResponse:
    upload_id, analysis_payload = analyze_upload(contents, content_type)
    # The session row is created before any query exists, so the token the client
    # holds at this stage resolves to this upload.
    token = new_token()
    create_session(hash_token(token), upload_id=upload_id)
    return AnalyseAnchorImageResponse(
        token=token,
        analysis=AnalyseResponse(**analysis_payload),
    )


@router.post("/analyze", response_model=AnalyseAnchorImageResponse, dependencies=[Depends(limit_analyze)])
async def analyze_anchor_image(file: Annotated[UploadFile, File()]):
    # Validate before the broad try/except so 413/415/422 are not masked as 500s.
    contents = await read_validated_image(file)
    try:
        return await run_in_threadpool(
            _run_analysis_and_create_session,
            contents,
            file.content_type or "image/jpeg",
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Analysis crashed: {str(e)}") from e
