"""POST /api/radars/ingest — high-frequency radar frame ingestion.

Bypasses dashboard session-auth via _AUTH_EXEMPT in server.py; gated by
bearer token at the route level (same pattern as /metrics). The body
intentionally does NOT carry a radar_id — the bearer determines identity,
so one radar can't impersonate another.
"""

import json
import time
from typing import Optional

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from contracts.redis_client import make_redis_client

from ._shared import (
    RADAR_STATE_TTL_SEC,
    RADAR_STREAM_MAXLEN,
    RateLimiter,
    lookup_radar_by_token,
)

router = APIRouter()

_rate_limiter = RateLimiter()


def _get_redis():
    """Indirection so tests can monkeypatch."""
    return make_redis_client(decode_responses=True)


def _extract_bearer(authorization: Optional[str]) -> Optional[str]:
    if not authorization:
        return None
    parts = authorization.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return parts[1].strip()


class TargetIn(BaseModel):
    slot: int = Field(ge=0, le=2)
    x_mm: int = Field(ge=-32767, le=32767)
    y_mm: int = Field(ge=-32767, le=32767)
    speed_cms: int = Field(ge=-32767, le=32767)
    res_mm: int = Field(ge=0, le=32767)


class IngestRequest(BaseModel):
    fw_version: str = Field(max_length=32)
    frame_seq: int = Field(ge=0)
    targets: list[TargetIn] = Field(default_factory=list, max_length=3)


@router.post("/ingest")
def ingest(body: IngestRequest, request: Request) -> dict:
    token = _extract_bearer(request.headers.get("Authorization"))
    r = _get_redis()
    radar = lookup_radar_by_token(r, token)
    if radar is None:
        raise HTTPException(status_code=401, detail="invalid bearer")
    if not radar.get("enabled", True):
        raise HTTPException(status_code=403, detail="radar disabled")
    radar_id = radar["id"]

    if not _rate_limiter.allow(radar_id):
        return Response(
            content=json.dumps({"error": "rate limited"}),
            status_code=429,
            media_type="application/json",
            headers={"Retry-After": "1"},
        )

    targets_json = [
        {
            "slot": t.slot,
            "x": t.x_mm,
            "y": t.y_mm,
            "speed": t.speed_cms,
            "res": t.res_mm,
        }
        for t in body.targets
    ]

    stream_key = f"radar:targets:{radar_id}"
    state_key = f"radar_state:{radar_id}"
    client_addr = request.client.host if request.client else ""

    try:
        r.xadd(
            stream_key,
            {
                "frame_seq": body.frame_seq,
                "target_count": len(body.targets),
                "targets": json.dumps(targets_json),
            },
            maxlen=RADAR_STREAM_MAXLEN,
            approximate=True,
        )
        r.hset(
            state_key,
            mapping={
                "last_seen_ts": f"{time.time():.3f}",
                "target_count": len(body.targets),
                "fw_version": body.fw_version,
                "client_addr": client_addr,
            },
        )
        r.expire(state_key, RADAR_STATE_TTL_SEC)
    except Exception:
        raise HTTPException(status_code=503, detail="redis unreachable")

    return {"ok": True, "frame_seq": body.frame_seq}
