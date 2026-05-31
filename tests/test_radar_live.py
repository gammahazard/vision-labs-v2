"""Tests for routes/radars/live.py — /ws/radar WebSocket streaming.

The WS tails the per-radar Redis stream and forwards each new entry as JSON
to the connected browser. Auth via the vl_session cookie (post-accept, same
pattern as services/dashboard/websocket.py)."""

import json
import sys
from pathlib import Path

import pytest

_DASH = Path(__file__).parent.parent / "services" / "dashboard"
sys.path.insert(0, str(_DASH))

pytest.importorskip("fastapi")
pytest.importorskip("redis")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

from routes.radars import live as live_mod  # noqa: E402


class _FakeRedis:
    def __init__(self):
        self.hashes = {}
        self.streams = {}

    def hget(self, key, field):
        return self.hashes.get(key, {}).get(field)

    def xadd(self, key, fields):
        s = self.streams.setdefault(key, [])
        eid = f"{len(s) + 1}-0"
        s.append((eid, fields))
        return eid

    def xread(self, streams, block=None, count=None):
        out = []
        for stream_name, last_id in streams.items():
            entries = self.streams.get(stream_name, [])
            new = []
            for eid, fields in entries:
                if last_id == "$":
                    continue
                if last_id == "0" or last_id == "0-0" or eid > last_id:
                    new.append((eid, fields))
            if new:
                out.append((stream_name, new[: (count or len(new))]))
        return out


@pytest.fixture
def fake_redis(monkeypatch):
    fr = _FakeRedis()
    fr.hashes["radars:registry"] = {
        "radar1": json.dumps({"id": "radar1", "name": "Test", "enabled": True}),
    }
    monkeypatch.setattr(live_mod, "_get_redis", lambda: fr)
    monkeypatch.setattr(live_mod, "_INITIAL_STREAM_ID", "0")
    monkeypatch.setattr(live_mod, "validate_session",
                        lambda token: "admin" if token == "valid-session" else None)
    return fr


@pytest.fixture
def client():
    app = FastAPI()
    live_mod.register(app)
    return TestClient(app)


def test_missing_session_cookie_closes_4401(client, fake_redis):
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/ws/radar?radar_id=radar1") as ws:
            ws.receive_json()
    assert exc.value.code == 4401


def test_missing_radar_id_query_closes_4400(client, fake_redis):
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(
            "/ws/radar", cookies={"vl_session": "valid-session"}
        ) as ws:
            ws.receive_json()
    assert exc.value.code == 4400


def test_unknown_radar_id_closes_4404(client, fake_redis):
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(
            "/ws/radar?radar_id=nope", cookies={"vl_session": "valid-session"}
        ) as ws:
            ws.receive_json()
    assert exc.value.code == 4404


def test_valid_connect_forwards_stream_frame(client, fake_redis):
    fake_redis.xadd("radar:targets:radar1", {
        "frame_seq": "42",
        "target_count": "1",
        "targets": '[{"slot":0,"x":-534,"y":1387,"speed":42,"res":360}]',
    })
    with client.websocket_connect(
        "/ws/radar?radar_id=radar1", cookies={"vl_session": "valid-session"}
    ) as ws:
        msg = ws.receive_json()
    assert msg["frame_seq"] == 42
    assert msg["target_count"] == 1
    assert msg["targets"] == [
        {"slot": 0, "x": -534, "y": 1387, "speed": 42, "res": 360}
    ]


def test_disabled_radar_does_not_block_ws(client, fake_redis):
    """Deliberate: 'enabled' is enforced at ingest, NOT at read. The WS just
    streams what's in the stream. To hide a radar's data on the UI, deregister
    it instead of disabling it."""
    disabled = json.dumps({"id": "radar1", "name": "Test", "enabled": False})
    fake_redis.hashes["radars:registry"]["radar1"] = disabled
    fake_redis.xadd("radar:targets:radar1", {
        "frame_seq": "1", "target_count": "0", "targets": "[]",
    })
    with client.websocket_connect(
        "/ws/radar?radar_id=radar1", cookies={"vl_session": "valid-session"}
    ) as ws:
        msg = ws.receive_json()
    assert msg["frame_seq"] == 1
