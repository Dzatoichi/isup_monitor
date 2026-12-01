from fastapi import APIRouter

from src.web.dependencies import DatabaseSession

from .snapshots_schemas import SnapshotRead
from .snapshots_service import SnapshotService


router = APIRouter(prefix="/snapshots", tags=["Снимки"])


@router.get("/latest", response_model=SnapshotRead)
async def get_latest_snapshot(session: DatabaseSession) -> SnapshotRead:
    snapshot = await SnapshotService.get_latest_available(session)
    return SnapshotRead.model_validate(snapshot)
