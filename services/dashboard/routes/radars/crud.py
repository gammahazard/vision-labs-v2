"""Radar lifecycle endpoints: GET/POST /api/radars + DELETE /api/radars/<id>.

Session-authed via the dashboard's middleware (no _AUTH_EXEMPT entry).
The cleartext bearer token is returned exactly once by POST and never again.
"""

import json
import secrets as _secrets
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from contracts.redis_client import make_redis_client

from ._shared import hash_token

router = APIRouter()


def _get_redis():
    """Indirection so tests can monkeypatch the Redis client."""
    return make_redis_client(decode_responses=True)


class RadarCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)


def _next_radar_id(r) -> str:
    """Smallest free radarN where N >= 1."""
    existing = r.hgetall("radars:registry") or {}
    used = set(existing.keys())
    n = 1
    while f"radar{n}" in used:
        n += 1
    return f"radar{n}"


@router.post("/")
def create_radar(body: RadarCreate) -> dict[str, str]:
    r = _get_redis()
    radar_id = _next_radar_id(r)
    token = _secrets.token_hex(24)  # 48 hex chars = 192 bits
    entry = {
        "id": radar_id,
        "name": body.name,
        "mount_x_mm": 0,
        "mount_y_mm": 0,
        "mount_angle_deg": 0,
        "enabled": True,
        "bearer_token_hash": hash_token(token),
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    r.hset("radars:registry", radar_id, json.dumps(entry))
    return {"id": radar_id, "bearer_token": token}


@router.get("/")
def list_radars() -> list[dict[str, Any]]:
    r = _get_redis()
    out = []
    for _, raw_json in (r.hgetall("radars:registry") or {}).items():
        try:
            entry = json.loads(raw_json)
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
        entry.pop("bearer_token_hash", None)
        out.append(entry)
    return out


@router.delete("/{radar_id}")
def delete_radar(radar_id: str) -> dict[str, bool]:
    r = _get_redis()
    if not r.hget("radars:registry", radar_id):
        raise HTTPException(status_code=404, detail="unknown radar_id")
    r.hdel("radars:registry", radar_id)
    r.delete(f"radar_state:{radar_id}")
    return {"ok": True}
