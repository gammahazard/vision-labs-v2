"""UDP fast-path ingest for radar frames.

Why UDP exists alongside the HTTP /ingest endpoint: the Arduino R4 WiFi's
HTTP-over-AT-bridge architecture caps single-radar throughput at ~3 Hz
(per-AT-command vTaskDelay + 115200-baud RA4M1↔ESP32-S3 link, confirmed
empirically + via arduino/uno-r4-wifi-usb-bridge#55). UDP bypasses HTTP's
response-wait and pays a single AT command per packet, sustaining ~55 Hz
on the same hardware. For radar — ephemeral, loss-tolerant data — this
trade is perfect: lose-a-packet is fine because the next 100 ms supersedes.

Wire format: each UDP datagram is a JSON object:

    {
      "token":      "<48 hex chars>",     # bearer (validated against radars:registry hash)
      "fw_version": "0.1.0",
      "frame_seq":  12345,
      "targets":    [{"slot":0,"x":-534,"y":1387,"speed":42,"res":360}, ...]
    }

Auth model: same hashed-token lookup as HTTP. The token IS in cleartext on
the wire, but on a LAN this matches the HTTP ingest's security stance
(bearer token in Authorization header is also plaintext over HTTP).

Replay protection: none. Radar positions are ephemeral; a replayed packet
is just slightly old position data, which the next packet supersedes.
"""

import asyncio
import json
import logging
import time
from typing import Optional

from fastapi import FastAPI

from contracts.redis_client import make_redis_client

from ._shared import (
    RADAR_INGEST_RATE_LIMIT,
    RADAR_STATE_TTL_SEC,
    RADAR_STREAM_MAXLEN,
    RateLimiter,
    lookup_radar_by_token,
)

logger = logging.getLogger("dashboard.routes.radars.udp_ingest")

UDP_HOST = "0.0.0.0"
UDP_PORT = 8081
MAX_PACKET_SIZE = 1024  # JSON payload upper bound; bigger packets are dropped

_rate_limiter = RateLimiter(max_per_sec=RADAR_INGEST_RATE_LIMIT * 2)  # UDP is bursty

# Module-level handles so server.py and tests can monkeypatch/inspect.
_transport: Optional[asyncio.DatagramTransport] = None


def _get_redis():
    """Indirection so tests can monkeypatch."""
    return make_redis_client(decode_responses=True)


def process_packet(r, data: bytes, src_addr: tuple) -> str:
    """Synchronous handler — parses one UDP datagram, validates, writes to
    Redis. Returns a short string describing the outcome (for logging /
    metrics). Pure-function so tests can drive it with a fake redis.

    Outcomes: "ok", "bad_json", "no_token", "auth_fail", "disabled",
    "rate_limited", "bad_frame", "redis_fail".
    """
    if len(data) > MAX_PACKET_SIZE:
        return "bad_json"
    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return "bad_json"
    if not isinstance(payload, dict):
        return "bad_json"

    token = payload.get("token")
    if not token or not isinstance(token, str):
        return "no_token"

    try:
        radar = lookup_radar_by_token(r, token)
    except Exception:
        logger.exception("udp lookup failed")
        return "redis_fail"
    if radar is None:
        return "auth_fail"
    if not radar.get("enabled", True):
        return "disabled"
    radar_id = radar["id"]

    if not _rate_limiter.allow(radar_id):
        return "rate_limited"

    frame_seq = payload.get("frame_seq")
    targets = payload.get("targets")
    if not isinstance(frame_seq, int) or frame_seq < 0:
        return "bad_frame"
    if not isinstance(targets, list) or len(targets) > 3:
        return "bad_frame"

    # Light validation on each target — drop the packet if shape is wrong.
    for t in targets:
        if not isinstance(t, dict):
            return "bad_frame"
        for k in ("slot", "x", "y", "speed", "res"):
            if not isinstance(t.get(k), int):
                return "bad_frame"

    try:
        r.xadd(
            f"radar:targets:{radar_id}",
            {
                "frame_seq": frame_seq,
                "target_count": len(targets),
                "targets": json.dumps(targets),
            },
            maxlen=RADAR_STREAM_MAXLEN,
            approximate=True,
        )
        r.hset(
            f"radar_state:{radar_id}",
            mapping={
                "last_seen_ts": f"{time.time():.3f}",
                "target_count": len(targets),
                "fw_version": str(payload.get("fw_version", ""))[:32],
                "client_addr": src_addr[0] if src_addr else "",
            },
        )
        r.expire(f"radar_state:{radar_id}", RADAR_STATE_TTL_SEC)
    except Exception:
        logger.exception("udp ingest redis write failed")
        return "redis_fail"

    return "ok"


class _UdpProtocol(asyncio.DatagramProtocol):
    """Bound to the UDP socket. datagram_received fires inline (sync); we
    delegate to process_packet immediately rather than scheduling a task —
    the Redis client is sync and the work is sub-millisecond per packet."""

    def __init__(self, redis_client):
        self.r = redis_client

    def datagram_received(self, data: bytes, addr) -> None:
        try:
            process_packet(self.r, data, addr)
        except Exception:
            logger.exception("udp datagram handling raised")

    def error_received(self, exc) -> None:
        logger.warning(f"udp listener error: {exc}")


async def _bind_listener():
    """Bind the UDP socket and keep the protocol alive for the process lifetime."""
    global _transport
    loop = asyncio.get_running_loop()
    r = _get_redis()
    transport, _protocol = await loop.create_datagram_endpoint(
        lambda: _UdpProtocol(r),
        local_addr=(UDP_HOST, UDP_PORT),
    )
    _transport = transport
    logger.info(f"radar UDP listener bound to {UDP_HOST}:{UDP_PORT}")


def register(app: FastAPI) -> None:
    """Called once from server.py at startup. Mirrors websocket.register() and
    radars.live.register() patterns."""

    @app.on_event("startup")
    async def _on_startup():
        try:
            await _bind_listener()
        except Exception:
            logger.exception(f"failed to bind UDP listener on {UDP_HOST}:{UDP_PORT}")

    @app.on_event("shutdown")
    async def _on_shutdown():
        global _transport
        if _transport is not None:
            _transport.close()
            _transport = None
