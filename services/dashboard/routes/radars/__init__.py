"""routes/radars/ — radar sensor lifecycle + WebSocket live view + UDP ingest.

The HTTP `router` exposed here covers only the CRUD lifecycle endpoints
(GET/POST/DELETE /api/radars). The two data-plane integrations are wired
separately in server.py:

  - /ws/radar       — browser live view (routes/radars/live.py)
  - UDP :8081       — Arduino fast-path ingest (routes/radars/udp_ingest.py)

Frame ingestion intentionally does NOT use HTTP: the Arduino R4 WiFi's
HTTP-over-AT-bridge architecture caps single-radar throughput at ~3 Hz
(verified empirically), which is too slow for the 10 Hz radar. UDP avoids
the per-AT-command overhead and the request/response wait, sustaining
55+ Hz on the same hardware.
"""

from fastapi import APIRouter

from .crud import router as _crud_router

router = APIRouter(prefix="/api/radars", tags=["radars"])
router.include_router(_crud_router)

__all__ = ["router"]
