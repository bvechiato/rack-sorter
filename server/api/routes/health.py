from fastapi import APIRouter, BackgroundTasks, Depends

from api.limits import limit_light
from service.ml.ml_backend.ml_backend import request_speculative_warm, run_speculative_warm

router = APIRouter()


@router.get("/health")
async def health() -> dict[str, str]:
    """Liveness probe; cheap and independent of the models/database."""
    return {"status": "ok"}


@router.post("/warm", status_code=202, dependencies=[Depends(limit_light)])
async def warm_ml(bg_tasks: BackgroundTasks) -> dict[str, str]:
    """Speculatively wake the remote ML backend in the background (debounced)."""
    status = request_speculative_warm()
    if status == "warming":
        bg_tasks.add_task(run_speculative_warm)
    return {"status": status}
