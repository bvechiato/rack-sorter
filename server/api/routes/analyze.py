from fastapi import APIRouter, File, HTTPException, UploadFile

from api.models import AnalyseAnchorImageResponse, AnalyseResponse
from service.analysis_flow import analyze_upload

router = APIRouter()


@router.post("/analyze", response_model=AnalyseAnchorImageResponse)
async def analyze_anchor_image(file: UploadFile = File(...)):
    try:
        contents = await file.read()
        upload_id, analysis_payload = analyze_upload(contents, file.content_type or "image/jpeg")
        return AnalyseAnchorImageResponse(
            upload_id=upload_id,
            analysis=AnalyseResponse(**analysis_payload),
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Analysis crashed: {str(e)}")
