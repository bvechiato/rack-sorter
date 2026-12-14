from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from api.limits import limit_analyze
from api.models import AnalyseAnchorImageResponse, AnalyseResponse
from api.tokens import hash_token, new_token
from api.validation import read_validated_image
from model.repository.session import create_session
from service.analysis_flow import analyze_upload

router = APIRouter()


@router.post("/analyze", response_model=AnalyseAnchorImageResponse, dependencies=[Depends(limit_analyze)])
async def analyze_anchor_image(file: Annotated[UploadFile, File()]):
    # Validate before the broad try/except so 413/415/422 are not masked as 500s.
    contents = await read_validated_image(file)
    try:
        upload_id, analysis_payload = analyze_upload(contents, file.content_type or "image/jpeg")
        # The session row is created before any query exists, so the token the client
        # holds at this stage resolves to this upload.
        token = new_token()
        create_session(hash_token(token), upload_id=upload_id)
        return AnalyseAnchorImageResponse(
            token=token,
            analysis=AnalyseResponse(**analysis_payload),
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Analysis crashed: {str(e)}") from e
