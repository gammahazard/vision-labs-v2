"""/ws/radar — live target-frame streaming to the browser.

Tails radar:targets:<id> Redis stream and forwards each XADD entry as
JSON to the connected browser. Auth via vl_session cookie validated
post-accept (HTTP middleware doesn't intercept WS upgrades).

Pattern mirrors services/dashboard/websocket.py:
- register(app) is called once from server.py at startup
- handler accepts first, then validates, then streams
"""

import asyncio
import json
import logging
from typing import Optional

from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from contracts.redis_client import make_redis_client
from routes.auth import validate_session

logger = logging.getLogger("dashboard.routes.radars.live")

# Module-level constant so tests can monkeypatch — "0" exposes all existing
# stream entries (useful for assertions on pre-populated test fixtures);
# production uses "$" to start from "future-only" (no history replay).
_INITIAL_STREAM_ID = "$"

# XREAD block timeout (ms). Short enough to detect WS disconnect quickly;
# long enough to not busy-loop on an idle radar.
_XREAD_BLOCK_MS = 100
_XREAD_COUNT = 10


def _get_redis():
    """Indirection so tests can monkeypatch the Redis client."""
    return make_redis_client(decode_responses=True)


async def _stream_targets(ws: WebSocket, r, stream_key: str) -> None:
    last_id = _INITIAL_STREAM_ID
    while True:
        try:
            # Run the sync redis-py xread in a worker thread so the asyncio
            # event loop stays free to process concurrent activity (notably
            # the UDP listener that's writing to this stream). Without
            # to_thread() the sync xread blocks the loop for up to
            # _XREAD_BLOCK_MS, starving the UDP listener of CPU; the radar's
            # UDP packets pile up in the kernel buffer and get drained in
            # bursts AFTER each xread returns, which means xread's "$"
            # sentinel always just misses each new XADD. Confirmed via
            # `redis-cli MONITOR` during bring-up.
            resp = await asyncio.to_thread(
                r.xread,
                {stream_key: last_id},
                block=_XREAD_BLOCK_MS,
                count=_XREAD_COUNT,
            )
        except WebSocketDisconnect:
            return
        except Exception as e:
            logger.warning(f"xread failed for {stream_key}: {e}")
            try:
                await ws.close(code=1011, reason="server error")
            except Exception:
                pass
            return
        if not resp:
            await asyncio.sleep(0)
            continue
        for _stream_name, entries in resp:
            for entry_id, fields in entries:
                last_id = entry_id
                try:
                    await ws.send_json(
                        {
                            "frame_seq": int(fields.get("frame_seq", 0)),
                            "target_count": int(fields.get("target_count", 0)),
                            "targets": json.loads(fields.get("targets", "[]")),
                        }
                    )
                except WebSocketDisconnect:
                    return


def register(app: FastAPI) -> None:
    """server.py calls this once at startup. Explicit registration mirrors
    services/dashboard/websocket.py — decorators on app don't compose nicely
    across files."""

    @app.websocket("/ws/radar")
    async def radar_ws(ws: WebSocket):
        await ws.accept()
        token = ws.cookies.get("vl_session")
        username: Optional[str] = validate_session(token) if token else None
        if not username:
            await ws.close(code=4401, reason="Unauthorized")
            return
        radar_id = ws.query_params.get("radar_id", "").strip()
        if not radar_id:
            await ws.close(code=4400, reason="missing radar_id")
            return
        r = _get_redis()
        if not r.hget("radars:registry", radar_id):
            await ws.close(code=4404, reason="unknown radar_id")
            return
        try:
            await _stream_targets(ws, r, f"radar:targets:{radar_id}")
        except WebSocketDisconnect:
            return
        except Exception as e:
            logger.exception(f"radar ws unexpected error: {e}")
            try:
                await ws.close(code=1011, reason="server error")
            except Exception:
                pass
