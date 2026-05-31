"""routes/radars/ — radar sensor lifecycle + ingest endpoint.

Composes the crud + ingest routers into one `radars.router` for server.py
to include under prefix /api/radars.
"""

from fastapi import APIRouter

from .crud import router as _crud_router
from .ingest import router as _ingest_router

router = APIRouter(prefix="/api/radars", tags=["radars"])
router.include_router(_crud_router)
router.include_router(_ingest_router)

__all__ = ["router"]
